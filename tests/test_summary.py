"""Kapitelzusammenfassungen: Schreiben, lange Kapitel in Teilen, Zustände, Bearbeitung durch den Autor, Lauf, API und
Einbindung in die Antworten. Ohne strata: ein nachgestelltes Modell antwortet je Kapiteltitel mit festem JSON."""

import json
import re

import pytest
from fastapi.testclient import TestClient

from app import db, main
from app.answer import ask
from app.answer.ask import answer_question, choose_summaries, mentioned_chapters
from app.importer.sync import import_bytes, import_file
from app.llm.client import LLMError, LLMResult
from app.search.passages import QueryError
from app.summary import store
from app.summary import summarize as sm
from app.summary.job import SummaryJob
from app.summary.summarize import Summary, SummaryError, parse_answer, summarize_chapter
from conftest import DATA

K1, K2, K3 = "Der Leuchtturm von Kranichsand", "Der Brief unter der Treppe", "Sturmflut"


def answer(handlung, figuren=(), orte=(), wendepunkte=(), zeit=""):
    return {"handlung": handlung, "figuren": list(figuren), "orte": list(orte), "wendepunkte": list(wendepunkte),
            "zeit": zeit}


ANSWERS = {
    K1: answer("Ilka kommt nach Kranichsand und trifft Jonte, der den Schlüssel hat.", ["Ilka Brenner", "Jonte"],
               ["Hafen", "Leuchtturm"], ["Ilka hat den Leuchtturm geerbt."], "Dienstag im März"),
    K2: answer("Ilka findet einen versiegelten Umschlag unter der Treppe; Jonte bemerkt ihn.", ["Ilka", "Jonte"]),
    K3: answer("Während der Sturmflut liest Ilka den Brief: Der Onkel hat Jonte einst gerettet.",
               ["Ilka", "Jonte", "Onkel"], ["Leuchtturm"], ["Jonte schuldet dem Onkel etwas."], "3. Oktober"),
}


class FakeModel:
    def __init__(self, answers=None, fail=(), finish=None, chat_answer=None):
        self.answers = answers if answers is not None else ANSWERS
        self.fail = set(fail)
        self.finish = finish
        self.chat_answer = chat_answer
        self.calls = []

    def chat(self, system, user, *, max_tokens=None, temperature=0.0, json_schema=None, schema_name="antwort"):
        self.calls.append((system, user, schema_name))
        if schema_name == "antwort":
            text = json.dumps(self.chat_answer or {"antwort": "So war es [K3].", "belege": [], "fehlt": ""})
        else:
            m = re.search(r"Kapitel \d+ „([^“]+)“", user)
            title = m.group(1) if m else ""
            if title in self.fail:
                raise LLMError("LLM-Endpunkt nicht erreichbar (URLError)")
            part = re.search(r"\(Teil (\d+) von \d+\)", user)
            base = self.answers.get(title, answer(f"Zusammenfassung von {title}."))
            if part:
                base = answer(f"Teil {part.group(1)} von {title}.", [f"Figur {part.group(1)}"])
            elif user.startswith(f"Kapitel") and "Teilfassungen" in user:
                base = answer(f"Ganzes Kapitel {title} aus Teilen.", ["Figur 1", "Figur 2"])
            text = json.dumps(base, ensure_ascii=False)
        return LLMResult(text=text, reasoning=None, model="nachgestellt", tokens_in=10, tokens_out=10,
                         duration_ms=1000, attempts=1, finish_reason=self.finish or "stop")


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    db.migrate(c)
    import_file(c, DATA / "beispielroman.txt")
    yield c
    c.close()


def chapter_id(conn, ordinal):
    return conn.execute("SELECT id FROM chapter WHERE ordinal = ?", (ordinal,)).fetchone()[0]


def write_all(conn, model=None, ids=None):
    model = model or FakeModel()
    for cid in ids or store.chapters_to_write(conn):
        row = conn.execute("SELECT * FROM chapter WHERE id = ?", (cid,)).fetchone()
        from app.search.passages import chapter_paragraphs
        try:
            s = summarize_chapter(conn, model, model="m", ordinal=row["ordinal"], title=row["title"],
                                  paragraphs=chapter_paragraphs(row["text"]))
        except SummaryError as exc:
            store.record_error(conn, cid, row["content_hash"], str(exc))
            continue
        store.save(conn, cid, row["content_hash"], s)
    return model


