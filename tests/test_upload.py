import pytest
from fastapi.testclient import TestClient

from app import db, main
from app.importer.sync import NoChaptersError, format_summary, import_bytes, import_text
from conftest import DATA

K = "\n" * 6
BOOK = "A\n\nText A." + K + "B\n\nText B." + K + "C\n\nText C."


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    db.migrate(c)
    yield c
    c.close()


def titles(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT title FROM chapter ORDER BY ordinal")]


def count(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_dry_run_reports_plan_but_changes_nothing(conn):
    import_text(conn, BOOK, file_name="x.txt", file_sha256="1")
    chunks_before = count(conn, "chunk")
    s = import_text(conn, "A\n\nText A geändert." + K + "D\n\nNeu.", file_name="y.txt", file_sha256="2", dry_run=True)
    assert s.dry_run and s.changed == ["A"] and s.new == ["D"] and s.removed == ["B", "C"]
    assert titles(conn) == ["A", "B", "C"]
    assert count(conn, "chunk") == chunks_before
    assert count(conn, "import_run") == 1
    assert format_summary(s).startswith("Probelauf, nichts geändert")


def test_export_without_chapters_is_refused_and_keeps_everything(conn):
    import_text(conn, BOOK, file_name="x.txt", file_sha256="1")
    with pytest.raises(NoChaptersError):
        import_text(conn, "\n\n  \n", file_name="leer.txt", file_sha256="2")
    assert titles(conn) == ["A", "B", "C"]


def test_import_bytes_decodes_cp1252(conn):
    s = import_bytes(conn, "Titel\n\nGrüße aus Kranichsand.".encode("cp1252"), file_name="alt.txt")
    assert s.encoding == "cp1252" and s.new == ["Titel"]
    assert "Grüße" in conn.execute("SELECT text FROM chapter").fetchone()[0]


@pytest.fixture
def client(settings, monkeypatch):
    monkeypatch.setattr(main, "server_health", lambda url: None)
    with TestClient(main.create_app(settings)) as c:
        yield c


def upload(client, data: bytes, **params):
    return client.post("/api/import", params=params, content=data, headers={"Content-Type": "text/plain"})


def test_upload_preview_then_apply(client):
    raw = (DATA / "beispielroman.txt").read_bytes()
    preview = upload(client, raw, filename="beispielroman.txt", dry_run="true")
    assert preview.status_code == 200
    p = preview.json()
    assert p["dry_run"] is True and len(p["new"]) == 3 and p["titles"][2] == "Sturmflut"
    assert client.get("/api/chapters").json() == []

    applied = upload(client, raw, filename="beispielroman.txt").json()
    assert applied["dry_run"] is False and len(applied["new"]) == 3
    assert len(client.get("/api/chapters").json()) == 3
    assert client.get("/api/imports/latest").json()["file_name"] == "beispielroman.txt"
    assert client.get("/api/search", params={"q": "Leuchtturm"}).json()["total"] == 2

    again = upload(client, raw, filename="beispielroman.txt", dry_run="true").json()
    assert len(again["unchanged"]) == 3 and not (again["new"] or again["changed"] or again["removed"])


def test_upload_rejects_empty_file(client):
    r = upload(client, b"   \n\n ")
    assert r.status_code == 422 and "leer" in r.json()["detail"]


def test_upload_too_large(client, monkeypatch):
    monkeypatch.setattr(main, "MAX_UPLOAD_BYTES", 10)
    r = upload(client, b"Titel\n\nDieser Text ist zu lang.")
    assert r.status_code == 413


def test_upload_filename_is_reduced_to_base_name(client):
    r = upload(client, b"Titel\n\nText.", filename="../../etc/export.txt")
    assert r.status_code == 200 and r.json()["file_name"] == "export.txt"
