"""Story-Bibel: Belegprüfung, Namensabgleich, Neu-Lesen, Entscheidungen des Autors. Ohne strata: ein
nachgestelltes Modell antwortet je Kapiteltitel mit festem JSON."""

import json
import re

import pytest
from fastapi.testclient import TestClient

from app import db, main
from app.bible import store, world_store
from app.bible.world import extract_world, known_names
from app.bible.extract import (PROMPT_VERSION, ExtractError, Extraction, extract_chapter, parse_answer,
                               split_parts)
from app.bible.quotes import locate, name_key, quote_in_text
from app.importer.sync import import_file, import_text
from app.llm.client import LLMError, LLMResult
from app.search.passages import chapter_paragraphs
from conftest import DATA

K1, K2, K3 = "Der Leuchtturm von Kranichsand", "Der Brief unter der Treppe", "Sturmflut"


def fig(name, beleg, aliase=(), beschreibung=""):
    return {"name": name, "aliase": list(aliase), "beschreibung": beschreibung, "beleg": beleg}


def rel(von, zu, art, beleg):
    return {"von": von, "zu": zu, "art": art, "beleg": beleg}


ANSWERS = {
    K1: {"figuren": [
        fig("Ilka Brenner", "Ilka Brenner kam an einem Dienstag im März nach Kranichsand.", ["Ilka"], "Erbin"),
        fig("Jonte Matthiesen", "„Jonte Matthiesen. Ich hab den Schlüssel.“", ["Jonte"]),
        fig("Der Onkel", "ohne den Onkel je kennengelernt zu haben"),
        fig("Erfundene Figur", "Dieser Satz steht nirgends im Kapitel."),
    ], "beziehungen": [
        rel("Der Onkel", "Ilka", "Onkel", "ohne den Onkel je kennengelernt zu haben, dem er gehört hatte"),
        rel("Jonte", "Ilka", "Nachbar", "Das steht so nicht im Text."),
    ]},
    K2: {"figuren": [
        fig("Ilka", "In der ersten Nacht schlief Ilka kaum."),
        fig("Jonte", "Mittags klopfte Jonte."),
    ], "beziehungen": []},
    K3: {"figuren": [
        fig("Jonte", "Jonte flickte Netze und sah nicht auf."),
        fig("Dr. Hansen", "Dr. Hansen vom Festland schickte per Funk Grüße"),
        fig("Ilkas Onkel", "Ihr Onkel schrieb, er habe Jonte vor dreißig Jahren aus dem Wasser gezogen", ["Onkel"]),
    ], "beziehungen": [
        rel("Jonte", "Ilkas Onkel", "Schuldner", "Seitdem schulde Jonte ihm etwas"),
    ]},
}


EMPTY_WORLD = {"orte": [], "ereignisse": [], "merkmale": []}


class FakeModel:
    """Antwortet je nach Kapiteltitel im Prompt; zählt Aufrufe. Figuren-Aufrufe stehen in calls, Aufrufe für Orte,
    Ereignisse und Merkmale (schema_name „welt“) in world_calls und werden aus world beantwortet."""

    def __init__(self, answers=None, fail=None, finish=None, world=None):
        self.answers = answers if answers is not None else ANSWERS
        self.world = world or {}
        self.fail = fail or set()
        self.finish = finish
        self.calls = []
        self.world_calls = []
        self.prompts = []

    def chat(self, system, user, **kw):
        title = re.search(r"Kapitel \d+ „([^“]+)“", user).group(1)
        is_world = kw.get("schema_name") == "welt"
        (self.world_calls if is_world else self.calls).append(title)
        self.prompts.append(user)
        if title in self.fail:
            raise LLMError("LLM-Endpunkt nicht erreichbar (ConnectionRefusedError)")
        answer = (self.world.get(title, EMPTY_WORLD) if is_world
                  else self.answers.get(title, {"figuren": [], "beziehungen": []}))
        return LLMResult(text=json.dumps(answer),
                         reasoning="…", model="testmodell", tokens_in=10, tokens_out=20, duration_ms=5, attempts=1,
                         finish_reason=self.finish)


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    db.migrate(c)
    import_file(c, DATA / "beispielroman.txt")
    yield c
    c.close()


def read(conn, model=None, titles=None):
    """Wie ein Lauf: je Kapitel erst Figuren, dann Orte, Ereignisse und Merkmale."""
    model = model or FakeModel()
    for row in conn.execute("SELECT * FROM chapter ORDER BY ordinal").fetchall():
        if titles and row["title"] not in titles:
            continue
        paragraphs = chapter_paragraphs(row["text"])
        try:
            ex = extract_chapter(conn, model, model="testmodell", ordinal=row["ordinal"], title=row["title"],
                                 paragraphs=paragraphs)
            store.apply_extraction(conn, row["id"], row["content_hash"], ex)
        except ExtractError as exc:
            store.record_error(conn, row["id"], row["content_hash"], str(exc))
        try:
            wx = extract_world(conn, model, model="testmodell", ordinal=row["ordinal"], title=row["title"],
                               paragraphs=paragraphs, names=known_names(conn, row["id"]))
            world_store.apply_world(conn, row["id"], row["content_hash"], wx)
        except ExtractError as exc:
            world_store.record_error(conn, row["id"], row["content_hash"], str(exc))
    return model


def figure_id(conn, name):
    return conn.execute("SELECT figure_id FROM figure_alias WHERE alias_key = ?", (name_key(name),)).fetchone()[0]


def names(conn, status="open"):
    return sorted(f["name"] for f in store.figure_list(conn, status))


# --- Zitate und Namen ------------------------------------------------------------------------

def test_name_key_ignores_case_typography_and_umlauts():
    assert name_key("Hans-Peter Müller") == name_key("hans peter mueller") == name_key("HANS–PETER MÜLLER")
    assert name_key("5. Brigade") != name_key("6. Brigade")


def test_quote_matching_is_tolerant_only_of_form():
    text = "„Sie sind die Neue?“, fragte ein Mann, der am Poller lehnte."
    assert quote_in_text('"Sie sind die Neue?", fragte ein Mann', text)
    assert quote_in_text("fragte  ein\nMann, der am Poller lehnte", text)
    assert not quote_in_text("fragte eine Frau, die am Poller lehnte", text)
    assert not quote_in_text("Mann", text)  # zu kurz, belegt nichts


def test_locate_finds_paragraph_also_across_boundary():
    paragraphs = ["Erster Absatz endet hier.", "Zweiter Absatz beginnt so.", "Dritter."]
    assert locate("Zweiter Absatz beginnt", paragraphs) == 2
    assert locate("endet hier. Zweiter Absatz", paragraphs) == 1
    assert locate("kommt nicht vor im Text", paragraphs) is None


def test_split_parts_respects_paragraphs():
    parts = split_parts(["a" * 30, "b" * 30, "c" * 30, "d" * 100], max_chars=70)
    assert [len(p) for p in parts] == [2, 1, 1]
    assert split_parts([]) == []


