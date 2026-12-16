"""Story-Bibel Teil 2: Orte, Ereignisse, Merkmale und Widerspruchswarnungen. Ohne strata: das nachgestellte Modell
aus test_bible.py antwortet je Kapiteltitel mit festem JSON."""

import pytest
from fastapi.testclient import TestClient

from app import db, main
from app.answer.ask import bible_facts
from app.bible import store, world_store
from app.bible.quotes import name_key
from app.bible.world import parse_answer, WorldExtraction
from app.importer.sync import import_file, import_text
from conftest import DATA
from test_bible import K1, K2, K3, FakeModel, read


def ort(name, beleg, aliase=(), beschreibung=""):
    return {"name": name, "aliase": list(aliase), "beschreibung": beschreibung, "beleg": beleg}


def ereignis(was, beleg, beteiligte=(), ort="", zeit=""):
    return {"was": was, "beteiligte": list(beteiligte), "ort": ort, "zeitangabe": zeit, "beleg": beleg}


def merkmal(figur, art, wert, beleg):
    return {"figur": figur, "merkmal": art, "wert": wert, "beleg": beleg}


WORLD = {
    K1: {"orte": [
        ort("Kranichsand", "Ilka Brenner kam an einem Dienstag im März nach Kranichsand.", beschreibung="Insel"),
        ort("der Hafen", "Der Bus hielt am Hafen"),
        ort("Leuchtturm", "Am Ende der Mole stand der Leuchtturm, rot und weiß gestreift", ["der Turm"]),
        ort("Atlantis", "Dieser Ort steht nirgends."),
    ], "ereignisse": [
        ereignis("Ilka kommt in Kranichsand an", "Ilka Brenner kam an einem Dienstag im März nach Kranichsand.",
                 ["Ilka", "der Busfahrer"], "Kranichsand", "an einem Dienstag im März"),
        ereignis("Erfunden", "Das ist nie passiert."),
    ], "merkmale": [
        merkmal("Jonte", "Augen", "graue Augen", "Er hatte graue Augen und einen Bart"),
        merkmal("Ilka", "Alter", "zweiunddreißig", "Sie war zweiunddreißig Jahre alt"),
        merkmal("Niemand Bekanntes", "Haarfarbe", "rot", "Der Wind roch nach Tang und Diesel."),
    ]},
    K2: {"orte": [], "ereignisse": [
        ereignis("Ilka findet einen Umschlag unter der Treppe", "Am Morgen fand sie unter der untersten Treppenstufe "
                 "einen Umschlag.", ["Ilka"], "Leuchtturm", "am Morgen"),
    ], "merkmale": [
        merkmal("Jonte", "Augenfarbe", "blau", "Mittags klopfte Jonte."),
        merkmal("Ilka", "Alter", "vierzig", "In der ersten Nacht schlief Ilka kaum."),
    ]},
    K3: {"orte": [
        ort("Leuchtturm", "Das Wasser stieg bis an die zweite Stufe des Turms"),
        ort("der Hafen", "ging Ilka zum Hafen"),
    ], "ereignisse": [
        ereignis("Die Sturmflut überschwemmt die Insel", "Am 3. Oktober kam die Flut.", zeit="Am 3. Oktober"),
        ereignis("Ilka liest den Brief ihres Onkels", "Ilka saß im Dunkeln und las endlich den Brief.", ["Ilka"]),
    ], "merkmale": []},
}


def model(**kw):
    return FakeModel(world=WORLD, **kw)


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    db.migrate(c)
    import_file(c, DATA / "beispielroman.txt")
    yield c
    c.close()


def fid(conn, name):
    return conn.execute("SELECT figure_id FROM figure_alias WHERE alias_key = ?", (name_key(name),)).fetchone()[0]


def place_names(conn, status="open"):
    return sorted(p["name"] for p in world_store.place_list(conn, status))


def chapter(conn, title):
    return conn.execute("SELECT * FROM chapter WHERE title = ?", (title,)).fetchone()


# --- Lesen ------------------------------------------------------------------------------------

