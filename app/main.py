"""FastAPI-Anwendung: API unter /api, Oberfläche aus web/ unter /.

Start (Entwicklung): uv run uvicorn app.main:app --reload
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles

from app import db
from app.config import REPO_ROOT, Settings, get_settings
from app.llm.client import server_health
from app.search.passages import MAX_LIMIT, QueryError, search_passages

WEB_DIR = REPO_ROOT / "web"

router = APIRouter(prefix="/api")


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    conn = db.connect(request.app.state.settings.db_path)
    try:
        yield conn
    finally:
        conn.close()


Conn = Annotated[sqlite3.Connection, Depends(get_conn)]


@router.get("/health")
def health(request: Request, conn: Conn) -> dict[str, Any]:
    """Zustand von Datenbank und Sprachmodell. Fragt strata nur nach /health, ruft das Modell nicht auf."""
    settings: Settings = request.app.state.settings
    chapters = conn.execute("SELECT count(*) FROM chapter").fetchone()[0]
    llm = server_health(settings.llm_base_url)
    return {
        "status": "ok",
        "db": {"schema_version": db.schema_version(conn), "chapters": chapters},
        "llm": {
            "reachable": llm is not None,
            "configured_model": settings.llm_model or None,
            "loaded_model": (llm or {}).get("model"),
            "max_context": (llm or {}).get("max_context"),
        },
    }


@router.get("/chapters")
def chapters(conn: Conn) -> list[dict[str, Any]]:
    """Kapitel in Reihenfolge, mit Zahl der Szenen und Absätze (zum Abgleich mit Papyrus)."""
    rows = conn.execute(
        "SELECT c.id, c.ordinal, c.title, c.word_count, c.updated_at, "
        "count(s.id) AS scenes, coalesce(max(s.par_end), 0) AS paragraphs "
        "FROM chapter c LEFT JOIN scene s ON s.chapter_id = c.id GROUP BY c.id ORDER BY c.ordinal")
    return [dict(r) for r in rows]


@router.get("/search")
def search(
    conn: Conn, q: str, mode: str = "words", sort: str = "relevance",
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100,
) -> dict[str, Any]:
    """Passagensuche ohne Sprachmodell (app/search/passages.py)."""
    try:
        return search_passages(conn, q, mode=mode, sort=sort, limit=limit)
    except QueryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.get("/imports/latest")
def latest_import(conn: Conn) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM import_run ORDER BY id DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        s: Settings = app.state.settings
        s.data_dir.mkdir(parents=True, exist_ok=True)
        conn = db.connect(s.db_path)
        try:
            db.migrate(conn)
        finally:
            conn.close()
        yield

    app = FastAPI(title="knowha-fusion", lifespan=lifespan)
    app.state.settings = settings or get_settings()
    app.include_router(router)
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app


app = create_app()