def test_parse_answer_is_tolerant():
    ex = Extraction()
    parse_answer(json.dumps({"figuren": [fig("A", "beleg a"), {"name": ""}, "kaputt"],
                             "beziehungen": [rel("A", "B", "Freund", "beleg"), {"von": "A"}]}), ex)
    assert [f.name for f in ex.figures] == ["A"] and len(ex.relations) == 1 and ex.skipped == 3
    with pytest.raises(ExtractError):
        parse_answer("kein json", Extraction())


# --- Lesen und Übernehmen --------------------------------------------------------------------

def test_reading_keeps_only_proven_statements(conn):
    read(conn, titles={K1})
    assert names(conn) == ["Der Onkel", "Ilka Brenner", "Jonte Matthiesen"]
    reading = conn.execute("SELECT * FROM bible_reading").fetchone()
    assert reading["status"] == "ok" and reading["prompt_version"] == PROMPT_VERSION
    assert reading["figures"] == 3 and reading["relations"] == 1 and reading["dropped"] == 2
    ev = conn.execute("SELECT paragraph, note FROM evidence WHERE figure_id = ?",
                      (figure_id(conn, "Ilka"),)).fetchall()
    assert [tuple(e) for e in ev] == [(1, "Erbin")]
    assert conn.execute("SELECT count(*) FROM llm_call WHERE purpose = 'bibel.figuren'").fetchone()[0] == 1


def test_same_figure_is_found_across_chapters_by_alias(conn):
    read(conn)
    ilka = store.figure_detail(conn, figure_id(conn, "Ilka"))
    assert ilka["name"] == "Ilka Brenner" and ilka["aliases"] == ["Ilka"]
    assert [e["chapter_ordinal"] for e in ilka["evidence"]] == [1, 2]
    jonte = store.figure_list(conn)[0]
    assert jonte["name"] == "Jonte Matthiesen" and jonte["chapters"] == 3  # häufigste Figur zuerst
    # „Der Onkel“ (Kap. 1) und „Ilkas Onkel“ mit Alias „Onkel“ (Kap. 3) sind verschiedene Namen: zwei Vorschläge
    assert figure_id(conn, "Der Onkel") != figure_id(conn, "Ilkas Onkel")


def test_rereading_changed_chapter_replaces_its_proposals_but_keeps_decisions(conn):
    read(conn)
    store.set_status(conn, "figure", figure_id(conn, "Dr. Hansen"), "confirmed")
    rel_id = conn.execute("SELECT id FROM relation WHERE kind = 'Schuldner'").fetchone()[0]
    store.set_status(conn, "relation", rel_id, "rejected")
    assert store.chapters_to_read(conn) == []

    changed = (DATA / "beispielroman.txt").read_text(encoding="utf-8").replace(
        "Jonte flickte Netze und sah nicht auf.", "Er sah auf.")
    import_text(conn, changed, file_name="neu.txt", file_sha256="2")
    assert [r["title"] for r in store.chapters_to_read(conn)] == [K3]

    answers = {**ANSWERS, K3: {"figuren": [fig("Ilka", "ging Ilka zum Hafen")], "beziehungen": []}}
    read(conn, FakeModel(answers), titles={K3})
    hansen = store.figure_detail(conn, figure_id(conn, "Dr. Hansen"))
    assert hansen["status"] == "confirmed" and hansen["evidence"] == []  # bestätigt bleibt, ohne Beleg
    assert conn.execute("SELECT status FROM relation WHERE id = ?", (rel_id,)).fetchone()[0] == "rejected"
    assert "Ilkas Onkel" in names(conn)  # hängt noch an der verworfenen Beziehung
    jonte = store.figure_detail(conn, figure_id(conn, "Jonte"))
    assert [e["chapter_ordinal"] for e in jonte["evidence"]] == [1, 2]


def test_proposals_without_evidence_disappear(conn):
    read(conn, titles={K2})
    assert names(conn) == ["Ilka", "Jonte"]
    row = conn.execute("SELECT * FROM chapter WHERE title = ?", (K2,)).fetchone()
    store.apply_extraction(conn, row["id"], row["content_hash"], Extraction())
    assert names(conn, "all") == []


def test_rejected_figure_stays_rejected_when_proposed_again(conn):
    read(conn, titles={K3})
    store.set_status(conn, "figure", figure_id(conn, "Dr. Hansen"), "rejected")
    read(conn, titles={K3})
    assert "Dr. Hansen" not in names(conn) and "Dr. Hansen" in names(conn, "rejected")


def test_errors_are_recorded_and_chapter_is_read_again(conn):
    read(conn, FakeModel(fail={K2}))
    overview = store.overview(conn)
    assert overview["chapters"]["errors"] == 1 and overview["chapters"]["current"] == 2
    assert "nicht erreichbar" in overview["chapter_errors"][0]["error"]
    assert [r["title"] for r in store.chapters_to_read(conn)] == [K2]
    # je Durchgang ein Fehler: Figuren, dann Orte und Ereignisse
    assert conn.execute("SELECT count(*) FROM llm_call WHERE error IS NOT NULL").fetchone()[0] == 2
    assert len(overview["chapter_errors"]) == 2


def test_truncated_answer_is_an_error(conn):
    read(conn, FakeModel(finish="length"), titles={K1})
    assert "abgeschnitten" in store.overview(conn)["chapter_errors"][0]["error"]
    assert names(conn, "all") == []


def test_changed_chapter_during_reading_is_not_written(conn):
    row = conn.execute("SELECT * FROM chapter WHERE title = ?", (K2,)).fetchone()
    ex = extract_chapter(conn, FakeModel(), model="m", ordinal=2, title=K2, paragraphs=chapter_paragraphs(row["text"]))
    assert store.apply_extraction(conn, row["id"], "anderer-hash", ex) is None
    assert names(conn, "all") == []


# --- Entscheidungen des Autors ---------------------------------------------------------------

def test_merge_moves_names_evidence_and_relations(conn):
    read(conn)
    onkel, ilkas_onkel = figure_id(conn, "Der Onkel"), figure_id(conn, "Ilkas Onkel")
    store.merge_figures(conn, onkel, ilkas_onkel)
    merged = store.figure_detail(conn, ilkas_onkel)
    assert set(merged["aliases"]) == {"Onkel", "Der Onkel"}
    assert [e["chapter_ordinal"] for e in merged["evidence"]] == [1, 3]
    assert {(r["kind"], r["other"]["name"]) for r in merged["relations"]} == {
        ("Onkel", "Ilka Brenner"), ("Schuldner", "Jonte Matthiesen")}
    assert figure_id(conn, "Der Onkel") == ilkas_onkel
    with pytest.raises(store.NotFound):
        store.figure_detail(conn, onkel)