def test_parse_answer_is_tolerant():
    into = WorldExtraction()
    parse_answer('{"orte": [{"name": "A"}, {"name": "Hof", "beleg": "x"}], "ereignisse": [{"was": "", "beleg": "y"}],'
                 ' "merkmale": [{"figur": "F", "merkmal": "Alter", "wert": "5", "beleg": "z"}, 3]}', into)
    assert [p.name for p in into.places] == ["Hof"] and into.places[0].aliases == []
    assert len(into.facts) == 1 and into.skipped == 3


def test_reading_keeps_only_proven_places_events_and_facts(conn):
    read(conn, model())
    # „der Hafen“ ist eine Bezeichnung: in Kapitel 1 und 3 zwei Orte. „Leuchtturm“ ist ein Name: ein Ort.
    assert place_names(conn) == ["Kranichsand", "Leuchtturm", "der Hafen", "der Hafen"]
    tower = next(p for p in world_store.place_list(conn) if p["name"] == "Leuchtturm")
    assert tower["chapters"] == 3 and tower["aliases"] == ["der Turm"] and tower["events"] == 1
    events = world_store.event_list(conn)
    assert [e["summary"] for e in events] == [
        "Ilka kommt in Kranichsand an", "Ilka findet einen Umschlag unter der Treppe",
        "Die Sturmflut überschwemmt die Insel", "Ilka liest den Brief ihres Onkels"]
    first = events[0]
    assert first["figures"] == [{"id": fid(conn, "Ilka"), "name": "Ilka Brenner"}]
    assert first["others"] == ["der Busfahrer"] and first["place_name"] == "Kranichsand"
    assert first["story_time"] == "an einem Dienstag im März" and first["paragraph"] == 1
    reading = conn.execute("SELECT * FROM world_reading WHERE chapter_id = ?", (chapter(conn, K1)["id"],)).fetchone()
    assert reading["dropped"] == 3  # Atlantis, das erfundene Ereignis, das Merkmal einer unbekannten Figur
    jonte = world_store.figure_world(conn, fid(conn, "Jonte"))
    assert [(f["attribute"], f["value"]) for f in jonte["facts"]] == [("Augenfarbe", "graue Augen"),
                                                                      ("Augenfarbe", "blau")]


def test_world_prompt_names_the_known_figures_of_the_chapter(conn):
    m = read(conn, model())
    world_prompts = [p for p in m.prompts if p.startswith("Bekannte Figuren")]
    assert len(world_prompts) == 3
    assert "Ilka Brenner (auch: Ilka)" in world_prompts[0] and "Jonte Matthiesen" in world_prompts[0]


def test_rereading_replaces_proposed_events_and_keeps_decided_ones(conn):
    read(conn, model())
    found = next(e for e in world_store.event_list(conn) if "Umschlag" in e["summary"])
    world_store.edit_event(conn, found["id"], summary="Ilka findet den Brief")  # bestätigt
    changed = (DATA / "beispielroman.txt").read_text(encoding="utf-8").replace("Mittags klopfte Jonte.",
                                                                               "Gegen Mittag klopfte Jonte.")
    import_text(conn, changed, file_name="neu.txt", file_sha256="2")
    assert world_store.is_stale(conn, chapter(conn, K2)["id"])
    read(conn, model(), titles={K2})
    k2 = [e for e in world_store.event_list(conn, start=2, until=2)]
    assert [e["summary"] for e in k2] == ["Ilka findet den Brief"]  # nicht doppelt, Änderung des Autors bleibt
    assert k2[0]["status"] == "confirmed"
    # das Merkmal „blau“ hatte nur den Beleg „Mittags klopfte Jonte.“; der steht so nicht mehr im Text
    values = [f["value"] for f in world_store.figure_world(conn, fid(conn, "Jonte"))["facts"]]
    assert values == ["graue Augen"]