def states(conn):
    return [i["state"] for i in store.listing(conn)]


# --- Schreiben -----------------------------------------------------------------------------------------------------

def test_summary_text_is_editable_plain_text():
    s = Summary(**ANSWERS[K1])
    assert s.text() == ("Ilka kommt nach Kranichsand und trifft Jonte, der den Schlüssel hat.\n\n"
                        "Figuren: Ilka Brenner, Jonte\nOrte: Hafen, Leuchtturm\nZeit: Dienstag im März\n"
                        "Wendepunkte:\n- Ilka hat den Leuchtturm geerbt.")
    assert Summary(handlung="Nur Handlung.").text() == "Nur Handlung."


def test_parse_answer_tolerant():
    s = parse_answer('```json\n{"handlung": " Es stürmt. ", "figuren": ["Ilka", "Ilka", 3, " "], "zeit": null}\n```')
    assert (s.handlung, s.figuren, s.orte, s.zeit) == ("Es stürmt.", ["Ilka"], [], "")
    with pytest.raises(SummaryError):
        parse_answer("Das Kapitel handelt von …")
    with pytest.raises(SummaryError):
        parse_answer('{"handlung": ""}')


def test_write_all_and_log_calls(conn):
    model = write_all(conn)
    assert states(conn) == ["current"] * 3
    first = store.listing(conn)[0]
    assert first["text"].startswith("Ilka kommt nach Kranichsand") and not first["edited"]
    assert len(model.calls) == 3
    assert "Kapitel 1 „Der Leuchtturm von Kranichsand“:" in model.calls[0][1]
    assert "Ilka Brenner kam an einem Dienstag im März" in model.calls[0][1]
    rows = conn.execute("SELECT purpose, prompt_version FROM llm_call").fetchall()
    assert [tuple(r) for r in rows] == [("zusammenfassung", sm.PROMPT_VERSION)] * 3
    assert store.chapters_to_write(conn) == []


def test_long_chapter_in_parts_then_combined(conn, monkeypatch):
    monkeypatch.setattr(sm, "split_parts", lambda paragraphs: [paragraphs[:2], paragraphs[2:]])
    model = write_all(conn, ids=[chapter_id(conn, 3)])
    assert [c[1].split("\n")[0] for c in model.calls] == [
        "Kapitel 3 „Sturmflut“ (Teil 1 von 2):", "Kapitel 3 „Sturmflut“ (Teil 2 von 2):",
        "Kapitel 3 „Sturmflut“, Teilfassungen:"]
    assert model.calls[2][0] == sm.COMBINE and "Teil 1:\nTeil 1 von Sturmflut." in model.calls[2][1]
    item = store.listing(conn)[2]
    assert item["text"].startswith("Ganzes Kapitel Sturmflut aus Teilen.") and item["duration_ms"] == 3000
    ids = conn.execute("SELECT llm_call_ids FROM summary WHERE chapter_id = ?", (chapter_id(conn, 3),)).fetchone()[0]
    assert len(ids.split(",")) == 3


def test_errors_and_cut_off(conn):
    write_all(conn, FakeModel(fail={K2}))
    assert states(conn) == ["current", "error", "current"]
    assert store.listing(conn)[1]["error"].startswith("LLM-Endpunkt")
    assert store.chapters_to_write(conn) == [chapter_id(conn, 2)]
    write_all(conn, FakeModel(finish="length"), ids=[chapter_id(conn, 1)])
    item = store.listing(conn)[0]
    assert item["state"] == "error" and "Längengrenze" in item["error"]
    assert item["text"].startswith("Ilka kommt")  # alter Text bleibt erhalten


# --- Zustände und Autor ----------------------------------------------------------------------------------------

