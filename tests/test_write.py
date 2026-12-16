"""Kapitelentwurf aus Vorgaben: Kontext, Prompt, Aufbereitung der Antwort, Ablage, API. Ohne strata: ein
nachgestelltes Modell liefert festen Text."""

import threading

import pytest
from fastapi.testclient import TestClient

from app import db, main
from app.bible import store as bible, world_store
from app.llm.client import LLMError, LLMResult
from app.summary import store as summaries
from app.write import draft as wd, store
from app.write.draft import Brief, DraftError, build_context, build_prompt, clean_text, write_draft
from conftest import DATA
from test_world import model as world_model
from test_bible import read

DRAFT = """```
# Nach der Flut

Am Morgen nach der Flut stand Ilka auf der Galerie.
Jonte kam mit dem Boot.
* * *
„Du hast es gewusst“, sagte sie.
```"""


class Writer:
    """Nachgestelltes Modell für Entwürfe: merkt sich die Aufrufe, liefert festen Text."""

    def __init__(self, text=DRAFT, finish=None, fail=False, gate=None):
        self.text, self.finish, self.fail, self.gate = text, finish, fail, gate
        self.calls = []

    def chat(self, system, user, **kw):
        self.calls.append({"system": system, "user": user, **kw})
        if self.gate is not None:
            self.gate.wait(5)
        if self.fail:
            raise LLMError("LLM-Endpunkt nicht erreichbar (ConnectionRefusedError)")
        return LLMResult(text=self.text, reasoning="…", model="testmodell", tokens_in=100, tokens_out=200,
                         duration_ms=7, attempts=1, finish_reason=self.finish)


@pytest.fixture
def conn(tmp_path):
    from app.importer.sync import import_file
    c = db.connect(tmp_path / "t.sqlite")
    db.migrate(c)
    import_file(c, DATA / "beispielroman.txt")
    yield c
    c.close()


def chapter_id(conn, ordinal):
    return conn.execute("SELECT id FROM chapter WHERE ordinal = ?", (ordinal,)).fetchone()[0]


def fid(conn, name):
    from app.bible.quotes import name_key
    return conn.execute("SELECT figure_id FROM figure_alias WHERE alias_key = ?", (name_key(name),)).fetchone()[0]


# --- Kontext ----------------------------------------------------------------------------------

def test_context_finds_figures_and_places_and_marks_proposals(conn):
    read(conn, world_model())
    bible.set_status(conn, "figure", fid(conn, "Jonte"), "confirmed")
    ctx = build_context(conn, Brief(brief="Ilka stellt Jonte am Leuchtturm zur Rede."))
    assert ctx.after == 3
    assert sorted(f["name"] for f in ctx.figures) == ["Ilka Brenner", "Jonte Matthiesen"]
    assert ctx.places == ["Leuchtturm"]
    text = "\n".join(ctx.bible)
    assert "Jonte Matthiesen, auch Jonte" in text and "Jonte Matthiesen (unbestätigt)" not in text
    assert "Ilka Brenner (unbestätigt)" in text
    assert "  Augenfarbe: graue Augen (unbestätigt)" in text
    assert "  Kapitel 3: Ilka liest den Brief ihres Onkels (unbestätigt)" in text
    assert "Ort Leuchtturm (unbestätigt)" in text


def test_context_respects_chapter_and_leaves_out_rejected(conn):
    read(conn, world_model())
    facts = {f["value"]: f["id"] for f in world_store.figure_world(conn, fid(conn, "Jonte"))["facts"]}
    world_store.set_status(conn, "fact", facts["graue Augen"], "rejected")
    ctx = build_context(conn, Brief(brief="Jonte erzählt.", after=1))
    text = "\n".join(ctx.bible)
    assert "blau" not in text  # erst in Kapitel 2 belegt
    assert "graue Augen" not in text  # verworfen
    assert ctx.after_title == "Der Leuchtturm von Kranichsand" and ctx.summaries == []
    assert ctx.summaries_missing == [1]


def test_context_takes_latest_summaries_and_end_of_previous_chapter(conn, monkeypatch):
    for n in (1, 2, 3):
        summaries.edit(conn, chapter_id(conn, n), f"Übersicht von Kapitel {n}. " * 10)
    ctx = build_context(conn, Brief(brief="Weiter."))
    assert [s["ordinal"] for s in ctx.summaries] == [1, 2, 3] and ctx.summaries_missing == []
    assert ctx.previous[-1].startswith("„Dann weißt du mehr")
    assert not ctx.previous_cut
    monkeypatch.setattr(wd, "SUMMARIES_MAX", 500)
    monkeypatch.setattr(wd, "PREVIOUS_MAX", 100)
    monkeypatch.setattr(wd, "PREVIOUS_MIN", 50)
    ctx = build_context(conn, Brief(brief="Weiter."))
    assert [s["ordinal"] for s in ctx.summaries] == [2, 3] and ctx.summaries_missing == [1]
    assert ctx.previous_cut and ctx.previous[-1].startswith("„Dann weißt du mehr")
    info = ctx.info()
    assert info["summaries"] == [2, 3] and info["previous_cut"] is True