def test_merge_combines_duplicate_relations(conn):
    read(conn)
    a, b, ilka = figure_id(conn, "Der Onkel"), figure_id(conn, "Ilkas Onkel"), figure_id(conn, "Ilka")
    second = store._relation(conn, b, ilka, "onkel")  # gleiche Beziehung, andere Schreibweise
    conn.execute("INSERT INTO evidence (chapter_id, paragraph, quote, relation_id) VALUES (3, 2, 'Ihr Onkel schrieb', ?)",
                 (second,))
    store.set_status(conn, "relation", second, "confirmed")
    store.merge_figures(conn, a, b)
    rels = [r for r in store.figure_detail(conn, b)["relations"] if r["other"]["id"] == ilka]
    assert len(rels) == 1 and rels[0]["status"] == "confirmed" and len(rels[0]["evidence"]) == 2


def test_rename_adds_alias_and_refuses_names_of_other_figures(conn):
    read(conn)
    onkel = figure_id(conn, "Der Onkel")
    store.rename_figure(conn, onkel, "Onkel Hinnerk")
    assert figure_id(conn, "Onkel Hinnerk") == onkel and "Der Onkel" in store.figure_detail(conn, onkel)["aliases"]
    with pytest.raises(store.NameTaken) as exc:
        store.rename_figure(conn, onkel, "Jonte")
    assert exc.value.figure_name == "Jonte Matthiesen"


# --- API und Hintergrundlauf ------------------------------------------------------------------

@pytest.fixture
def client(settings):
    model = FakeModel()
    app = main.create_app(settings, llm_factory=lambda: model)
    with TestClient(app) as c:
        c.model = model
        c.app_ = app
        raw = (DATA / "beispielroman.txt").read_bytes()
        assert c.post("/api/import?filename=b.txt", content=raw).status_code == 200
        yield c


def run_and_wait(client, **params):
    r = client.post("/api/bible/run", params=params)
    assert r.status_code == 200, r.text
    client.app_.state.bible_job.wait(10)
    return client.get("/api/bible").json()


def test_api_run_reads_missing_chapters_then_nothing(client):
    overview = run_and_wait(client)
    assert overview["job"]["running"] is False and overview["job"]["done"] == 3
    assert overview["chapters"]["current"] == 3 and overview["to_read"] == 0
    assert overview["figures"]["proposed"] == len(client.get("/api/figures").json())
    r = client.post("/api/bible/run")
    assert r.status_code == 409 and "gelesen" in r.json()["detail"]


def test_api_single_chapter_and_everything(client):
    run_and_wait(client)
    chapter_id = client.get("/api/chapters").json()[1]["id"]
    run_and_wait(client, chapter_id=chapter_id)
    assert client.model.calls[-1] == K2
    run_and_wait(client, everything="true")
    assert client.model.calls[-3:] == [K1, K2, K3]
    assert client.post("/api/bible/run", params={"chapter_id": 999}).status_code == 404


def test_api_run_reports_errors(client):
    client.model.fail = {K3}
    overview = run_and_wait(client)
    assert len(overview["job"]["errors"]) == 1 and "Sturmflut" in overview["job"]["errors"][0]
    assert overview["to_read"] == 1


def test_api_decisions(client):
    run_and_wait(client)
    figures = {f["name"]: f for f in client.get("/api/figures").json()}
    jonte = figures["Jonte Matthiesen"]
    assert jonte["aliases"] == ["Jonte"] and jonte["chapters"] == 3

    r = client.patch(f"/api/figures/{jonte['id']}", json={"status": "confirmed"})
    assert r.status_code == 200 and r.json()["status"] == "confirmed"
    assert [f["name"] for f in client.get("/api/figures", params={"status": "confirmed"}).json()] == ["Jonte Matthiesen"]

    r = client.patch(f"/api/figures/{figures['Der Onkel']['id']}", json={"name": "Ilka"})
    assert r.status_code == 409 and "Ilka Brenner" in r.json()["detail"]
    assert client.patch(f"/api/figures/{jonte['id']}", json={"status": "vielleicht"}).status_code == 422

    detail = client.get(f"/api/figures/{jonte['id']}").json()
    relation = detail["relations"][0]
    assert relation["kind"] == "Schuldner" and relation["direction"] == "out" and relation["evidence"]
    assert client.patch(f"/api/relations/{relation['id']}", json={"status": "rejected"}).json()["status"] == "rejected"

    merged = client.post(f"/api/figures/{figures['Der Onkel']['id']}/merge",
                         json={"into": figures["Ilkas Onkel"]["id"]}).json()
    assert merged["name"] == "Ilkas Onkel" and "Der Onkel" in merged["aliases"]
    assert client.get(f"/api/figures/{figures['Der Onkel']['id']}").status_code == 404
    assert client.post(f"/api/figures/{jonte['id']}/merge", json={"into": jonte["id"]}).status_code == 422


def test_api_run_needs_model(settings):
    settings.llm_model = ""
    with TestClient(main.create_app(settings, llm_factory=FakeModel)) as c:
        c.post("/api/import?filename=b.txt", content=(DATA / "beispielroman.txt").read_bytes())
        r = c.post("/api/bible/run")
        assert r.status_code == 409 and "LLM_MODEL" in r.json()["detail"]


def test_import_that_removes_a_chapter_removes_its_proposals(conn):
    read(conn)
    store.set_status(conn, "figure", figure_id(conn, "Ilka"), "confirmed")
    without_k3 = (DATA / "beispielroman.txt").read_text(encoding="utf-8").split("Sturmflut")[0]
    s = import_text(conn, without_k3, file_name="kurz.txt", file_sha256="3")
    assert s.removed == [K3]
    assert "Dr. Hansen" not in names(conn, "all") and "Ilkas Onkel" not in names(conn, "all")
    assert "Ilka Brenner" in names(conn, "confirmed")
    assert conn.execute("SELECT count(*) FROM bible_reading").fetchone()[0] == 2


# --- Bezeichnungen gelten nur im eigenen Kapitel ---------------------------------------------

def test_is_descriptor():
    from app.bible.quotes import is_descriptor
    for name in ["der Händler", "Die Südländer", "sein Vater", "ein Fremder", "ihre Mutter", "unserem Kapitän"]:
        assert is_descriptor(name), name
    for name in ["Jonte", "Dr. Hansen", "Ilkas Onkel", "Seinhart Brodersen", "Der", "Derek Holm", "Einar"]:
        assert not is_descriptor(name), name


HAENDLER = {
    K1: {"figuren": [fig("der Händler", "Der Wind roch nach Tang und Diesel."),
                     fig("Jonte", "„Jonte Matthiesen. Ich hab den Schlüssel.“")],
         "beziehungen": [rel("der Händler", "Jonte", "Kunde", "Der Wind roch nach Tang und Diesel.")]},
    K3: {"figuren": [fig("der Händler", "Jonte flickte Netze und sah nicht auf."),
                     fig("Jonte", "Jonte flickte Netze und sah nicht auf.")], "beziehungen": []},
}


def test_same_descriptor_in_two_chapters_gives_two_figures(conn):
    read(conn, FakeModel(HAENDLER))
    haendler = [f for f in store.figure_list(conn) if f["name"] == "der Händler"]
    assert [(f["chapters"], f["first_chapter"]) for f in haendler] == [(1, 1), (1, 3)]
    assert [f["chapters"] for f in store.figure_list(conn) if f["name"] == "Jonte"] == [2]  # Eigenname verbindet
    read(conn, FakeModel(HAENDLER))  # erneutes Lesen findet die Figur im selben Kapitel wieder
    assert len([f for f in store.figure_list(conn) if f["name"] == "der Händler"]) == 2


