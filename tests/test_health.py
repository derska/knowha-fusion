from fastapi.testclient import TestClient

from app import main


def test_health_creates_database_and_reports_unreachable_llm(settings, monkeypatch):
    monkeypatch.setattr(main, "server_health", lambda url: None)
    with TestClient(main.create_app(settings)) as client:
        h = client.get("/api/health").json()
    assert settings.db_path.exists()
    assert h["status"] == "ok"
    assert h["db"]["chapters"] == 0 and h["db"]["schema_version"] >= 1
    assert h["llm"] == {"reachable": False, "configured_model": "testmodell", "loaded_model": None,
                        "max_context": None}


def test_health_reports_loaded_model(settings, monkeypatch):
    monkeypatch.setattr(main, "server_health", lambda url: {"model": "qwen-test", "max_context": 131072})
    with TestClient(main.create_app(settings)) as client:
        h = client.get("/api/health").json()
    assert h["llm"]["reachable"] is True
    assert h["llm"]["loaded_model"] == "qwen-test" and h["llm"]["max_context"] == 131072


def test_start_page_is_served(settings, monkeypatch):
    monkeypatch.setattr(main, "server_health", lambda url: None)
    with TestClient(main.create_app(settings)) as client:
        r = client.get("/")
    assert r.status_code == 200 and "knowha-fusion" in r.text


def test_chapter_list_and_latest_import(settings, monkeypatch):
    from app import db
    from app.importer.sync import import_file
    from conftest import DATA

    monkeypatch.setattr(main, "server_health", lambda url: None)
    with TestClient(main.create_app(settings)) as client:
        assert client.get("/api/chapters").json() == []
        assert client.get("/api/imports/latest").json() is None
        conn = db.connect(settings.db_path)
        import_file(conn, DATA / "beispielroman.txt")
        conn.close()
        chapters = client.get("/api/chapters").json()
        latest = client.get("/api/imports/latest").json()
    assert [(c["ordinal"], c["title"], c["scenes"], c["paragraphs"]) for c in chapters] == [
        (1, "Der Leuchtturm von Kranichsand", 1, 4), (2, "Der Brief unter der Treppe", 2, 5), (3, "Sturmflut", 2, 5)]
    assert latest["file_name"] == "beispielroman.txt" and latest["chapters_new"] == 3