def test_rejected_event_is_not_proposed_again(conn):
    read(conn, model(), titles={K3})
    flood = next(e for e in world_store.event_list(conn) if "Sturmflut" in e["summary"])
    world_store.set_status(conn, "event", flood["id"], "rejected")
    read(conn, model(), titles={K3})
    assert [e["summary"] for e in world_store.event_list(conn)] == ["Ilka liest den Brief ihres Onkels"]
    assert len(world_store.event_list(conn, status="rejected")) == 1


# --- Widersprüche -----------------------------------------------------------------------------

def test_compatible_values():
    assert world_store.compatible("grau", "graue Augen")
    assert world_store.compatible("braun", "Dunkelbraun")
    assert not world_store.compatible("grau", "blau")
    assert world_store.attribute_key("Augen") == world_store.attribute_key("Augenfarbe")


def test_fixed_attribute_with_different_values_is_a_contradiction(conn):
    read(conn, model())
    found = world_store.contradictions(conn)
    assert len(found) == 1  # das Alter darf sich ändern und warnt nicht
    c = found[0]
    assert c["figure_name"] == "Jonte Matthiesen" and c["attribute"] == "Augenfarbe"
    assert sorted(v["value"] for v in c["values"]) == ["blau", "graue Augen"]
    assert {v["evidence"][0]["chapter_ordinal"] for v in c["values"]} == {1, 2}
    assert store.overview(conn)["contradictions"] == 1


def test_choosing_the_correct_value_rejects_the_other(conn):
    read(conn, model())
    grey = next(v for v in world_store.contradictions(conn)[0]["values"] if v["value"] == "graue Augen")
    world_store.resolve_contradiction(conn, grey["fact_id"])
    assert world_store.contradictions(conn) == []
    statuses = {f["value"]: f["status"] for f in world_store.figure_world(conn, fid(conn, "Jonte"))["facts"]}
    assert statuses == {"graue Augen": "confirmed", "blau": "rejected"}


def test_no_contradiction_holds_until_the_values_change(conn):
    read(conn, model(), titles={K1, K2})
    world_store.accept_contradiction(conn, fid(conn, "Jonte"), "Augenfarbe")
    assert world_store.contradictions(conn) == []
    row = chapter(conn, K3)
    extra = WorldExtraction()
    parse_answer('{"orte": [], "ereignisse": [], "merkmale": [{"figur": "Jonte", "merkmal": "Augenfarbe", '
                 '"wert": "grün", "beleg": "Jonte flickte Netze und sah nicht auf."}]}', extra)
    world_store.apply_world(conn, row["id"], row["content_hash"], extra)
    assert len(world_store.contradictions(conn)) == 1  # ein neuer Wert: wieder prüfen
    with pytest.raises(world_store.NotFound):
        world_store.accept_contradiction(conn, fid(conn, "Jonte"), "Schuhgröße")


# --- Figuren zusammenführen und trennen -------------------------------------------------------

def test_merging_figures_moves_facts_and_events(conn):
    read(conn, model())
    ilka, jonte = fid(conn, "Ilka"), fid(conn, "Jonte")
    store.merge_figures(conn, jonte, ilka)
    data = world_store.figure_world(conn, ilka)
    assert {f["value"] for f in data["facts"]} == {"graue Augen", "blau", "zweiunddreißig", "vierzig"}
    assert len(data["events"]) == 3
    assert conn.execute("SELECT count(*) FROM fact WHERE figure_id = ?", (jonte,)).fetchone()[0] == 0


def test_splitting_by_chapter_moves_that_chapters_facts_and_events(conn):
    read(conn, model())
    ilka = fid(conn, "Ilka")
    k2 = chapter(conn, K2)["id"]
    other = store.split_figure(conn, ilka, chapter_ids=[k2], name="Ilkas Doppelgängerin")
    moved = world_store.figure_world(conn, other)
    assert [f["value"] for f in moved["facts"]] == ["vierzig"]
    assert [e["summary"] for e in moved["events"]] == ["Ilka findet einen Umschlag unter der Treppe"]
    stays = world_store.figure_world(conn, ilka)
    assert [f["value"] for f in stays["facts"]] == ["zweiunddreißig"]
    assert len(stays["events"]) == 2