def test_renamed_descriptor_becomes_a_name_for_all_chapters(conn):
    read(conn, FakeModel(HAENDLER), titles={K1})
    first = [f for f in store.figure_list(conn) if f["name"] == "der Händler"][0]["id"]
    store.rename_figure(conn, first, "Okke")
    answers = {K3: {"figuren": [fig("Okke", "Jonte flickte Netze und sah nicht auf.")], "beziehungen": []}}
    read(conn, FakeModel(answers), titles={K3})
    assert store.figure_detail(conn, first)["evidence"][-1]["chapter_ordinal"] == 3


def test_migration_binds_existing_descriptors_to_their_first_chapter(tmp_path):
    import shutil
    old = tmp_path / "bis2"
    old.mkdir()
    for f in db.migrations()[:2]:
        shutil.copy(f[1], old / f[1].name)
    c = db.connect(tmp_path / "m.sqlite")
    db.migrate(c, old)
    import_file(c, DATA / "beispielroman.txt")
    ids = [r[0] for r in c.execute("SELECT id FROM chapter ORDER BY ordinal")]
    for name, key in [("der Händler", "derhaendler"), ("Jonte", "jonte"), ("die Fremden", "diefremden")]:
        fid = c.execute("INSERT INTO figure (name) VALUES (?)", (name,)).lastrowid
        c.execute("INSERT INTO figure_alias (figure_id, alias, alias_key) VALUES (?, ?, ?)", (fid, name, key))
        if name != "die Fremden":  # die Fremden ohne Beleg bleiben allgemein
            for ch in (ids[2], ids[1]):
                c.execute("INSERT INTO evidence (chapter_id, paragraph, quote, figure_id) VALUES (?, 1, 'x', ?)",
                          (ch, fid))
    c.commit()
    assert db.migrate(c) == len(db.migrations())
    scope = dict(c.execute("SELECT alias, chapter_id FROM figure_alias").fetchall())
    assert scope == {"der Händler": ids[1], "Jonte": None, "die Fremden": None}
    c.close()


# --- Beziehungen korrigieren -----------------------------------------------------------------

def relation_of(conn, kind):
    return conn.execute("SELECT * FROM relation WHERE kind = ?", (kind,)).fetchone()


def test_edit_relation_target_confirms_and_survives_rereading(conn):
    read(conn)
    r = relation_of(conn, "Schuldner")
    ilka = figure_id(conn, "Ilka")
    new_id = store.update_relation(conn, r["id"], to_id=ilka)
    edited = conn.execute("SELECT * FROM relation WHERE id = ?", (new_id,)).fetchone()
    assert (edited["from_id"], edited["to_id"], edited["status"]) == (r["from_id"], ilka, "confirmed")
    assert conn.execute("SELECT count(*) FROM evidence WHERE relation_id = ?", (new_id,)).fetchone()[0] == 1
    read(conn, titles={K3})  # das Modell schlägt die alte Fassung wieder vor, die Korrektur bleibt
    assert conn.execute("SELECT status FROM relation WHERE id = ?", (new_id,)).fetchone()[0] == "confirmed"


def test_edit_relation_kind_and_direction_and_status_only(conn):
    read(conn)
    r = relation_of(conn, "Onkel")
    store.update_relation(conn, r["id"], from_id=r["to_id"], to_id=r["from_id"], kind="Nichte")
    edited = relation_of(conn, "Nichte")
    assert (edited["from_id"], edited["to_id"], edited["kind_key"]) == (r["to_id"], r["from_id"], "nichte")
    store.update_relation(conn, edited["id"], status="proposed")
    assert relation_of(conn, "Nichte")["status"] == "proposed"


def test_edit_relation_onto_existing_one_combines_them(conn):
    read(conn)
    a, b = relation_of(conn, "Onkel"), relation_of(conn, "Schuldner")
    kept = store.update_relation(conn, a["id"], from_id=b["from_id"], to_id=b["to_id"], kind="schuldner")
    assert kept == b["id"] and relation_of(conn, "Onkel") is None
    assert conn.execute("SELECT count(*) FROM evidence WHERE relation_id = ?", (kept,)).fetchone()[0] == 2


def test_edit_relation_refuses_nonsense(conn):
    read(conn)
    r = relation_of(conn, "Onkel")
    with pytest.raises(ValueError):
        store.update_relation(conn, r["id"], to_id=r["from_id"])
    with pytest.raises(ValueError):
        store.update_relation(conn, r["id"], kind="  ")
    with pytest.raises(store.NotFound):
        store.update_relation(conn, r["id"], to_id=9999)


def test_api_edit_relation_and_overview_totals(client):
    overview = run_and_wait(client)
    assert overview["chapters"]["dropped"] == 2 and overview["chapters"]["duration_ms"] > 0
    jonte = next(f for f in client.get("/api/figures").json() if f["name"] == "Jonte Matthiesen")
    ilka = next(f for f in client.get("/api/figures").json() if f["name"] == "Ilka Brenner")
    rel_ = client.get(f"/api/figures/{jonte['id']}").json()["relations"][0]
    r = client.patch(f"/api/relations/{rel_['id']}", json={"to_id": ilka["id"], "kind": "Beschützer"})
    assert r.status_code == 200 and r.json()["status"] == "confirmed" and r.json()["kind"] == "Beschützer"
    assert client.patch(f"/api/relations/{rel_['id']}", json={"to_id": jonte["id"]}).status_code == 422
    assert client.patch("/api/relations/9999", json={"status": "rejected"}).status_code == 404


# --- Zeit einer Beziehung --------------------------------------------------------------------

def rel_t(von, zu, art, zeit, beleg):
    return {**rel(von, zu, art, beleg), "zeit": zeit}


def test_split_time_moves_time_words_out_of_the_kind():
    from app.bible.extract import split_time
    assert split_time("ehemaliger Diener") == ("Diener", "frueher")
    assert split_time("Ex-Frau", "besteht") == ("Frau", "frueher")
    assert split_time("früherer Herr", "endet") == ("Herr", "endet")
    assert split_time("Diener", "früher") == ("Diener", "frueher")
    assert split_time("Diener", "unsinn") == ("Diener", "besteht")
    assert split_time("Ehemann") == ("Ehemann", "besteht")


DIENER = {
    K1: {"figuren": [fig("Ilka", "Ilka nickte."), fig("Jonte", "„Jonte Matthiesen. Ich hab den Schlüssel.“")],
         "beziehungen": [rel_t("Jonte", "Ilka", "Diener", "beginnt", "„Jonte Matthiesen. Ich hab den Schlüssel.“")]},
    K2: {"figuren": [], "beziehungen": [
        rel_t("Jonte", "Ilka", "Diener", "besteht", "Mittags klopfte Jonte. Er brachte Brötchen"),
        rel_t("Jonte", "Ilka", "Diener", "endet", "Den Umschlag bemerkte er sofort, sagte aber nichts.")]},
    K3: {"figuren": [], "beziehungen": [
        rel_t("Jonte", "Ilka", "ehemaliger Diener", "besteht", "Zum ersten Mal duzte er sie.")]},
}