def test_prompt_contains_wishes_length_and_sources(conn):
    summaries.edit(conn, chapter_id(conn, 1), "Ilka kommt an.")
    brief = Brief(brief="Ilka findet den Brief.", title="Der Fund", style="Perspektive Ilka", length="kurz", after=1)
    prompt = build_prompt(brief, build_context(conn, brief))
    assert "Vorgaben des Autors für das neue Kapitel 2:" in prompt
    assert "Titel: Der Fund" in prompt and "Was geschehen soll:\nIlka findet den Brief." in prompt
    assert "Stil und Hinweise:\nPerspektive Ilka" in prompt and "Länge: etwa 1.500 Wörter." in prompt
    assert "[K1] Kapitel 1 „Der Leuchtturm von Kranichsand“\nIlka kommt an." in prompt
    assert "Ende des vorigen Kapitels (Kapitel 1 „Der Leuchtturm von Kranichsand“), Originaltext:" in prompt
    assert "Sturmflut" not in prompt  # nichts nach Kapitel 1


# --- Antwort aufbereiten und Modell fragen ----------------------------------------------------

def test_clean_text_gives_export_format():
    assert clean_text(DRAFT) == ("Nach der Flut\n\nAm Morgen nach der Flut stand Ilka auf der Galerie.\n"
                                 "Jonte kam mit dem Boot.\n\n***\n\n„Du hast es gewusst“, sagte sie.")
    assert wd.word_count(clean_text(DRAFT)) == 24


def test_write_draft_passes_length_and_temperature_and_logs(conn):
    writer = Writer()
    brief = Brief(brief="Weiter.", length="lang")
    result = write_draft(conn, writer, model="testmodell", brief=brief, ctx=build_context(conn, brief))
    assert result.text.startswith("Nach der Flut") and not result.truncated
    assert writer.calls[0]["temperature"] == wd.TEMPERATURE and writer.calls[0]["max_tokens"] == 18_000
    row = conn.execute("SELECT purpose, prompt_version FROM llm_call WHERE id = ?", (result.call_id,)).fetchone()
    assert tuple(row) == ("entwurf", "entwurf-2")


def test_write_draft_truncated_empty_and_unreachable(conn):
    brief = Brief(brief="Weiter.")
    ctx = build_context(conn, brief)
    assert write_draft(conn, Writer(finish="length"), model="m", brief=brief, ctx=ctx).truncated
    with pytest.raises(DraftError, match="Längengrenze in der Denkphase"):
        write_draft(conn, Writer(text="", finish="length"), model="m", brief=brief, ctx=ctx)
    with pytest.raises(DraftError, match="nicht erreichbar"):
        write_draft(conn, Writer(fail=True), model="m", brief=brief, ctx=ctx)
    assert conn.execute("SELECT count(*) FROM llm_call WHERE error IS NOT NULL").fetchone()[0] == 1


# --- Ablage -----------------------------------------------------------------------------------

def test_store_edit_delete_and_interrupted(conn):
    brief = Brief(brief="Weiter.", title="")
    draft_id = store.create(conn, brief, 3)
    with pytest.raises(store.NotFound):
        store.edit(conn, draft_id, "Text")  # läuft noch
    with pytest.raises(store.NotFound):
        store.delete(conn, draft_id)
    store.interrupted(conn)
    item = store.get(conn, draft_id)
    assert item["status"] == "error" and "neu gestartet" in item["error"]
    other = store.create(conn, brief, 3)
    store.finish(conn, other, wd.Draft(clean_text(DRAFT), False, None, 5), {"after": 3})
    item = store.get(conn, other)
    assert item["title"] == "Nach der Flut" and item["words"] == 24 and item["context"] == {"after": 3}
    store.edit(conn, other, "Neu\n\nEin Satz.")
    assert store.get(conn, other)["edited"] is True
    with pytest.raises(ValueError):
        store.edit(conn, other, "   ")
    store.delete(conn, other)
    assert [d["id"] for d in store.listing(conn)] == [draft_id]


# --- API --------------------------------------------------------------------------------------

