"""Bedeutungssuche: Ablage der Vektoren, Index, Verschmelzung mit der Wortsuche, Einbettungslauf, API.
Ohne das echte Modell: ein nachgestelltes Embedding ordnet Wörter festen Begriffsgruppen zu, sodass „Rettung aus dem
Meer“ dem Satz „aus dem Wasser gezogen“ ähnelt, obwohl kein Wort gleich ist. bge-m3 selbst wurde von Hand am
Beispielroman gemessen (docs/bewertung.md, Bedeutungssuche)."""

import threading

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import db, main
from app.answer import retrieve as ret
from app.answer.retrieve import retrieve
from app.importer.sync import import_bytes, import_file
from app.search.embed_job import EmbedJob
from app.search.passages import QueryError
from app.search.text import stem_text
from app.search.vectors import Semantic, VectorIndex, counts, pending, store
from conftest import DATA

# Begriffsgruppen: Wortstämme derselben Gruppe landen in derselben Dimension
CONCEPTS = [
    {"rettung", "gerettet", "gezog", "zog"},      # retten / herausziehen
    {"meer", "wass", "flut", "see"},              # Wasser
    {"brief", "umschlag", "schrieb"},             # Schreiben
    {"zitt", "angst", "furcht"},                  # Angst
]


class FakeEmbedder:
    name = "nachgestellt"
    dims = 64

    def __init__(self):
        self.calls = 0
        self.texts = 0

    def encode(self, texts):
        self.calls += 1
        self.texts += len(texts)
        out = np.zeros((len(texts), self.dims), dtype=np.float32)
        for row, text in enumerate(texts):
            for stem in stem_text(text).split():
                group = next((g for g, words in enumerate(CONCEPTS) if any(stem.startswith(w) for w in words)), None)
                if group is not None:
                    out[row, group] += 1.0
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return np.where(norms > 0, out / np.maximum(norms, 1e-12), 0.0)


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    db.migrate(c)
    import_file(c, DATA / "beispielroman.txt")
    yield c
    c.close()


def embed_all(conn, embedder):
    rows = pending(conn, embedder.name)
    store(conn, [r["id"] for r in rows], embedder.encode([r["text"] for r in rows]), embedder.name)


def test_store_and_count_float16(conn):
    emb = FakeEmbedder()
    before = counts(conn, emb.name)
    assert before["done"] == 0 and before["missing"] == before["total"] > 0
    embed_all(conn, emb)
    assert counts(conn, emb.name) == {"total": before["total"], "done": before["total"], "missing": 0}
    assert pending(conn, emb.name) == []
    assert pending(conn, "anderes-modell") != []  # anderes Modell: alles neu
    blob = conn.execute("SELECT embedding FROM chunk WHERE embedding IS NOT NULL LIMIT 1").fetchone()[0]
    assert len(blob) == emb.dims * 2  # float16


def test_changed_chapter_needs_embedding_again(conn):
    emb = FakeEmbedder()
    embed_all(conn, emb)
    text = (DATA / "beispielroman.txt").read_text(encoding="utf-8").replace("Jonte flickte Netze", "Jonte flickte Segel")
    import_bytes(conn, text.encode("utf-8"), file_name="neu.txt")
    missing = counts(conn, emb.name)["missing"]
    chapter3 = conn.execute("SELECT count(*) FROM chunk k JOIN chapter c ON c.id = k.chapter_id "
                            "WHERE c.ordinal = 3").fetchone()[0]
    assert missing == chapter3  # nur das geänderte Kapitel


def test_index_reloads_after_changes_and_respects_filters(conn):
    emb = FakeEmbedder()
    index = VectorIndex(emb.name)
    assert not index.available(conn)
    embed_all(conn, emb)
    query = emb.encode(["Rettung aus dem Meer"])[0]
    hits = index.paragraphs(conn, query, min_score=0.5)
    ch3 = conn.execute("SELECT id FROM chapter WHERE ordinal = 3").fetchone()[0]
    assert hits[0][:2] == (ch3, 2)  # „… aus dem Wasser gezogen …“
    assert all(score >= 0.5 for _, _, score in hits)
    assert all(c != ch3 for c, _, _ in index.paragraphs(conn, query, until=2, min_score=0.0))
    conn.execute("UPDATE chunk SET embedding = NULL, embedding_model = NULL")
    conn.commit()
    assert not index.available(conn)  # neu geladen, weil sich der Bestand geändert hat


def test_meaning_finds_paragraph_without_common_word(conn):
    emb = FakeEmbedder()
    embed_all(conn, emb)
    semantic = Semantic(emb, VectorIndex(emb.name))
    words_only = retrieve(conn, "Rettung aus dem Meer?")
    assert words_only.passages == []  # weder „Rettung“ noch „Meer“ steht im Text
    both = retrieve(conn, "Rettung aus dem Meer?", semantic=semantic)
    assert both.semantic
    p = next(p for p in both.passages if p.chapter_ordinal == 3 and 2 in p.hit_paragraphs)
    assert p.hit_sources[2] == ["bedeutung"]
    assert p.as_dict()["hit_sources"]["2"] == ["bedeutung"]


def test_fusion_marks_where_a_paragraph_was_found(conn):
    emb = FakeEmbedder()
    embed_all(conn, emb)
    r = retrieve(conn, "Was stand in dem Brief?", semantic=Semantic(emb, VectorIndex(emb.name)))
    sources = {(p.chapter_ordinal, n): s for p in r.passages for n, s in p.hit_sources.items()}
    assert sources[(3, 2)] == ["wort", "bedeutung"]  # „las endlich den Brief. Ihr Onkel schrieb …“
    assert sources[(2, 4)] == ["bedeutung"]  # „Den Umschlag bemerkte er …“: kein Wort der Frage, aber ähnlich


