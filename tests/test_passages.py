import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import db, main
from app.importer import chunking
from app.importer.sync import import_file, import_text
from app.search.passages import QueryError, search_passages
from conftest import DATA


@pytest.fixture
def conn(tmp_path) -> sqlite3.Connection:
    c = db.connect(tmp_path / "t.sqlite")
    db.migrate(c)
    import_file(c, DATA / "beispielroman.txt")
    yield c
    c.close()


def places(result) -> list[tuple[int, int | None, int]]:
    return [(h["chapter_ordinal"], h["scene"], h["paragraph"]) for h in result["hits"]]


def marked(hit) -> list[str]:
    return [hit["text"][s:e] for s, e in hit["marks"]]


def test_inflected_form_finds_paragraphs_but_not_title(conn):
    r = search_passages(conn, "Leuchttürme", sort="book")
    assert places(r) == [(1, 1, 2), (1, 1, 4)]  # der Titel von Kapitel 1 ist kein Absatz
    assert r["total"] == 2
    assert all(marked(h) == ["Leuchtturm"] for h in r["hits"])


def test_all_words_must_be_in_the_same_paragraph(conn):
    r = search_passages(conn, "Jonte Brief")
    assert places(r) == [(3, 1, 2)]
    assert sorted(marked(r["hits"][0])) == ["Brief", "Jonte", "Jonte"]


def test_scene_number_is_reported(conn):
    r = search_passages(conn, "Netze")
    assert places(r) == [(3, 2, 3)]
    assert r["hits"][0]["chapter_title"] == "Sturmflut"


def test_prefix_search(conn):
    r = search_passages(conn, "Siegel*")
    assert places(r) == [(2, 1, 2)]
    assert marked(r["hits"][0]) == ["Siegellack"]


def test_exact_wording_ignores_quote_typography_and_case(conn):
    r = search_passages(conn, '"ich weiß es jetzt"', mode="exact")
    assert places(r) == [(3, 2, 4)]
    assert marked(r["hits"][0]) == ["„Ich weiß es jetzt“"]


def test_exact_wording_needs_the_words_in_order(conn):
    assert search_passages(conn, "Brief Jonte", mode="exact")["total"] == 0
    assert search_passages(conn, "den Brief", mode="exact")["total"] == 1


def test_sort_by_book_and_limit(conn):
    r = search_passages(conn, "Ilka", sort="book", limit=2)
    assert r["total"] > 2 and len(r["hits"]) == 2
    full = search_passages(conn, "Ilka", sort="book")
    assert places(full) == sorted(places(full), key=lambda p: (p[0], p[2]))


def test_no_hits(conn):
    assert search_passages(conn, "Raumschiff") == {
        "query": "Raumschiff", "mode": "words", "sort": "relevance", "total": 0, "hits": []}


@pytest.mark.parametrize("query", ["", "   ", "!!", "*"])
def test_query_without_words_is_refused(conn, query):
    with pytest.raises(QueryError):
        search_passages(conn, query)
    with pytest.raises(QueryError):
        search_passages(conn, query, mode="exact")


def test_fts_syntax_in_query_is_harmless(conn):
    # FTS-Operatoren gelten als gewöhnliche Wörter: kein Syntaxfehler, und „OR“ ist kein Oder
    assert search_passages(conn, 'Jonte OR NOT "Brief" (NEAR)')["total"] == 0
    assert search_passages(conn, "Jonte OR Raumschiff")["total"] == 0
    assert search_passages(conn, '"Jonte" Brief')["total"] == 1


def test_paragraph_in_overlap_of_two_pieces_appears_once(tmp_path, monkeypatch):
    monkeypatch.setattr(chunking, "STORY_MAX_CHARS", 60)
    c = db.connect(tmp_path / "o.sqlite")
    db.migrate(c)
    import_text(c, "Titel\n\nErster Absatz ohne das Wort.\nHier steht Möwe kurz.\nDritter Absatz, auch lang genug.",
                file_name="x.txt", file_sha256="x")
    pieces = c.execute("SELECT par_start, par_end FROM chunk WHERE kind = 'story' ORDER BY ordinal").fetchall()
    assert [tuple(p) for p in pieces] == [(1, 2), (2, 3)]  # Absatz 2 liegt in beiden Stücken
    r = search_passages(c, "Möwe")
    assert places(r) == [(1, 1, 2)]
    c.close()


def test_api_search_and_errors(settings, monkeypatch):
    monkeypatch.setattr(main, "server_health", lambda url: None)
    with TestClient(main.create_app(settings)) as client:
        conn = db.connect(settings.db_path)
        import_file(conn, DATA / "beispielroman.txt")
        conn.close()
        r = client.get("/api/search", params={"q": "Leuchtturm", "sort": "book"})
        assert r.status_code == 200 and r.json()["total"] == 2
        assert client.get("/api/search", params={"q": "!!"}).status_code == 422
        assert client.get("/api/search", params={"q": "x", "mode": "kaputt"}).status_code == 422
        assert client.get("/api/search", params={"q": "x", "limit": 0}).status_code == 422