# --- Orte und Ereignisse bearbeiten -----------------------------------------------------------

def test_merge_and_rename_places(conn):
    read(conn, model())
    harbours = [p["id"] for p in world_store.place_list(conn) if p["name"] == "der Hafen"]
    world_store.merge_places(conn, harbours[1], harbours[0])
    detail = world_store.place_detail(conn, harbours[0])
    assert [e["chapter_ordinal"] for e in detail["evidence"]] == [1, 3]
    world_store.rename_place(conn, harbours[0], "Hafen von Kranichsand")
    assert "Hafen von Kranichsand" in place_names(conn)
    island = next(p["id"] for p in world_store.place_list(conn) if p["name"] == "Kranichsand")
    with pytest.raises(store.NameTaken):
        world_store.rename_place(conn, island, "Leuchtturm")
    with pytest.raises(ValueError):
        world_store.merge_places(conn, island, island)


def test_merged_place_keeps_its_events(conn):
    read(conn, model())
    places = {p["name"]: p["id"] for p in world_store.place_list(conn)}
    world_store.merge_places(conn, places["Leuchtturm"], places["Kranichsand"])
    assert [e["summary"] for e in world_store.event_list(conn, place_id=places["Kranichsand"])] == [
        "Ilka kommt in Kranichsand an", "Ilka findet einen Umschlag unter der Treppe"]


def test_event_filters_and_edit(conn):
    read(conn, model())
    assert len(world_store.event_list(conn, start=2, until=3)) == 3
    assert len(world_store.event_list(conn, figure_id=fid(conn, "Ilka"))) == 3
    flood = next(e for e in world_store.event_list(conn) if "Sturmflut" in e["summary"])
    world_store.edit_event(conn, flood["id"], story_time="3. Oktober, nachts")
    edited = next(e for e in world_store.event_list(conn) if e["id"] == flood["id"])
    assert edited["story_time"] == "3. Oktober, nachts" and edited["status"] == "confirmed"
    with pytest.raises(ValueError):
        world_store.edit_event(conn, flood["id"], summary="  ")


# --- Antworten --------------------------------------------------------------------------------

def test_answers_get_confirmed_facts_up_to_the_chapter(conn):
    read(conn, model())
    jonte = fid(conn, "Jonte")
    store.set_status(conn, "figure", jonte, "confirmed")
    _, lines = bible_facts(conn, [jonte], None)
    assert not any("Augenfarbe" in line for line in lines)  # nur Bestätigtes
    facts = {f["value"]: f["id"] for f in world_store.figure_world(conn, jonte)["facts"]}
    world_store.set_status(conn, "fact", facts["blau"], "confirmed")
    assert "Jonte Matthiesen: Augenfarbe blau (ab Kapitel 2)." in bible_facts(conn, [jonte], None)[1]
    assert not any("blau" in line for line in bible_facts(conn, [jonte], 1)[1])


# --- Lauf und API -----------------------------------------------------------------------------

@pytest.fixture
def client(settings):
    m = model()
    app = main.create_app(settings, llm_factory=lambda: m)
    with TestClient(app) as c:
        c.model = m
        c.app_ = app
        assert c.post("/api/import?filename=b.txt", content=(DATA / "beispielroman.txt").read_bytes()).status_code == 200
        yield c


def run_and_wait(client, **params):
    r = client.post("/api/bible/run", params=params)
    assert r.status_code == 200, r.text
    client.app_.state.bible_job.wait(10)
    return client.get("/api/bible").json()


def test_run_reads_both_passes_and_only_what_is_stale(client, monkeypatch):
    overview = run_and_wait(client)
    assert client.model.calls == [K1, K2, K3] and client.model.world_calls == [K1, K2, K3]
    assert overview["chapters"]["current"] == 3 and overview["to_read"] == 0
    assert overview["places"]["proposed"] == 4 and overview["events"]["proposed"] == 4
    assert overview["contradictions"] == 1
    assert overview["job"]["places"] == 5 and overview["job"]["events"] == 4 and overview["job"]["facts"] == 4
    from app.bible import world
    monkeypatch.setattr(world, "PROMPT_VERSION", "welt-x")
    monkeypatch.setattr(world_store, "PROMPT_VERSION", "welt-x")
    monkeypatch.setattr(store, "WORLD_VERSION", "welt-x")
    assert client.get("/api/bible").json()["chapters"]["outdated"] == 3
    run_and_wait(client)
    assert client.model.calls == [K1, K2, K3]  # Figuren nicht noch einmal
    assert client.model.world_calls == [K1, K2, K3] * 2