@pytest.fixture
def client(settings):
    writer = Writer()
    app = main.create_app(settings, llm_factory=lambda: writer)
    with TestClient(app) as c:
        c.writer = writer
        c.app_ = app
        assert c.post("/api/import?filename=b.txt", content=(DATA / "beispielroman.txt").read_bytes()).status_code == 200
        yield c


def test_api_preview_create_edit_again_delete(client):
    body = {"brief": "Ilka und Jonte reden am Hafen.", "title": "Aussprache", "length": "kurz"}
    preview = client.post("/api/drafts/preview", json=body).json()
    assert preview["after"] == 3 and preview["previous_paragraphs"] == 5 and preview["target_words"] == 1500
    assert preview["prompt_chars"] > 500 and client.writer.calls == []

    started = client.post("/api/drafts", json=body).json()
    assert started["status"] == "running" and started["title"] == "Aussprache"
    client.app_.state.draft_job.wait(5)
    listing = client.get("/api/drafts").json()
    assert listing["job"]["running"] is False and listing["lengths"]["kurz"] == 1500
    done = client.get(f"/api/drafts/{started['id']}").json()
    assert done["status"] == "ok" and done["text"].startswith("Nach der Flut") and done["title"] == "Aussprache"
    assert done["context"]["after"] == 3 and done["words"] == 24

    edited = client.put(f"/api/drafts/{started['id']}", json={"text": "Aussprache\n\nKurz und gut."}).json()
    assert edited["edited"] is True and edited["words"] == 4

    again = client.post(f"/api/drafts/{started['id']}/again").json()
    client.app_.state.draft_job.wait(5)
    assert again["brief"] == {**body, "style": "", "after": None, "styles": []}
    assert [d["id"] for d in client.get("/api/drafts").json()["drafts"]] == [again["id"], started["id"]]
    assert client.delete(f"/api/drafts/{started['id']}").status_code == 200
    assert client.get(f"/api/drafts/{started['id']}").status_code == 404


def test_api_refuses_bad_briefs(client):
    assert client.post("/api/drafts", json={"brief": ""}).status_code == 422
    assert client.post("/api/drafts", json={"brief": "   "}).status_code == 422
    r = client.post("/api/drafts", json={"brief": "x", "after": 99})
    assert r.status_code == 404 and "99" in r.json()["detail"]
    assert client.post("/api/drafts", json={"brief": "x", "length": "riesig"}).status_code == 422


def test_api_one_model_job_at_a_time(client):
    gate = threading.Event()
    client.writer.gate = gate
    started = client.post("/api/drafts", json={"brief": "Weiter."}).json()
    try:
        r = client.post("/api/drafts", json={"brief": "Noch was."})
        assert r.status_code == 409 and "schon ein Entwurf" in r.json()["detail"]
        assert client.post("/api/bible/run").status_code == 409
        assert client.post("/api/summaries/run").status_code == 409
        assert client.delete(f"/api/drafts/{started['id']}").status_code == 404  # läuft noch
    finally:
        gate.set()
        client.app_.state.draft_job.wait(5)
    assert client.get(f"/api/drafts/{started['id']}").json()["status"] == "ok"


def test_api_error_is_kept_with_the_draft(client):
    client.writer.fail = True
    started = client.post("/api/drafts", json={"brief": "Weiter."}).json()
    client.app_.state.draft_job.wait(5)
    item = client.get(f"/api/drafts/{started['id']}").json()
    assert item["status"] == "error" and "nicht erreichbar" in item["error"] and item["context"]["after"] == 3


# --- Stilvorlagen -----------------------------------------------------------------------------

from app.write import styles  # noqa: E402

STYLE = "Kurze Sätze. Viel Wind. Niemand sagt, was er meint.\n„Na?“, fragte sie. Er zuckte die Schultern."


def test_style_catalog_limits_and_order(conn):
    a = styles.create(conn, "Knapp", STYLE, "Dialog")
    b = styles.create(conn, "anders", "Lange, verschachtelte Sätze, die sich Zeit lassen.")
    assert [t["name"] for t in styles.listing(conn)] == ["anders", "Knapp"]
    assert [t["id"] for t in styles.get_many(conn, [b, 999, a, b])] == [b, a]
    with pytest.raises(ValueError, match="3.000 Zeichen"):
        styles.create(conn, "zu lang", "x" * (styles.STYLE_MAX_CHARS + 1))
    with pytest.raises(ValueError):
        styles.create(conn, "  ", STYLE)
    styles.update(conn, a, "Knapp und kühl", STYLE, "")
    assert styles.get_many(conn, [a])[0]["name"] == "Knapp und kühl"
    styles.delete(conn, b)
    with pytest.raises(styles.NotFound):
        styles.delete(conn, b)