def test_one_relation_with_a_course_over_the_chapters(conn):
    read(conn, FakeModel(DIENER))
    rows = conn.execute("SELECT kind FROM relation").fetchall()
    assert [r[0] for r in rows] == ["Diener"]  # „ehemaliger Diener“ ist dieselbe Beziehung, nur später
    detail = store.figure_detail(conn, figure_id(conn, "Jonte"))
    (relation,) = detail["relations"]
    assert [(t["chapter_ordinal"], t["time"]) for t in relation["timeline"]] == [
        (1, "beginnt"), (2, "besteht"), (2, "endet"), (3, "frueher")]
    assert [e["time"] for e in relation["evidence"]] == ["beginnt", "besteht", "endet", "frueher"]
    assert all(e["time"] is None for e in detail["evidence"])  # Belege für die Figur selbst haben keine Zeit


def test_prompt_change_makes_read_chapters_stale(conn, monkeypatch):
    read(conn)
    assert store.chapters_to_read(conn) == []
    monkeypatch.setattr(store, "PROMPT_VERSION", "figuren-x")
    assert len(store.chapters_to_read(conn)) == 3
    assert store.overview(conn)["chapters"]["outdated"] == 3


def test_migration_marks_existing_relation_evidence_as_current(tmp_path):
    import shutil
    old = tmp_path / "bis3"
    old.mkdir()
    for f in db.migrations()[:3]:
        shutil.copy(f[1], old / f[1].name)
    c = db.connect(tmp_path / "m.sqlite")
    db.migrate(c, old)
    import_file(c, DATA / "beispielroman.txt")
    a = c.execute("INSERT INTO figure (name) VALUES ('A')").lastrowid
    b = c.execute("INSERT INTO figure (name) VALUES ('B')").lastrowid
    r = c.execute("INSERT INTO relation (from_id, to_id, kind, kind_key) VALUES (?, ?, 'Diener', 'diener')",
                  (a, b)).lastrowid
    c.execute("INSERT INTO evidence (chapter_id, paragraph, quote, relation_id) VALUES (1, 1, 'x', ?)", (r,))
    c.execute("INSERT INTO evidence (chapter_id, paragraph, quote, figure_id) VALUES (1, 1, 'x', ?)", (a,))
    c.commit()
    db.migrate(c)
    assert dict(c.execute("SELECT figure_id IS NULL, time_aspect FROM evidence").fetchall()) == {
        1: "besteht", 0: None}
    c.close()


# --- Zeit vom Autor festgelegt ---------------------------------------------------------------

def diener(conn):
    return conn.execute("SELECT id, status FROM relation WHERE kind = 'Diener'").fetchone()


def course(conn):
    (relation,) = store.figure_detail(conn, figure_id(conn, "Jonte"))["relations"]
    return [(t["chapter_ordinal"], t["time"], t["by"]) for t in relation["timeline"]]


def test_author_time_overrides_model_confirms_and_survives_rereading(conn):
    read(conn, FakeModel(DIENER))
    chapters = [r[0] for r in conn.execute("SELECT id FROM chapter ORDER BY ordinal")]
    rel_id = diener(conn)["id"]
    store.set_relation_time(conn, rel_id, chapters[1], "besteht")  # Kap. 2: nicht beendet
    assert course(conn) == [(1, "beginnt", "modell"), (2, "besteht", "autor"), (3, "frueher", "modell")]
    assert diener(conn)["status"] == "confirmed"
    read(conn, FakeModel(DIENER))
    assert course(conn) == [(1, "beginnt", "modell"), (2, "besteht", "autor"), (3, "frueher", "modell")]
    store.set_relation_time(conn, rel_id, chapters[1], None)  # zurück zum Modell
    assert course(conn)[1:3] == [(2, "besteht", "modell"), (2, "endet", "modell")]


def test_author_time_for_chapter_without_evidence(conn):
    read(conn, FakeModel({K1: DIENER[K1]}))
    chapters = [r[0] for r in conn.execute("SELECT id FROM chapter ORDER BY ordinal")]
    store.set_relation_time(conn, diener(conn)["id"], chapters[2], "endet")
    assert course(conn) == [(1, "beginnt", "modell"), (3, "endet", "autor")]
    with pytest.raises(ValueError):
        store.set_relation_time(conn, diener(conn)["id"], chapters[2], "irgendwann")
    with pytest.raises(store.NotFound):
        store.set_relation_time(conn, diener(conn)["id"], 9999, "endet")


def test_author_times_move_when_relations_are_combined(conn):
    read(conn, FakeModel(DIENER))
    chapters = [r[0] for r in conn.execute("SELECT id FROM chapter ORDER BY ordinal")]
    jonte, ilka = figure_id(conn, "Jonte"), figure_id(conn, "Ilka")
    other = store._relation(conn, jonte, ilka, "Knecht")
    conn.commit()
    store.set_relation_time(conn, other, chapters[2], "endet")
    store.update_relation(conn, other, kind="Diener")  # Knecht ist dasselbe wie Diener
    assert (3, "endet", "autor") in course(conn)


def test_api_set_relation_time(client):
    run_and_wait(client)
    jonte = next(f for f in client.get("/api/figures").json() if f["name"] == "Jonte Matthiesen")
    rel_ = client.get(f"/api/figures/{jonte['id']}").json()["relations"][0]
    chapter = client.get("/api/chapters").json()[0]["id"]
    r = client.put(f"/api/relations/{rel_['id']}/times/{chapter}", json={"time": "frueher"})
    assert r.status_code == 200
    timeline = client.get(f"/api/figures/{jonte['id']}").json()["relations"][0]["timeline"]
    assert {"chapter_id": chapter, "chapter_ordinal": 1, "time": "frueher", "by": "autor"} in timeline
    assert client.put(f"/api/relations/{rel_['id']}/times/{chapter}", json={"time": "bald"}).status_code == 422
    assert client.put(f"/api/relations/9999/times/{chapter}", json={"time": "endet"}).status_code == 404
    assert client.put(f"/api/relations/{rel_['id']}/times/{chapter}", json={"time": None}).status_code == 200


# --- Nach Kapitel filtern, Beziehungen von Hand ----------------------------------------------

def chapter_ids(conn):
    return [r[0] for r in conn.execute("SELECT id FROM chapter ORDER BY ordinal")]