def test_single_chapter_reads_both_passes_focus_only_figures(client):
    run_and_wait(client)
    chapter_id = client.get("/api/chapters").json()[2]["id"]
    run_and_wait(client, chapter_id=chapter_id)
    assert client.model.calls[-1] == K3 and client.model.world_calls[-1] == K3
    world_calls = len(client.model.world_calls)
    run_and_wait(client, name="Jonte")
    assert len(client.model.world_calls) == world_calls


def test_world_error_is_reported_and_read_again(client):
    original = client.model.chat

    def chat(system, user, **kw):
        if kw.get("schema_name") == "welt" and K2 in user:
            from app.llm.client import LLMError
            raise LLMError("Zeitüberschreitung")
        return original(system, user, **kw)

    client.model.chat = chat
    overview = run_and_wait(client)
    assert overview["chapters"]["errors"] == 1
    assert overview["chapter_errors"][0]["error"] == "Orte und Ereignisse: Zeitüberschreitung"
    assert any("Orte und Ereignisse" in e for e in overview["job"]["errors"])
    client.model.chat = original
    run_and_wait(client)
    assert client.model.world_calls[-1] == K2 and client.model.calls == [K1, K2, K3]


def test_api_places_events_facts_contradictions(client):
    run_and_wait(client)
    places = client.get("/api/places").json()
    tower = next(p for p in places if p["name"] == "Leuchtturm")
    detail = client.get(f"/api/places/{tower['id']}").json()
    assert len(detail["evidence"]) == 2 and len(detail["events"]) == 1
    assert client.patch(f"/api/places/{tower['id']}", json={"status": "confirmed"}).json()["status"] == "confirmed"
    island = next(p for p in places if p["name"] == "Kranichsand")
    r = client.patch(f"/api/places/{island['id']}", json={"name": "Leuchtturm"})
    assert r.status_code == 409 and "Leuchtturm" in r.json()["detail"]
    merged = client.post(f"/api/places/{island['id']}/merge", json={"into": tower["id"]}).json()
    assert len(merged["events"]) == 2
    assert client.get("/api/places/999").status_code == 404

    events = client.get("/api/events", params={"start": 3, "until": 3}).json()
    assert [e["chapter_ordinal"] for e in events] == [3, 3]
    r = client.patch(f"/api/events/{events[0]['id']}", json={"summary": "Die Flut kommt"})
    assert r.json()["summary"] == "Die Flut kommt" and r.json()["status"] == "confirmed"
    assert client.patch(f"/api/events/{events[1]['id']}", json={"status": "rejected"}).json()["status"] == "rejected"
    assert len(client.get("/api/events", params={"start": 3}).json()) == 1

    found = client.get("/api/contradictions").json()
    assert len(found) == 1
    figure = client.get(f"/api/figures/{found[0]['figure_id']}").json()
    assert len(figure["contradictions"]) == 1 and len(figure["facts"]) == 2
    blue = next(v for v in found[0]["values"] if v["value"] == "blau")
    assert client.post(f"/api/facts/{blue['fact_id']}/correct").status_code == 200
    assert client.get("/api/contradictions").json() == []
    assert client.patch(f"/api/facts/{blue['fact_id']}", json={"status": "proposed"}).status_code == 200
    r = client.post("/api/contradictions/ok", json={"figure_id": found[0]["figure_id"], "attribute": "Augenfarbe"})
    assert r.status_code == 200
    assert client.get("/api/contradictions").json() == []
    assert client.patch("/api/facts/999", json={"status": "confirmed"}).status_code == 404
