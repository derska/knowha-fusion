import sqlite3
from pathlib import Path

import pytest

from app import db


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    c = db.connect(tmp_path / "t.sqlite")
    db.migrate(c)
    yield c
    c.close()


def _chapter(conn: sqlite3.Connection, title: str = "Kapitel") -> int:
    cur = conn.execute(
        "INSERT INTO chapter (ordinal, title, content_hash, text, word_count) VALUES (1, ?, 'h', 'Text', 1)", (title,))
    return cur.lastrowid


def _chunk(conn: sqlite3.Connection, chapter_id: int, stemmed: str) -> int:
    cur = conn.execute(
        "INSERT INTO chunk (chapter_id, kind, ordinal, text, text_stemmed, par_start, par_end) "
        "VALUES (?, 'story', 1, ?, ?, 1, 1)", (chapter_id, stemmed, stemmed))
    return cur.lastrowid


def _fts(conn: sqlite3.Connection, query: str) -> list[int]:
    return [r[0] for r in conn.execute("SELECT rowid FROM chunk_fts WHERE chunk_fts MATCH ?", (query,))]


def test_migrate_sets_version_to_number_of_migrations(conn):
    assert db.schema_version(conn) == len(db.migrations())


def test_migrate_twice_changes_nothing(conn):
    before = db.schema_version(conn)
    assert db.migrate(conn) == before


def test_fts_follows_insert_update_delete(conn):
    cid = _chapter(conn)
    chunk_id = _chunk(conn, cid, "leuchtturm am hafen")
    assert _fts(conn, "leuchtturm") == [chunk_id]

    conn.execute("UPDATE chunk SET text_stemmed = 'brief unter der trepp' WHERE id = ?", (chunk_id,))
    assert _fts(conn, "leuchtturm") == []
    assert _fts(conn, "brief") == [chunk_id]

    conn.execute("DELETE FROM chunk WHERE id = ?", (chunk_id,))
    assert _fts(conn, "brief") == []


def test_deleting_chapter_removes_its_chunks_and_index_entries(conn):
    cid = _chapter(conn)
    _chunk(conn, cid, "sturmflut im oktober")
    conn.execute("DELETE FROM chapter WHERE id = ?", (cid,))
    assert conn.execute("SELECT count(*) FROM chunk").fetchone()[0] == 0
    assert _fts(conn, "sturmflut") == []


def test_failed_migration_keeps_old_state(tmp_path):
    migrations = tmp_path / "m"
    migrations.mkdir()
    (migrations / "0001_ok.sql").write_text("CREATE TABLE a (x INTEGER);", encoding="utf-8")
    (migrations / "0002_kaputt.sql").write_text("CREATE TABLE b (x INTEGER); KEIN SQL;", encoding="utf-8")
    c = db.connect(tmp_path / "t.sqlite")
    with pytest.raises(sqlite3.Error):
        db.migrate(c, migrations)
    assert db.schema_version(c) == 1
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "a" in tables and "b" not in tables


def test_gap_in_migration_numbers_is_refused(tmp_path):
    (tmp_path / "0001_a.sql").write_text("", encoding="utf-8")
    (tmp_path / "0003_c.sql").write_text("", encoding="utf-8")
    with pytest.raises(RuntimeError):
        db.migrations(tmp_path)