def test_figure_list_by_chapter(conn):
    read(conn)
    k1, k2, k3 = chapter_ids(conn)
    assert sorted(f["name"] for f in store.figure_list(conn, chapter_id=k2)) == ["Ilka Brenner", "Jonte Matthiesen"]
    in_k3 = sorted(f["name"] for f in store.figure_list(conn, chapter_id=k3))
    assert in_k3 == ["Dr. Hansen", "Ilkas Onkel", "Jonte Matthiesen"]
    # über eine festgelegte Zeit kommt eine Figur auch in einem Kapitel ohne Beleg vor
    onkel = conn.execute("SELECT id FROM relation WHERE kind = 'Onkel'").fetchone()[0]
    store.set_relation_time(conn, onkel, k2, "besteht")
    assert "Der Onkel" in [f["name"] for f in store.figure_list(conn, chapter_id=k2)]
    store.set_status(conn, "figure", figure_id(conn, "Dr. Hansen"), "rejected")
    assert "Dr. Hansen" not in [f["name"] for f in store.figure_list(conn, chapter_id=k3)]


def test_create_relation_by_hand(conn):
    read(conn)
    k1, k2, k3 = chapter_ids(conn)
    hansen, ilka = figure_id(conn, "Dr. Hansen"), figure_id(conn, "Ilka")
    rid = store.create_relation(conn, hansen, ilka, "Arzt", chapter_id=k3, time="beginnt")
    rel_ = store.figure_detail(conn, hansen)["relations"][0]
    assert (rel_["id"], rel_["kind"], rel_["status"], rel_["origin"], rel_["evidence"]) == (
        rid, "Arzt", "confirmed", "autor", [])
    assert [(t["chapter_ordinal"], t["time"], t["by"]) for t in rel_["timeline"]] == [(3, "beginnt", "autor")]
    read(conn)  # erneutes Lesen lässt die Eintragung ohne Beleg stehen
    assert store.figure_detail(conn, hansen)["relations"][0]["id"] == rid
    # dieselbe Beziehung noch einmal: keine Doppelung, nur bestätigen
    assert store.create_relation(conn, hansen, ilka, "arzt") == rid
    onkel = conn.execute("SELECT * FROM relation WHERE kind = 'Onkel'").fetchone()
    assert store.create_relation(conn, onkel["from_id"], onkel["to_id"], "Onkel") == onkel["id"]
    assert conn.execute("SELECT status, origin FROM relation WHERE id = ?", (onkel["id"],)).fetchone()[:] == (
        "confirmed", "modell")


def test_create_relation_refuses_nonsense(conn):
    read(conn)
    a, b = figure_id(conn, "Ilka"), figure_id(conn, "Jonte")
    for kwargs in [dict(kind=" "), dict(kind="X", time="besteht"), dict(kind="X", chapter_id=1, time="bald")]:
        with pytest.raises(ValueError):
            store.create_relation(conn, a, b, **kwargs)
    with pytest.raises(ValueError):
        store.create_relation(conn, a, a, "Freund")
    with pytest.raises(store.NotFound):
        store.create_relation(conn, a, 9999, "Freund")
    with pytest.raises(store.NotFound):
        store.create_relation(conn, a, b, "Freund", chapter_id=9999)


def test_api_filter_and_create_relation(client):
    run_and_wait(client)
    chapters = client.get("/api/chapters").json()
    names = [f["name"] for f in client.get("/api/figures", params={"chapter_id": chapters[1]["id"]}).json()]
    assert sorted(names) == ["Ilka Brenner", "Jonte Matthiesen"]
    figs = {f["name"]: f["id"] for f in client.get("/api/figures").json()}
    r = client.post("/api/relations", json={"from_id": figs["Dr. Hansen"], "to_id": figs["Ilka Brenner"],
                                            "kind": "Arzt", "chapter_id": chapters[2]["id"], "time": "endet"})
    assert r.status_code == 200 and r.json()["origin"] == "autor" and r.json()["status"] == "confirmed"
    bad = client.post("/api/relations", json={"from_id": figs["Dr. Hansen"], "to_id": figs["Dr. Hansen"],
                                              "kind": "Arzt"})
    assert bad.status_code == 422 and "zwei verschiedene" in bad.json()["detail"]
    assert client.post("/api/relations", json={"from_id": 9999, "to_id": figs["Dr. Hansen"],
                                                "kind": "Arzt"}).status_code == 404


# --- Gezielter Durchgang für eine Person -----------------------------------------------------

def test_focus_by_free_name_finds_chapters_by_text(conn):
    focus, ids = store.focus_for(conn, name="Hansen")
    assert focus.name == "Hansen" and focus.aliases == ()
    assert ids == [chapter_ids(conn)[2]]
    with pytest.raises(ValueError):
        store.focus_for(conn, name=" ")


def test_focus_for_known_figure_uses_its_names_and_chapters(conn):
    read(conn)
    focus, ids = store.focus_for(conn, name="Jonte")  # Name gehört schon zu „Jonte Matthiesen“
    assert focus.name == "Jonte Matthiesen" and "Jonte" in focus.aliases
    assert ids == chapter_ids(conn)
    onkel = figure_id(conn, "Der Onkel")
    focus, ids = store.focus_for(conn, figure_id=onkel)
    assert ids[0] == chapter_ids(conn)[0]  # Kapitel seiner Belege, Bezeichnung nur dort
    with pytest.raises(store.NotFound):
        store.focus_for(conn, figure_id=9999)


def test_descriptor_matches_without_article():
    assert store._mentioned("Er gab dem Händler das Geld.", ["der Händler"])
    assert not store._mentioned("Er gab dem Fischer das Geld.", ["der Händler"])


def test_focus_pass_adds_without_replacing(conn):
    read(conn)
    k3 = chapter_ids(conn)[2]
    before = conn.execute("SELECT count(*) FROM evidence WHERE chapter_id = ?", (k3,)).fetchone()[0]
    reading = conn.execute("SELECT * FROM bible_reading WHERE chapter_id = ?", (k3,)).fetchone()
    answers = {K3: {"figuren": [fig("Dr. Hansen", "Dr. Hansen vom Festland schickte per Funk Grüße")],
                    "beziehungen": [rel_t("Dr. Hansen", "Jonte", "Bekannter", "besteht",
                                          "schickte per Funk Grüße, z. B. an Jonte und die Fischer")]}}
    model = FakeModel(answers)
    row = conn.execute("SELECT * FROM chapter WHERE id = ?", (k3,)).fetchone()
    focus, _ = store.focus_for(conn, name="Dr. Hansen")
    ex = extract_chapter(conn, model, model="m", ordinal=3, title=K3, paragraphs=chapter_paragraphs(row["text"]),
                         focus=focus)
    counts = store.apply_extraction(conn, k3, row["content_hash"], ex, additive=True)
    assert counts == {"figures": 1, "relations": 1, "dropped": 0}
    assert model.prompts[0].startswith("In diesem Durchgang geht es um die Figur „Dr. Hansen“")
    assert conn.execute("SELECT count(*) FROM evidence WHERE chapter_id = ?", (k3,)).fetchone()[0] == before + 1
    assert conn.execute("SELECT * FROM bible_reading WHERE chapter_id = ?", (k3,)).fetchone()[:] == reading[:]
    assert [r["kind"] for r in store.figure_detail(conn, figure_id(conn, "Dr. Hansen"))["relations"]] == ["Bekannter"]
    assert conn.execute("SELECT count(*) FROM llm_call WHERE purpose = 'bibel.figur'").fetchone()[0] == 1