def changed_import(conn):
    text = (DATA / "beispielroman.txt").read_text(encoding="utf-8")
    import_bytes(conn, text.replace("Jonte flickte Netze", "Jonte flickte Segel")
                 .replace("Mittags klopfte Jonte.", "Mittags klopfte Jonte laut.").encode("utf-8"),
                 file_name="neu.txt")


def test_changed_chapter_outdated_but_edited_one_only_to_check(conn):
    write_all(conn)
    store.edit(conn, chapter_id(conn, 2), "Meine eigene Fassung von Kapitel 2.")
    assert states(conn) == ["current", "current", "current"]
    assert store.listing(conn)[1]["edited"]
    changed_import(conn)  # Kapitel 2 und 3 geändert
    assert states(conn) == ["current", "check", "outdated"]
    assert store.chapters_to_write(conn) == [chapter_id(conn, 3)]  # die bearbeitete Fassung nie still
    store.mark_checked(conn, chapter_id(conn, 2))
    assert states(conn)[1] == "current" and store.listing(conn)[1]["text"] == "Meine eigene Fassung von Kapitel 2."


def test_error_does_not_touch_edited_summary(conn):
    store.edit(conn, chapter_id(conn, 1), "Von Hand.")
    store.record_error(conn, chapter_id(conn, 1), "x", "kaputt")
    assert store.listing(conn)[0]["state"] == "current"


def test_prompt_change_outdates_model_summaries_only(conn, monkeypatch):
    write_all(conn)
    store.edit(conn, chapter_id(conn, 1), "Von Hand.")
    monkeypatch.setattr(store, "PROMPT_VERSION", "zusammenfassung-x")
    assert states(conn) == ["current", "outdated", "outdated"]


def test_removed_chapter_removes_summary(conn):
    write_all(conn)
    text = (DATA / "beispielroman.txt").read_text(encoding="utf-8")
    import_bytes(conn, text[:text.index("Sturmflut")].encode("utf-8"), file_name="kurz.txt")
    assert conn.execute("SELECT count(*) FROM summary").fetchone()[0] == 2


def test_mark_checked_without_summary(conn):
    with pytest.raises(store.NotFound):
        store.mark_checked(conn, chapter_id(conn, 1))
    with pytest.raises(store.NotFound):
        store.edit(conn, 999, "x")


# --- Antworten ------------------------------------------------------------------------------------------------------

def test_mentioned_chapters():
    assert mentioned_chapters("Was passiert in Kapitel 7 und Kap. 12?") == [7, 12]
    assert mentioned_chapters("Kapitelweise?") == []


def test_choose_summaries_within_budget():
    s = [{"chapter_id": i, "ordinal": i, "title": f"K{i}", "text": "x" * 100, "stale": False} for i in range(1, 6)]
    assert choose_summaries(s, [], set()) == s
    chosen = choose_summaries(s, [4], {2}, limit=250)
    assert [c["ordinal"] for c in chosen] == [2, 4]  # genanntes Kapitel, dann Kapitel der Fundstellen
    assert [c["ordinal"] for c in choose_summaries(s, [], set(), limit=300)] == [1, 2, 3]


def test_answer_prompt_contains_overview_and_respects_until(conn):
    write_all(conn)
    model = FakeModel()
    res = answer_question(conn, model, model="m", question="Was schuldet Jonte dem Onkel?", until=2)
    prompt = model.calls[0][1]
    assert "Kapitelübersicht (Zusammenfassungen, kein Originaltext):" in prompt
    assert "[K1] Kapitel 1 „Der Leuchtturm von Kranichsand“\nIlka kommt nach Kranichsand" in prompt
    assert "[K3]" not in prompt  # nur bis Kapitel 2
    assert [s["ordinal"] for s in res["summaries"]] == [1, 2]
    assert "[K]" in ask.SYSTEM and ask.PROMPT_VERSION == "antwort-2"


def test_overview_question_goes_to_model_without_passages(conn):
    write_all(conn)
    model = FakeModel()
    res = answer_question(conn, model, model="m", question="Was passiert in Kapitel 3?")
    assert res["passages"] == [] and res["answer"] == "So war es [K3]."
    assert "Stellen aus dem Manuskript: keine gefunden." in model.calls[0][1]
    # ohne Zusammenfassung des genannten Kapitels: wie bisher kein Aufruf, bzw. Fehler ohne Suchwort
    model2 = FakeModel()
    with pytest.raises(QueryError):
        answer_question(conn, model2, model="m", question="Was passiert in Kapitel 9?")
    assert model2.calls == []