def test_threshold_keeps_unrelated_questions_away_from_the_model(conn, monkeypatch):
    emb = FakeEmbedder()
    embed_all(conn, emb)
    semantic = Semantic(emb, VectorIndex(emb.name))
    # kein Wort der Frage im Text und keine Begriffsgruppe: keine Stelle, also keine Frage ans Modell
    assert retrieve(conn, "Was ist mit dem Zeppelin?", semantic=semantic).passages == []
    # nur Frage- und Füllwörter: mit Bedeutungssuche kein Fehler, aber auch keine Stelle
    assert retrieve(conn, "Wer ist es?", semantic=semantic).passages == []
    monkeypatch.setattr(ret, "SEMANTIC_MIN", 1.01)
    assert retrieve(conn, "Rettung aus dem Meer?", semantic=semantic).passages == []


def test_question_without_words_still_an_error_without_meaning(conn):
    with pytest.raises(QueryError):
        retrieve(conn, "Wer ist es?")


# --- Einbettungslauf ---------------------------------------------------------------------------------------------

def test_embed_job_embeds_what_is_missing(tmp_path):
    path = tmp_path / "t.sqlite"
    c = db.connect(path)
    db.migrate(c)
    import_file(c, DATA / "beispielroman.txt")
    emb = FakeEmbedder()
    job = EmbedJob(path, tmp_path / "modell", lambda: emb, emb.name, download=None)
    assert job.start()
    job.wait(10)
    state = job.snapshot()
    assert not state["running"] and state["errors"] == [] and state["done"] == state["total"] > 0
    assert counts(c, emb.name)["missing"] == 0
    calls = emb.calls
    assert job.start()  # nichts mehr zu tun: das Modell wird gar nicht erst gebraucht
    job.wait(10)
    assert job.snapshot()["total"] == 0 and emb.calls == calls
    c.close()


def test_embed_job_stops_and_reports_errors(tmp_path):
    path = tmp_path / "t.sqlite"
    c = db.connect(path)
    db.migrate(c)
    import_file(c, DATA / "beispielroman.txt")
    gate = threading.Event()

    class Slow(FakeEmbedder):
        def encode(self, texts):
            gate.wait(5)
            return super().encode(texts)

    emb = Slow()
    job = EmbedJob(path, tmp_path / "modell", lambda: emb, emb.name, download=None)
    job.start()
    job.stop()
    gate.set()
    job.wait(10)
    s = job.snapshot()
    assert not s["running"] and s["done"] < s["total"]  # höchstens eine Gruppe
    assert 0 < counts(c, emb.name)["missing"]

    class Broken(FakeEmbedder):
        def encode(self, texts):
            raise RuntimeError("kaputt")

    job = EmbedJob(path, tmp_path / "modell", Broken, "kaputt", download=None)
    job.start()
    job.wait(10)
    assert job.snapshot()["errors"][0].startswith("Einbetten abgebrochen: RuntimeError")
    c.close()


def test_embed_job_downloads_missing_model_first(tmp_path):
    path = tmp_path / "t.sqlite"
    db.migrate(db.connect(path))
    seen = []

    def fake_download(model_dir, progress, stop):
        progress(123)
        seen.append(model_dir)

    job = EmbedJob(path, tmp_path / "modell", FakeEmbedder, "x", download=fake_download)
    job.start()
    job.wait(10)
    assert seen == [tmp_path / "modell"] and job.snapshot()["downloaded"] == 123


# --- App ---------------------------------------------------------------------------------------------------------

def test_api_embeddings_and_ask_uses_meaning(settings):
    emb = FakeEmbedder()
    loads = []

    def factory():
        loads.append(1)
        return emb

    class Model:
        def __init__(self):
            self.prompts = []

        def chat(self, system, user, **kw):
            from app.llm.client import LLMResult
            self.prompts.append(user)
            return LLMResult(text='{"antwort": "Der Onkel zog ihn aus dem Wasser [1].", "belege": [], "fehlt": ""}',
                             reasoning=None, model="m", tokens_in=1, tokens_out=1, duration_ms=5, attempts=1,
                             finish_reason="stop")

    model = Model()
    app = main.create_app(settings, llm_factory=lambda: model, embedder_factory=factory)
    with TestClient(app) as c:
        c.post("/api/import?filename=beispielroman.txt", content=(DATA / "beispielroman.txt").read_bytes())
        state = c.get("/api/embeddings").json()
        assert state["model_present"] and state["chunks"]["done"] == 0 and state["chunks"]["missing"] > 0
        # vor dem Einbetten: nur Wortsuche
        r = c.post("/api/ask", json={"question": "Rettung aus dem Meer?"}).json()
        assert r["passages"] == [] and r["semantic"] is False and model.prompts == []
        assert c.post("/api/embeddings/run").status_code == 200
        app.state.embed_job.wait(10)
        state = c.get("/api/embeddings").json()
        assert state["chunks"]["missing"] == 0 and not state["job"]["running"]
        r = c.post("/api/ask", json={"question": "Rettung aus dem Meer?"}).json()
        assert r["semantic"] is True and r["answer"].startswith("Der Onkel")
        assert any(src == ["bedeutung"] for p in r["passages"] for src in p["hit_sources"].values())
        assert len(loads) == 1  # ein Modell für Lauf und Fragen
        c.post("/api/embeddings/stop")


def test_without_model_only_words(settings):
    app = main.create_app(settings, llm_factory=lambda: None)
    with TestClient(app) as c:
        state = c.get("/api/embeddings").json()
        assert state["model_present"] is False and state["model"] == "bge-m3-int8"
        assert c.post("/api/ask", json={"question": "Wer ist es?", "passages_only": True}).status_code == 422