def test_api_focus_run(client):
    run_and_wait(client)
    before = client.get("/api/bible").json()["chapters"]
    r = client.post("/api/bible/run", params={"name": "Hansen"})
    assert r.status_code == 200 and r.json()["focus"] == "Hansen" and r.json()["total"] == 1
    client.app_.state.bible_job.wait(10)
    assert client.model.calls[-1] == K3
    after = client.get("/api/bible").json()
    assert after["chapters"] == before and after["job"]["focus"] == "Hansen"  # Lesestand unverändert
    # Fehler im gezielten Durchgang ändert den Lesestand nicht
    client.model.fail = {K3}
    client.post("/api/bible/run", params={"name": "Hansen"})
    client.app_.state.bible_job.wait(10)
    assert client.get("/api/bible").json()["chapters"]["errors"] == 0
    client.model.fail = set()
    figs = {f["name"]: f["id"] for f in client.get("/api/figures").json()}
    chapter = client.get("/api/chapters").json()[1]["id"]
    r = client.post("/api/bible/run", params={"figure_id": figs["Jonte Matthiesen"], "chapter_id": chapter})
    assert r.json()["total"] == 1 and r.json()["focus"] == "Jonte Matthiesen"
    client.app_.state.bible_job.wait(10)
    assert client.post("/api/bible/run", params={"name": "Okke"}).status_code == 409
    assert client.post("/api/bible/run", params={"figure_id": 9999}).status_code == 404


# --- Aufteilen: falsch Zusammengeführtes lösen -----------------------------------------------

def wrongly_merged(conn):
    """Der Onkel (Kap. 1) und Ilkas Onkel (Kap. 3) werden zusammengeführt, obwohl es zwei Figuren sind."""
    read(conn)
    store.merge_figures(conn, figure_id(conn, "Der Onkel"), figure_id(conn, "Ilkas Onkel"))
    return figure_id(conn, "Ilkas Onkel")


def test_split_undoes_a_wrong_merge(conn):
    merged = wrongly_merged(conn)
    detail = store.figure_detail(conn, merged)
    der_onkel = next(n["id"] for n in detail["names"] if n["alias"] == "Der Onkel")
    onkel_rel = next(r["id"] for r in detail["relations"] if r["kind"] == "Onkel")
    k1 = chapter_ids(conn)[0]
    new = store.split_figure(conn, merged, alias_ids=[der_onkel], chapter_ids=[k1], relation_ids=[onkel_rel],
                             name="Onkel Hinnerk")
    split_off = store.figure_detail(conn, new)
    assert (split_off["name"], split_off["status"]) == ("Onkel Hinnerk", "confirmed")
    assert split_off["aliases"] == ["Der Onkel"]
    assert [e["chapter_ordinal"] for e in split_off["evidence"]] == [1]
    assert [(r["kind"], r["other"]["name"]) for r in split_off["relations"]] == [("Onkel", "Ilka Brenner")]
    rest = store.figure_detail(conn, merged)
    assert [e["chapter_ordinal"] for e in rest["evidence"]] == [3]
    assert [r["kind"] for r in rest["relations"]] == ["Schuldner"] and "Der Onkel" not in rest["aliases"]
    # der Name wandert mit: erneutes Lesen von Kapitel 1 findet die abgetrennte Figur
    read(conn, titles={K1})
    assert figure_id(conn, "Der Onkel") == new
    assert [e["chapter_ordinal"] for e in store.figure_detail(conn, new)["evidence"]] == [1]


def test_split_into_existing_figure_and_combines_relations(conn):
    merged = wrongly_merged(conn)
    hansen = figure_id(conn, "Dr. Hansen")
    store.create_relation(conn, hansen, figure_id(conn, "Ilka"), "Onkel")
    onkel_rel = conn.execute("SELECT id FROM relation WHERE kind = 'Onkel' AND from_id = ?", (merged,)).fetchone()[0]
    assert store.split_figure(conn, merged, relation_ids=[onkel_rel], into=hansen) == hansen
    rels = store.figure_detail(conn, hansen)["relations"]
    assert len(rels) == 1 and len(rels[0]["evidence"]) == 1  # zusammengelegt, Beleg mitgenommen


def test_split_keeps_main_name_and_refuses_nonsense(conn):
    merged = wrongly_merged(conn)
    main_alias = conn.execute("SELECT id FROM figure_alias WHERE figure_id = ? AND alias = 'Ilkas Onkel'",
                              (merged,)).fetchone()[0]
    store.split_figure(conn, merged, alias_ids=[main_alias], chapter_ids=[chapter_ids(conn)[0]], name="Neu")
    assert figure_id(conn, "Ilkas Onkel") == merged  # Hauptname bleibt
    with pytest.raises(ValueError):
        store.split_figure(conn, merged, name="X")  # nichts gewählt
    with pytest.raises(ValueError):
        store.split_figure(conn, merged, chapter_ids=[1])  # kein Ziel
    with pytest.raises(ValueError):
        store.split_figure(conn, merged, chapter_ids=[1], into=merged)
    with pytest.raises(store.NameTaken):
        store.split_figure(conn, merged, chapter_ids=[1], name="Jonte")
    assert names(conn, "all").count("X") == 0


def test_api_split(client):
    run_and_wait(client)
    figs = {f["name"]: f["id"] for f in client.get("/api/figures").json()}
    client.post(f"/api/figures/{figs['Der Onkel']}/merge", json={"into": figs["Ilkas Onkel"]})
    detail = client.get(f"/api/figures/{figs['Ilkas Onkel']}").json()
    alias = next(n["id"] for n in detail["names"] if n["alias"] == "Der Onkel")
    chapter = client.get("/api/chapters").json()[0]["id"]
    r = client.post(f"/api/figures/{figs['Ilkas Onkel']}/split",
                    json={"alias_ids": [alias], "chapter_ids": [chapter], "name": "Onkel Hinnerk"})
    assert r.status_code == 200 and r.json()["name"] == "Onkel Hinnerk" and r.json()["aliases"] == ["Der Onkel"]
    bad = client.post(f"/api/figures/{figs['Ilkas Onkel']}/split", json={"name": "Y"})
    assert bad.status_code == 422 and "Nichts ausgewählt" in bad.json()["detail"]
    taken = client.post(f"/api/figures/{figs['Ilkas Onkel']}/split", json={"chapter_ids": [chapter], "name": "Jonte"})
    assert taken.status_code == 409


# --- Graphansicht ----------------------------------------------------------------------------

def test_graph_state_follows_the_course_of_a_relation(conn):
    from app.bible.graph import graph_data
    read(conn, FakeModel(DIENER))
    states = [graph_data(conn, until=n, include_proposed=True)["edges"][0]["state"] for n in (1, 2, 3)]
    assert states == ["aktiv", "vergangen", "vergangen"]
    g = graph_data(conn, include_proposed=True)
    assert g["until"] == 3 and len(g["chapters"]) == 3
    edge = g["edges"][0]
    assert (edge["kind"], edge["since"], edge["last_time"], edge["last_chapter"]) == ("Diener", 1, "frueher", 3)
    assert {n["name"] for n in g["nodes"]} == {"Ilka", "Jonte"}


