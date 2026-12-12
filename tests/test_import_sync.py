import sqlite3

import pytest

from app import db
from app.importer.sync import format_summary, import_file, import_text
from app.search.text import stem_text
from conftest import DATA

K = "\n" * 6


@pytest.fixture
def conn(tmp_path) -> sqlite3.Connection:
    c = db.connect(tmp_path / "t.sqlite")
    db.migrate(c)
    yield c
    c.close()


def run(conn, text: str):
    return import_text(conn, text, file_name="export.txt", file_sha256="x")


def ids(conn) -> dict[str, int]:
    return {r["title"]: r["id"] for r in conn.execute("SELECT id, title FROM chapter")}


def order(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT title FROM chapter ORDER BY ordinal")]


def count(conn, table: str, where: str = "1", args=()) -> int:
    return conn.execute(f"SELECT count(*) FROM {table} WHERE {where}", args).fetchone()[0]


BOOK = "A\n\nText A eins.\nText A zwei." + K + "B\n\nText B." + K + "C\n\nText C."


def test_sample_novel_import(conn):
    s = import_file(conn, DATA / "beispielroman.txt")
    assert len(s.new) == 3 and not (s.changed or s.unchanged or s.removed)
    assert count(conn, "scene") == 5
    assert count(conn, "chunk", "kind = 'story'") >= 5
    assert count(conn, "chunk", "kind = 'fact'") > count(conn, "chunk", "kind = 'story'")
    run_row = conn.execute("SELECT * FROM import_run").fetchone()
    assert run_row["chapters_new"] == 3 and run_row["parser_version"] == "2"
    assert "Erkannte Kapitel" in format_summary(s) and "  3  Sturmflut" in format_summary(s)


def test_second_import_changes_nothing(conn):
    run(conn, BOOK)
    before_ids = ids(conn)
    before_chunks = [r[0] for r in conn.execute("SELECT id FROM chunk ORDER BY id")]
    s = run(conn, BOOK)
    assert s.unchanged == ["A", "B", "C"] and not (s.new or s.changed or s.removed)
    assert ids(conn) == before_ids
    assert [r[0] for r in conn.execute("SELECT id FROM chunk ORDER BY id")] == before_chunks


def test_changed_chapter_keeps_id_and_gets_new_chunks(conn):
    run(conn, BOOK)
    before = ids(conn)
    old_b_chunks = {r[0] for r in conn.execute("SELECT id FROM chunk WHERE chapter_id = ?", (before["B"],))}
    s = run(conn, BOOK.replace("Text B.", "Text B, neu geschrieben.\n\n***\n\nZweite Szene."))
    assert s.changed == ["B"] and s.unchanged == ["A", "C"]
    assert ids(conn) == before
    new_b_chunks = {r[0] for r in conn.execute("SELECT id FROM chunk WHERE chapter_id = ?", (before["B"],))}
    assert new_b_chunks and not (new_b_chunks & old_b_chunks)
    assert count(conn, "scene", "chapter_id = ?", (before["B"],)) == 2


def test_removed_chapter_disappears_with_its_chunks(conn):
    run(conn, BOOK)
    c_id = ids(conn)["C"]
    s = run(conn, BOOK.split(K + "C")[0])
    assert s.removed == ["C"]
    assert "C" not in ids(conn)
    assert count(conn, "chunk", "chapter_id = ?", (c_id,)) == 0
    assert count(conn, "scene", "chapter_id = ?", (c_id,)) == 0


def test_inserted_chapter_shifts_order_without_rebuilding_others(conn):
    run(conn, BOOK)
    before = ids(conn)
    s = run(conn, "Neu\n\nGanz neuer Anfang." + K + BOOK)
    assert s.new == ["Neu"] and s.unchanged == ["A", "B", "C"]
    assert order(conn) == ["Neu", "A", "B", "C"]
    assert all(ids(conn)[t] == before[t] for t in "ABC")


def test_moved_chapter_is_unchanged(conn):
    run(conn, BOOK)
    parts = BOOK.split(K)
    s = run(conn, K.join([parts[1], parts[0], parts[2]]))
    assert sorted(s.unchanged) == ["A", "B", "C"]
    assert order(conn) == ["B", "A", "C"]


def test_failed_import_keeps_old_state(conn, monkeypatch):
    run(conn, BOOK)
    import app.importer.sync as sync

    def boom(*a, **kw):
        raise RuntimeError("Absturz mitten im Import")

    monkeypatch.setattr(sync, "_write_scenes_and_chunks", boom)
    with pytest.raises(RuntimeError):
        run(conn, BOOK.replace("Text B.", "Text B geändert."))
    assert conn.execute("SELECT text FROM chapter WHERE title = 'B'").fetchone()[0].endswith("Text B.")
    assert count(conn, "import_run") == 1


def test_fulltext_finds_inflected_forms(conn):
    import_file(conn, DATA / "beispielroman.txt")
    query = stem_text("Leuchttürme")
    hits = conn.execute(
        "SELECT c.title FROM chunk_fts JOIN chunk k ON k.id = chunk_fts.rowid JOIN chapter c ON c.id = k.chapter_id "
        "WHERE chunk_fts MATCH ?", (query,)).fetchall()
    assert hits and {h[0] for h in hits} == {"Der Leuchtturm von Kranichsand"}