def test_passage_from_search_hit_stops_at_paragraph_and_size(conn):
    p = styles.passage(conn, 3, 2)
    assert p["text"].startswith("Ilka saß im Dunkeln") and p["paragraphs"] == 4
    short = styles.passage(conn, 3, 1, max_chars=60)
    assert short["text"] == "Am 3. Oktober kam die Flut."  # am Satzende vor der Grenze gekürzt
    with pytest.raises(styles.NotFound):
        styles.passage(conn, 3, 99)


def test_styles_go_into_prompt_and_take_room_from_previous_chapter(conn, monkeypatch):
    a = styles.create(conn, "Knapp", STYLE, "Dialog")
    monkeypatch.setattr(wd, "PREVIOUS_MAX", 250)
    monkeypatch.setattr(wd, "PREVIOUS_MIN", 50)
    plain = build_context(conn, Brief(brief="Weiter."))
    brief = Brief(brief="Weiter.", styles=[a, 999])
    ctx = build_context(conn, brief)
    assert [t["name"] for t in ctx.styles] == ["Knapp"] and ctx.styles_missing == [999]
    assert sum(map(len, ctx.previous)) < sum(map(len, plain.previous))  # Platz geht an die Vorlage
    prompt = build_prompt(brief, ctx)
    assert "Stilvorlagen des Autors (nur für den Stil, nicht für den Inhalt):" in prompt
    assert f"[Stilvorlage 1: Knapp, Dialog]\n{STYLE}" in prompt
    assert prompt.index("Stilvorlagen des Autors") < prompt.index("Ende des vorigen Kapitels")
    assert ctx.info()["styles"] == [{"id": a, "name": "Knapp", "chars": len(STYLE)}]
    assert "Stilvorlagen" in wd.SYSTEM


def test_copied_phrases_from_templates():
    draft = "Sie ging hinaus. Kurze Sätze. Viel Wind. Niemand sagt, was er meint. Dann Stille."
    assert styles.copied_phrases(draft, [{"text": STYLE}]) == ["Kurze Sätze. Viel Wind. Niemand sagt, was er meint."]
    assert styles.copied_phrases("Ganz eigener Text ohne Übernahme, lang genug für acht Wörter.", [{"text": STYLE}]) == []


def test_api_styles_and_draft_with_styles(client):
    r = client.post("/api/styles", json={"name": "Knapp", "note": "Dialog", "text": STYLE, "chapter_ordinal": 3,
                                         "paragraph": 4})
    style = r.json()
    assert r.status_code == 200 and style["chars"] == len(STYLE) and style["chapter_ordinal"] == 3
    catalog = client.get("/api/styles").json()
    assert catalog["max_chars"] == 3000 and catalog["max_styles"] == 3 and len(catalog["styles"]) == 1
    too_long = client.post("/api/styles", json={"name": "x", "text": "y" * 3001})
    assert too_long.status_code == 422 and "3.000" in too_long.json()["detail"]
    assert client.get("/api/passage", params={"chapter": 1, "paragraph": 3}).json()["text"].startswith("„Sie sind")
    assert client.get("/api/passage", params={"chapter": 9, "paragraph": 1}).status_code == 404

    preview = client.post("/api/drafts/preview", json={"brief": "Weiter.", "styles": [style["id"]]}).json()
    assert preview["styles"] == [{"id": style["id"], "name": "Knapp", "chars": len(STYLE)}]
    assert client.post("/api/drafts", json={"brief": "x", "styles": [1, 2, 3, 4]}).status_code == 422
    assert client.post("/api/drafts", json={"brief": "x", "styles": [999]}).status_code == 404

    client.writer.text = "Titel\n\nKurze Sätze. Viel Wind. Niemand sagt, was er meint. Und dann?"
    started = client.post("/api/drafts", json={"brief": "Weiter.", "styles": [style["id"]]}).json()
    client.app_.state.draft_job.wait(5)
    done = client.get(f"/api/drafts/{started['id']}").json()
    assert done["brief"]["styles"] == [style["id"]]
    assert done["context"]["styles"][0]["name"] == "Knapp"
    assert done["context"]["copied"] == ["Kurze Sätze. Viel Wind. Niemand sagt, was er meint."]
    assert "[Stilvorlage 1: Knapp, Dialog]" in client.writer.calls[-1]["user"]

    assert client.put(f"/api/styles/{style['id']}", json={"name": "Knapper", "text": STYLE}).json()["name"] == "Knapper"
    assert client.delete(f"/api/styles/{style['id']}").status_code == 200
    assert client.put(f"/api/styles/{style['id']}", json={"name": "x", "text": "y"}).status_code == 404