def test_graph_shows_only_confirmed_by_default_and_hides_later_relations(conn):
    from app.bible.graph import graph_data
    read(conn)
    assert graph_data(conn)["edges"] == [] and graph_data(conn)["nodes"] == []
    schuld = conn.execute("SELECT * FROM relation WHERE kind = 'Schuldner'").fetchone()
    for fid in (schuld["from_id"], schuld["to_id"]):
        store.set_status(conn, "figure", fid, "confirmed")
    store.set_status(conn, "relation", schuld["id"], "confirmed")
    assert [e["kind"] for e in graph_data(conn)["edges"]] == ["Schuldner"]
    assert graph_data(conn, until=2)["edges"] == []  # Schuldner ist erst in Kapitel 3 belegt
    store.set_status(conn, "figure", schuld["to_id"], "rejected")
    assert graph_data(conn)["edges"] == []  # verworfene Figur: Kante fällt weg


def test_graph_manual_relation_without_chapter_is_always_active_and_isolated_figures(conn):
    from app.bible.graph import graph_data
    read(conn)
    hansen, ilka = figure_id(conn, "Dr. Hansen"), figure_id(conn, "Ilka")
    for fid in (hansen, ilka):
        store.set_status(conn, "figure", fid, "confirmed")
    store.create_relation(conn, hansen, ilka, "Arzt")
    g1 = graph_data(conn, until=1)
    assert [(e["kind"], e["state"], e["since"]) for e in g1["edges"]] == [("Arzt", "aktiv", None)]
    store.set_status(conn, "figure", figure_id(conn, "Jonte"), "confirmed")
    assert "Jonte Matthiesen" not in {n["name"] for n in graph_data(conn)["nodes"]}
    with_isolated = {n["name"]: n for n in graph_data(conn, include_isolated=True)["nodes"]}
    assert with_isolated["Jonte Matthiesen"]["degree"] == 0 and with_isolated["Jonte Matthiesen"]["chapters"] == 3


def test_graph_chapter_range_shows_what_happens_there(conn):
    from app.bible.graph import graph_data
    read(conn)
    kinds = lambda g: sorted(e["kind"] for e in g["edges"])  # noqa: E731
    assert kinds(graph_data(conn, include_proposed=True)) == ["Onkel", "Schuldner"]
    g = graph_data(conn, start=2, until=3, include_proposed=True)
    assert (g["start"], g["until"]) == (2, 3) and kinds(g) == ["Schuldner"]  # „Onkel“ nur in Kapitel 1 belegt
    assert kinds(graph_data(conn, start=2, until=2, include_proposed=True)) == []
    isolated = {n["name"]: n["chapters"] for n in graph_data(conn, start=2, until=2, include_proposed=True,
                                                             include_isolated=True)["nodes"]}
    assert isolated == {"Ilka Brenner": 1, "Jonte Matthiesen": 1}  # nur wer in Kapitel 2 vorkommt, Kapitel im Bereich
    store.create_relation(conn, figure_id(conn, "Dr. Hansen"), figure_id(conn, "Ilka"), "Arzt")
    assert kinds(graph_data(conn, start=2, until=2, include_proposed=True)) == ["Arzt"]  # ohne Kapitel: immer
    assert graph_data(conn, start=3, until=1)["start"] == 1  # Anfang nach dem Ende: auf das Ende begrenzt


def test_api_graph(client):
    run_and_wait(client)
    g = client.get("/api/graph", params={"proposed": "true", "until": 1}).json()
    assert g["until"] == 1 and [e["kind"] for e in g["edges"]] == ["Onkel"]
    assert client.get("/api/graph", params={"until": 99}).json()["until"] == 3
    g = client.get("/api/graph", params={"proposed": "true", "start": 3, "until": 3}).json()
    assert g["start"] == 3 and [e["kind"] for e in g["edges"]] == ["Schuldner"]


# --- Rolle einer Figur ------------------------------------------------------------------------

def test_role_filter_and_sort(conn):
    read(conn)
    store.set_role(conn, figure_id(conn, "Dr. Hansen"), "haupt")
    store.set_role(conn, figure_id(conn, "Ilka"), "neben")
    store.set_role(conn, figure_id(conn, "Der Onkel"), "sonstige")
    by_role = [(f["name"], f["role"]) for f in store.figure_list(conn, sort="role")]
    assert by_role[:3] == [("Dr. Hansen", "haupt"), ("Ilka Brenner", "neben"), ("Der Onkel", "sonstige")]
    assert {r for _, r in by_role[3:]} == {None}
    assert [f["name"] for f in store.figure_list(conn, role="haupt")] == ["Dr. Hansen"]
    assert "Jonte Matthiesen" in [f["name"] for f in store.figure_list(conn, role="keine")]
    assert "Dr. Hansen" not in [f["name"] for f in store.figure_list(conn, role="keine")]
    names = [f["name"] for f in store.figure_list(conn, sort="name")]
    assert names == sorted(names, key=str.casefold)
    store.set_role(conn, figure_id(conn, "Dr. Hansen"), None)
    assert store.figure_detail(conn, figure_id(conn, "Dr. Hansen"))["role"] is None
    with pytest.raises(ValueError):
        store.set_role(conn, figure_id(conn, "Ilka"), "statist")
    with pytest.raises(ValueError):
        store.figure_list(conn, sort="alter")
    with pytest.raises(store.NotFound):
        store.set_role(conn, 999, "haupt")


def test_role_survives_rereading_and_merge_keeps_one(conn):
    read(conn)
    ilka, jonte = figure_id(conn, "Ilka"), figure_id(conn, "Jonte")
    store.set_role(conn, jonte, "haupt")
    read(conn)
    assert store.figure_detail(conn, jonte)["role"] == "haupt"
    store.merge_figures(conn, jonte, ilka)  # Ilka ohne Rolle übernimmt die von Jonte
    assert store.figure_detail(conn, ilka)["role"] == "haupt"
    onkel = figure_id(conn, "Der Onkel")
    store.set_role(conn, onkel, "sonstige")
    store.merge_figures(conn, onkel, ilka)  # das Ziel behält seine Rolle
    assert store.figure_detail(conn, ilka)["role"] == "haupt"


def test_api_role(client):
    run_and_wait(client)
    fid = client.get("/api/figures").json()[0]["id"]
    assert client.patch(f"/api/figures/{fid}", json={"role": "haupt"}).json()["role"] == "haupt"
    assert [f["id"] for f in client.get("/api/figures", params={"role": "haupt"}).json()] == [fid]
    assert client.get("/api/figures", params={"sort": "role"}).json()[0]["id"] == fid
    assert client.patch(f"/api/figures/{fid}", json={"role": "keine"}).json()["role"] is None
    assert client.patch(f"/api/figures/{fid}", json={"role": "statist"}).status_code == 422
    assert client.get("/api/figures", params={"sort": "alter"}).status_code == 422