def test_stale_summary_is_marked_in_prompt(conn):
    write_all(conn)
    changed_import(conn)
    model = FakeModel()
    answer_question(conn, model, model="m", question="Was passiert in Kapitel 3?")
    assert "[K3] Kapitel 3 „Sturmflut“ (Kapitel seither geändert, Zusammenfassung evtl. veraltet)" in model.calls[0][1]


# --- Lauf und API --------------------------------------------------------------------------------------------------

def test_job_writes_and_reports(tmp_path):
    path = tmp_path / "t.sqlite"
    c = db.connect(path)
    db.migrate(c)
    import_file(c, DATA / "beispielroman.txt")
    job = SummaryJob(path, lambda: FakeModel(fail={K2}), "m")
    assert job.start(store.chapters_to_write(c))
    job.wait(10)
    s = job.snapshot()
    assert not s["running"] and s["done"] == 3 and s["duration_ms"] == 2000 and len(s["errors"]) == 1
    assert states(c) == ["current", "error", "current"]
    c.close()


@pytest.fixture
def client(settings):
    model = FakeModel()
    app = main.create_app(settings, llm_factory=lambda: model)
    with TestClient(app) as c:
        c.post("/api/import?filename=beispielroman.txt", content=(DATA / "beispielroman.txt").read_bytes())
        c.model = model
        yield c


def test_api_summaries(client):
    app = client.app
    data = client.get("/api/summaries").json()
    assert data["overview"]["missing"] == 3 and [c["state"] for c in data["chapters"]] == ["missing"] * 3
    assert client.post("/api/summaries/run").status_code == 200
    app.state.summary_job.wait(10)
    data = client.get("/api/summaries").json()
    assert data["overview"]["current"] == 3 and not data["job"]["running"]
    assert client.post("/api/summaries/run").status_code == 409  # nichts zu tun
    cid = data["chapters"][1]["chapter_id"]
    r = client.put(f"/api/summaries/{cid}", json={"text": "  Meine Fassung.  "})
    assert r.status_code == 200 and r.json()["text"] == "Meine Fassung." and r.json()["edited"]
    assert client.put(f"/api/summaries/{cid}", json={"text": "   "}).status_code == 422
    assert client.post(f"/api/summaries/run?chapter_id={cid}").status_code == 409  # bearbeitet: nur mit force
    calls = len(client.model.calls)
    assert client.post("/api/summaries/run?everything=true").status_code == 200
    app.state.summary_job.wait(10)
    assert len(client.model.calls) == calls + 2  # alle außer der bearbeiteten
    assert client.get("/api/summaries").json()["chapters"][1]["text"] == "Meine Fassung."
    assert client.post(f"/api/summaries/run?chapter_id={cid}&force=true").status_code == 200
    app.state.summary_job.wait(10)
    item = client.get("/api/summaries").json()["chapters"][1]
    assert not item["edited"] and item["text"].startswith("Ilka findet")
    assert client.post(f"/api/summaries/{cid}/checked").status_code == 200
    assert client.post("/api/summaries/run?chapter_id=999").status_code == 404
    assert client.put("/api/summaries/999", json={"text": "x"}).status_code == 404


def test_api_jobs_exclude_each_other(client):
    app = client.app

    class Busy:
        def snapshot(self):
            return {"running": True}

        def running(self):
            return True

    real_bible, real_summary = app.state.bible_job, app.state.summary_job
    app.state.bible_job = Busy()
    r = client.post("/api/summaries/run")
    assert r.status_code == 409 and "Story-Bibel" in r.json()["detail"]
    app.state.bible_job, app.state.summary_job = real_bible, Busy()
    r = client.post("/api/bible/run")
    assert r.status_code == 409 and "zusammengefasst" in r.json()["detail"]
    app.state.summary_job = real_summary
