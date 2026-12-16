"""FastAPI-Anwendung: API unter /api, Oberfläche aus web/ unter /.

Start (Entwicklung): uv run uvicorn app.main:app --reload
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import db
from app.answer.ask import AnswerError, answer_question
from app.bible import store as bible
from app.bible import world_store as world
from app.bible.extract import ChatClient
from app.bible.graph import graph_data
from app.bible.job import BibleJob
from app.config import REPO_ROOT, Settings, get_settings
from app.importer.sync import NoChaptersError, import_bytes
from app.llm.client import LLMClient, LLMError, server_health
from app.search.embed import MODEL_NAME, BgeM3, Embedder, download_model, model_present
from app.search.embed_job import EmbedJob
from app.search.passages import MAX_LIMIT, QueryError, search_passages
from app.search.vectors import Semantic, VectorIndex, counts as embedding_counts
from app.summary import store as summaries
from app.summary.job import SummaryJob
from app.write import store as drafts
from app.write import styles
from app.write.draft import LENGTHS, Brief, build_context, build_prompt
from app.write.job import DraftJob

# Obergrenze für hochgeladene Exporte. Das Manuskript hat rund 0,8 MB; das Vielfache lässt Raum zum Wachsen.
MAX_UPLOAD_BYTES = 20 * 2**20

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


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    until: int | None = Field(default=None, ge=1)
    passages_only: bool = False  # nur die gefundenen Stellen, ohne Modell


@router.post("/ask")
def ask(request: Request, conn: Conn, q: Question) -> dict[str, Any]:
    """Antwort mit Fundstelle (app/answer/). Dauert mit Modell meist einige zehn Sekunden; jeder Aufruf steht in
    llm_call. Ohne gefundene Stelle wird das Modell nicht gefragt."""
    settings: Settings = request.app.state.settings
    try:
        client = None if q.passages_only else request.app.state.llm_factory()
    except LLMError as exc:
        raise HTTPException(status_code=503, detail=f"Sprachmodell: {exc}") from None
    try:
        return answer_question(conn, client, model=settings.llm_model, question=q.question, until=q.until,
                               semantic=_semantic(request))
    except QueryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except AnswerError as exc:
        raise HTTPException(status_code=502, detail=f"Sprachmodell: {exc}") from None


def _semantic(request: Request) -> Semantic | None:
    """Bedeutungssuche, sobald das Modell da ist; sonst nur die Wortsuche."""
    holder: SharedEmbedder = request.app.state.embedder
    return Semantic(holder, request.app.state.vector_index) if holder.ready() else None


@router.get("/embeddings")
def embeddings(request: Request, conn: Conn) -> dict[str, Any]:
    """Stand der Bedeutungssuche: wie viele Stücke eingebettet sind, ob das Modell da ist, laufender Lauf."""
    return {"model": MODEL_NAME, "model_present": request.app.state.embedder.ready(),
            "chunks": embedding_counts(conn, MODEL_NAME), "job": request.app.state.embed_job.snapshot()}


@router.post("/embeddings/run")
def embeddings_run(request: Request) -> dict[str, Any]:
    if not request.app.state.embed_job.start():
        raise HTTPException(status_code=409, detail="Es läuft schon ein Einbettungslauf")
    return request.app.state.embed_job.snapshot()


@router.post("/embeddings/stop")
def embeddings_stop(request: Request) -> dict[str, Any]:
    request.app.state.embed_job.stop()
    return request.app.state.embed_job.snapshot()


class SummaryText(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)


@router.get("/summaries")
def summary_list(request: Request, conn: Conn) -> dict[str, Any]:
    """Zusammenfassungen aller Kapitel mit Zustand, Überblick und laufendem Lauf."""
    return {"overview": summaries.overview(conn), "chapters": summaries.listing(conn),
            "job": request.app.state.summary_job.snapshot()}


@router.post("/summaries/run")
def summary_run(request: Request, conn: Conn, chapter_id: int | None = None, everything: bool = False,
                force: bool = False) -> dict[str, Any]:
    """Ohne Angabe: fehlende, veraltete und gescheiterte. chapter_id: genau dieses Kapitel; eine vom Autor
    bearbeitete Fassung wird nur mit force=true ersetzt. everything=true: alle, außer vom Autor bearbeiteten."""
    if not request.app.state.settings.llm_model:
        raise HTTPException(status_code=409, detail="Kein Sprachmodell eingestellt (LLM_MODEL fehlt)")
    if chapter_id is not None:
        if not conn.execute("SELECT 1 FROM chapter WHERE id = ?", (chapter_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Kapitel nicht gefunden")
        if summaries.is_edited(conn, chapter_id) and not force:
            raise HTTPException(status_code=409, detail="Die Zusammenfassung ist von dir bearbeitet; "
                                                        "neu schreiben lassen ersetzt sie")
        ids = [chapter_id]
    elif everything:
        ids = [i["chapter_id"] for i in summaries.listing(conn) if not i["edited"]]
    else:
        ids = summaries.chapters_to_write(conn)
    if not ids:
        raise HTTPException(status_code=409, detail="Alle Zusammenfassungen sind aktuell, nichts zu tun")
    if request.app.state.draft_job.running():
        raise HTTPException(status_code=409, detail="Gerade entsteht ein Kapitelentwurf; danach erneut starten")
    if request.app.state.bible_job.snapshot()["running"]:
        raise HTTPException(status_code=409, detail="Die Story-Bibel liest gerade; danach erneut starten")
    if not request.app.state.summary_job.start(ids):
        raise HTTPException(status_code=409, detail="Es läuft schon ein Lauf zum Zusammenfassen")
    return request.app.state.summary_job.snapshot()


@router.post("/summaries/stop")
def summary_stop(request: Request) -> dict[str, Any]:
    request.app.state.summary_job.stop()
    return request.app.state.summary_job.snapshot()


@router.put("/summaries/{chapter_id}")
def summary_edit(conn: Conn, chapter_id: int, body: SummaryText) -> dict[str, Any]:
    """Vom Autor geschrieben oder geändert; wird danach nie still ersetzt."""
    if not body.text.strip():
        raise HTTPException(status_code=422, detail="Die Zusammenfassung ist leer")
    try:
        summaries.edit(conn, chapter_id, body.text)
    except summaries.NotFound:
        raise HTTPException(status_code=404, detail="Kapitel nicht gefunden") from None
    return next(i for i in summaries.listing(conn) if i["chapter_id"] == chapter_id)


@router.post("/summaries/{chapter_id}/checked")
def summary_checked(conn: Conn, chapter_id: int) -> dict[str, Any]:
    """Nach einer Kapiteländerung: Die bearbeitete Fassung passt weiter."""
    try:
        summaries.mark_checked(conn, chapter_id)
    except summaries.NotFound:
        raise HTTPException(status_code=404, detail="Keine Zusammenfassung zu diesem Kapitel") from None
    return next(i for i in summaries.listing(conn) if i["chapter_id"] == chapter_id)


@router.post("/import")
async def upload_import(
    request: Request, conn: Conn, filename: Annotated[str, Query(max_length=255)] = "export.txt",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Textexport hochladen und importieren. Die Datei kommt roh als Request-Body (keine Formularkodierung, daher
    kein zusätzliches Paket). Mit dry_run=true nur zeigen, was sich ändern würde. Die Datei selbst wird nicht
    gespeichert, nur ihr Inhalt landet wie beim Import per Kommandozeile in der Datenbank."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"Datei größer als {MAX_UPLOAD_BYTES // 2**20} MB")
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail=f"Datei größer als {MAX_UPLOAD_BYTES // 2**20} MB")
    if not raw.strip():
        raise HTTPException(status_code=422, detail="Die Datei ist leer")
    name = Path(filename).name or "export.txt"
    try:
        summary = await run_in_threadpool(import_bytes, conn, bytes(raw), file_name=name, dry_run=dry_run)
    except NoChaptersError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return asdict(summary)


@router.get("/imports/latest")
def latest_import(conn: Conn) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM import_run ORDER BY id DESC LIMIT 1").fetchone()
    return dict(row) if row else None


# --- Story-Bibel: Figuren und Beziehungen (app/bible/) ----------------------------------------

Status = Literal["proposed", "confirmed", "rejected"]


class FigureChange(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    status: Status | None = None
    role: Literal["haupt", "neben", "sonstige", "keine"] | None = None  # „keine“ hebt die Einordnung auf


class RelationChange(BaseModel):
    status: Status | None = None
    from_id: int | None = None
    to_id: int | None = None
    kind: str | None = Field(default=None, max_length=100)


class Merge(BaseModel):
    into: int


def _job(request: Request) -> BibleJob:
    return request.app.state.bible_job


@router.get("/bible")
def bible_overview(request: Request, conn: Conn) -> dict[str, Any]:
    """Lesestand der Kapitel, Zahl der Figuren und Beziehungen je Status, laufender Lauf."""
    return {**bible.overview(conn), "to_read": len(bible.chapters_to_read(conn)), "job": _job(request).snapshot()}


@router.post("/bible/run")
def bible_run(
    request: Request, conn: Conn, chapter_id: int | None = None, everything: bool = False,
    figure_id: int | None = None, name: Annotated[str | None, Query(max_length=100)] = None,
) -> dict[str, Any]:
    """Lauf starten: ohne Angabe die Kapitel, die neu oder geändert sind (oder mit Fehler endeten);
    chapter_id liest genau dieses Kapitel neu, everything=true alle.
    figure_id oder name: gezielter Durchgang für diese Figur in den Kapiteln, in denen sie vorkommt (mit chapter_id
    nur in diesem Kapitel). Er ergänzt nur und ändert den Lesestand nicht."""
    if not request.app.state.settings.llm_model:
        raise HTTPException(status_code=409, detail="Kein Sprachmodell eingestellt (LLM_MODEL fehlt)")
    if chapter_id is not None and not conn.execute("SELECT 1 FROM chapter WHERE id = ?", (chapter_id,)).fetchone():
        raise HTTPException(status_code=404, detail="Kapitel nicht gefunden")
    focus = None
    if figure_id is not None or (name and name.strip()):
        try:
            focus, ids = bible.focus_for(conn, figure_id=figure_id, name=name)
        except bible.NotFound:
            raise HTTPException(status_code=404, detail="Figur nicht gefunden") from None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if chapter_id is not None:
            ids = [chapter_id]
        elif not ids:
            raise HTTPException(status_code=409, detail=f"„{focus.name}“ kommt in keinem Kapitel vor")
    elif chapter_id is not None:
        ids = [chapter_id]
    elif everything:
        ids = [r[0] for r in conn.execute("SELECT id FROM chapter ORDER BY ordinal")]
    else:
        ids = [r["id"] for r in bible.chapters_to_read(conn)]
    if not ids:
        raise HTTPException(status_code=409, detail="Alle Kapitel sind gelesen, nichts zu tun")
    if request.app.state.summary_job.running():
        raise HTTPException(status_code=409, detail="Gerade werden Kapitel zusammengefasst; danach erneut starten")
    if request.app.state.draft_job.running():
        raise HTTPException(status_code=409, detail="Gerade entsteht ein Kapitelentwurf; danach erneut starten")
    force = focus is None and (chapter_id is not None or everything)
    if not _job(request).start(ids, focus, force):
        raise HTTPException(status_code=409, detail="Es läuft schon ein Lesedurchgang")
    return _job(request).snapshot()


@router.post("/bible/stop")
def bible_stop(request: Request) -> dict[str, Any]:
    """Nach dem Kapitel anhalten, das gerade gelesen wird."""
    _job(request).stop()
    return _job(request).snapshot()


@router.get("/figures")
def figures(conn: Conn, status: Literal["open", "all", "proposed", "confirmed", "rejected"] = "open",
            chapter_id: int | None = None, role: Literal["haupt", "neben", "sonstige", "keine"] | None = None,
            sort: Literal["frequency", "role", "name"] = "frequency") -> list[dict]:
    """Figuren, wahlweise nur eines Kapitels oder einer Rolle; sortiert nach Häufigkeit, Rolle oder Name."""
    return bible.figure_list(conn, status, chapter_id, role, sort)


@router.get("/graph")
def graph(conn: Conn, start: int | None = None, until: int | None = None, proposed: bool = False,
          isolated: bool = False) -> dict[str, Any]:
    """Figuren und Beziehungen in den Kapiteln start bis until (Kapitelnummern; ohne Angabe: ganzes Buch), im Stand
    bei Kapitel until."""
    return graph_data(conn, start=start, until=until, include_proposed=proposed, include_isolated=isolated)


@router.get("/figures/{figure_id}")
def figure(conn: Conn, figure_id: int) -> dict[str, Any]:
    try:
        return bible.figure_detail(conn, figure_id)
    except bible.NotFound:
        raise HTTPException(status_code=404, detail="Figur nicht gefunden") from None


@router.patch("/figures/{figure_id}")
def change_figure(conn: Conn, figure_id: int, change: FigureChange) -> dict[str, Any]:
    try:
        if change.name is not None:
            bible.rename_figure(conn, figure_id, change.name)
        if change.status is not None:
            bible.set_status(conn, "figure", figure_id, change.status)
        if change.role is not None:
            bible.set_role(conn, figure_id, None if change.role == "keine" else change.role)
        return bible.figure_detail(conn, figure_id)
    except bible.NotFound:
        raise HTTPException(status_code=404, detail="Figur nicht gefunden") from None
    except bible.NameTaken as exc:
        raise HTTPException(status_code=409, detail=f"Der Name gehört schon zur Figur „{exc.figure_name}“. "
                                                    "Sollen beide zusammengeführt werden?") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.patch("/relations/{relation_id}")
def change_relation(conn: Conn, relation_id: int, change: RelationChange) -> dict[str, Any]:
    """Status setzen oder die Beziehung korrigieren (Figur auf einer Seite, Art). Antwort: die Beziehung, die danach
    gilt; sie kann eine andere Nummer haben, wenn es die korrigierte Beziehung schon gab."""
    try:
        new_id = bible.update_relation(conn, relation_id, from_id=change.from_id, to_id=change.to_id,
                                       kind=change.kind, status=change.status)
    except bible.NotFound as exc:
        raise HTTPException(status_code=404, detail=f"Nicht gefunden ({exc})") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    row = conn.execute("SELECT id, from_id, to_id, kind, status FROM relation WHERE id = ?", (new_id,)).fetchone()
    return dict(row)


class NewRelation(BaseModel):
    from_id: int
    to_id: int
    kind: str = Field(max_length=100)
    chapter_id: int | None = None
    time: Literal["besteht", "frueher", "beginnt", "endet"] | None = None


@router.post("/relations")
def create_relation(conn: Conn, new: NewRelation) -> dict[str, Any]:
    """Beziehung von Hand eintragen (gilt als bestätigt, braucht keinen Beleg)."""
    try:
        relation_id = bible.create_relation(conn, new.from_id, new.to_id, new.kind, chapter_id=new.chapter_id,
                                            time=new.time)
    except bible.NotFound as exc:
        raise HTTPException(status_code=404, detail=f"Nicht gefunden ({exc})") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    row = conn.execute("SELECT id, from_id, to_id, kind, status, origin FROM relation WHERE id = ?",
                       (relation_id,)).fetchone()
    return dict(row)


class TimeChange(BaseModel):
    time: Literal["besteht", "frueher", "beginnt", "endet"] | None


@router.put("/relations/{relation_id}/times/{chapter_id}")
def set_relation_time(conn: Conn, relation_id: int, chapter_id: int, change: TimeChange) -> dict[str, Any]:
    """Zeit der Beziehung in einem Kapitel festlegen; time null hebt die Festlegung auf (dann gilt das Modell)."""
    try:
        bible.set_relation_time(conn, relation_id, chapter_id, change.time)
    except bible.NotFound as exc:
        raise HTTPException(status_code=404, detail=f"Nicht gefunden ({exc})") from None
    return {"relation_id": relation_id, "chapter_id": chapter_id, "time": change.time}


class Split(BaseModel):
    alias_ids: list[int] = []
    chapter_ids: list[int] = []
    relation_ids: list[int] = []
    name: str | None = Field(default=None, max_length=200)
    into: int | None = None


@router.post("/figures/{figure_id}/split")
def split_figure(conn: Conn, figure_id: int, split: Split) -> dict[str, Any]:
    """Falsch Zusammengeführtes lösen: Gewähltes wandert in eine neue (name) oder bestehende Figur (into).
    Antwort: die Zielfigur."""
    try:
        target = bible.split_figure(conn, figure_id, alias_ids=split.alias_ids, chapter_ids=split.chapter_ids,
                                    relation_ids=split.relation_ids, name=split.name, into=split.into)
        return bible.figure_detail(conn, target)
    except bible.NotFound:
        raise HTTPException(status_code=404, detail="Figur nicht gefunden") from None
    except bible.NameTaken as exc:
        raise HTTPException(status_code=409, detail=f"Der Name gehört schon zur Figur „{exc.figure_name}“. "
                                                    "Name mit abtrennen oder einen anderen wählen.") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.post("/figures/{figure_id}/merge")
def merge_figure(conn: Conn, figure_id: int, merge: Merge) -> dict[str, Any]:
    """figure_id geht in merge.into auf; Antwort ist die zusammengeführte Figur."""
    try:
        bible.merge_figures(conn, figure_id, merge.into)
        return bible.figure_detail(conn, merge.into)
    except bible.NotFound:
        raise HTTPException(status_code=404, detail="Figur nicht gefunden") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


# --- Story-Bibel: Orte, Ereignisse, Merkmale, Widersprüche (app/bible/world_store.py) ------------

class PlaceChange(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    status: Status | None = None


class EventChange(BaseModel):
    status: Status | None = None
    summary: str | None = Field(default=None, max_length=1000)
    story_time: str | None = Field(default=None, max_length=200)


class FactChange(BaseModel):
    status: Status


class ContradictionOk(BaseModel):
    figure_id: int
    attribute: str = Field(max_length=100)


StatusFilter = Literal["open", "all", "proposed", "confirmed", "rejected"]


@router.get("/places")
def places(conn: Conn, status: StatusFilter = "open") -> list[dict]:
    return world.place_list(conn, status)


@router.get("/places/{place_id}")
def place(conn: Conn, place_id: int) -> dict[str, Any]:
    try:
        return world.place_detail(conn, place_id)
    except world.NotFound:
        raise HTTPException(status_code=404, detail="Ort nicht gefunden") from None


@router.patch("/places/{place_id}")
def change_place(conn: Conn, place_id: int, change: PlaceChange) -> dict[str, Any]:
    try:
        if change.name is not None:
            world.rename_place(conn, place_id, change.name)
        if change.status is not None:
            world.set_status(conn, "place", place_id, change.status)
        return world.place_detail(conn, place_id)
    except world.NotFound:
        raise HTTPException(status_code=404, detail="Ort nicht gefunden") from None
    except world.NameTaken as exc:
        raise HTTPException(status_code=409, detail=f"Der Name gehört schon zum Ort „{exc.figure_name}“. "
                                                    "Sollen beide zusammengeführt werden?") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.post("/places/{place_id}/merge")
def merge_place(conn: Conn, place_id: int, merge: Merge) -> dict[str, Any]:
    """place_id geht in merge.into auf; Antwort ist der zusammengeführte Ort."""
    try:
        world.merge_places(conn, place_id, merge.into)
        return world.place_detail(conn, merge.into)
    except world.NotFound:
        raise HTTPException(status_code=404, detail="Ort nicht gefunden") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.get("/events")
def events(conn: Conn, start: int | None = None, until: int | None = None, figure_id: int | None = None,
           place_id: int | None = None, status: StatusFilter = "open") -> list[dict]:
    """Ereignisse in Buchreihenfolge; start/until sind Kapitelnummern."""
    return world.event_list(conn, start=start, until=until, figure_id=figure_id, place_id=place_id, status=status)


@router.patch("/events/{event_id}")
def change_event(conn: Conn, event_id: int, change: EventChange) -> dict[str, Any]:
    """Status setzen oder Text und Zeitangabe ändern (eine Änderung bestätigt das Ereignis)."""
    try:
        if change.summary is not None or change.story_time is not None:
            world.edit_event(conn, event_id, summary=change.summary, story_time=change.story_time)
        if change.status is not None:
            world.set_status(conn, "event", event_id, change.status)
    except world.NotFound:
        raise HTTPException(status_code=404, detail="Ereignis nicht gefunden") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return next(e for e in world.event_list(conn, status="all") if e["id"] == event_id)


@router.patch("/facts/{fact_id}")
def change_fact(conn: Conn, fact_id: int, change: FactChange) -> dict[str, Any]:
    try:
        world.set_status(conn, "fact", fact_id, change.status)
    except world.NotFound:
        raise HTTPException(status_code=404, detail="Merkmal nicht gefunden") from None
    return {"id": fact_id, "status": change.status}


@router.get("/contradictions")
def contradictions(conn: Conn) -> list[dict]:
    """Feste Merkmale einer Figur mit Werten, die nicht zueinander passen."""
    return world.contradictions(conn)


@router.post("/facts/{fact_id}/correct")
def fact_correct(conn: Conn, fact_id: int) -> dict[str, Any]:
    """„Dieser Wert stimmt“: bestätigen und die unverträglichen Werte desselben Merkmals verwerfen."""
    try:
        world.resolve_contradiction(conn, fact_id)
    except world.NotFound:
        raise HTTPException(status_code=404, detail="Merkmal nicht gefunden") from None
    return {"id": fact_id, "status": "confirmed"}


@router.post("/contradictions/ok")
def contradiction_ok(conn: Conn, body: ContradictionOk) -> dict[str, Any]:
    """„Kein Widerspruch“ für die jetzigen Werte dieses Merkmals."""
    try:
        world.accept_contradiction(conn, body.figure_id, body.attribute)
    except world.NotFound:
        raise HTTPException(status_code=404, detail="Merkmal nicht gefunden") from None
    return {"figure_id": body.figure_id, "attribute": body.attribute}


# --- Schreiben: Kapitelentwürfe aus Vorgaben (app/write/) ----------------------------------------

class BriefIn(BaseModel):
    brief: str = Field(min_length=1, max_length=4000)
    title: str = Field(default="", max_length=200)
    style: str = Field(default="", max_length=1000)
    length: Literal["kurz", "mittel", "lang"] = "mittel"
    after: int | None = None
    styles: list[int] = Field(default=[], max_length=styles.MAX_STYLES)


class DraftText(BaseModel):
    text: str = Field(max_length=200_000)


def _brief(conn: sqlite3.Connection, body: BriefIn) -> Brief:
    if not body.brief.strip():
        raise HTTPException(status_code=422, detail="Bitte beschreiben, was im Kapitel geschehen soll")
    if not conn.execute("SELECT 1 FROM chapter LIMIT 1").fetchone():
        raise HTTPException(status_code=409, detail="Noch kein Manuskript importiert")
    if body.after is not None and not conn.execute("SELECT 1 FROM chapter WHERE ordinal = ?", (body.after,)).fetchone():
        raise HTTPException(status_code=404, detail=f"Kapitel {body.after} gibt es nicht")
    chosen = list(dict.fromkeys(body.styles))
    missing = set(chosen) - {t["id"] for t in styles.get_many(conn, chosen)}
    if missing:
        raise HTTPException(status_code=404, detail="Stilvorlage nicht gefunden")
    return Brief(brief=body.brief, title=body.title, style=body.style, length=body.length, after=body.after,
                 styles=chosen)


def _start_draft(request: Request, conn: sqlite3.Connection, brief: Brief) -> dict[str, Any]:
    state = request.app.state
    if not state.settings.llm_model:
        raise HTTPException(status_code=409, detail="Kein Sprachmodell eingestellt (LLM_MODEL fehlt)")
    if state.bible_job.snapshot()["running"]:
        raise HTTPException(status_code=409, detail="Gerade liest das Modell Kapitel für die Story-Bibel; danach erneut starten")
    if state.summary_job.running():
        raise HTTPException(status_code=409, detail="Gerade werden Kapitel zusammengefasst; danach erneut starten")
    if state.draft_job.running():
        raise HTTPException(status_code=409, detail="Es entsteht schon ein Entwurf; bitte warten")
    after = brief.after if brief.after is not None else conn.execute("SELECT max(ordinal) FROM chapter").fetchone()[0]
    draft_id = drafts.create(conn, brief, after)
    if not state.draft_job.start(draft_id):  # sehr kurz nach der Prüfung oben gestartet
        drafts.delete(conn, draft_id)
        raise HTTPException(status_code=409, detail="Es entsteht schon ein Entwurf; bitte warten")
    return drafts.get(conn, draft_id)


@router.get("/drafts")
def draft_list(request: Request, conn: Conn) -> dict[str, Any]:
    """Alle Entwürfe, neueste zuerst, ohne Volltext; dazu der laufende Entwurf und die Längen."""
    return {"drafts": drafts.listing(conn), "job": request.app.state.draft_job.snapshot(), "lengths": LENGTHS}


@router.post("/drafts/preview")
def draft_preview(conn: Conn, body: BriefIn) -> dict[str, Any]:
    """Was das Modell lesen würde, ohne es zu fragen: erkannte Figuren und Orte, Story-Bibel, Kapitelübersichten,
    Ende des vorigen Kapitels; dazu der Prompt-Umfang."""
    brief = _brief(conn, body)
    ctx = build_context(conn, brief)
    return {**ctx.info(), "bible": ctx.bible, "prompt_chars": len(build_prompt(brief, ctx)),
            "target_words": brief.words()}


@router.post("/drafts")
def draft_create(request: Request, conn: Conn, body: BriefIn) -> dict[str, Any]:
    """Entwurf im Hintergrund schreiben lassen; Antwort sofort mit status „running“."""
    return _start_draft(request, conn, _brief(conn, body))


@router.post("/drafts/{draft_id}/again")
def draft_again(request: Request, conn: Conn, draft_id: int) -> dict[str, Any]:
    """Noch eine Fassung mit denselben Vorgaben (für den Vergleich)."""
    try:
        brief = drafts.brief_of(conn, draft_id)
    except drafts.NotFound:
        raise HTTPException(status_code=404, detail="Entwurf nicht gefunden") from None
    if brief.after is not None and not conn.execute("SELECT 1 FROM chapter WHERE ordinal = ?", (brief.after,)).fetchone():
        raise HTTPException(status_code=409, detail=f"Kapitel {brief.after} gibt es nicht mehr")
    return _start_draft(request, conn, brief)


@router.get("/drafts/{draft_id}")
def draft_get(conn: Conn, draft_id: int) -> dict[str, Any]:
    try:
        return drafts.get(conn, draft_id)
    except drafts.NotFound:
        raise HTTPException(status_code=404, detail="Entwurf nicht gefunden") from None


@router.put("/drafts/{draft_id}")
def draft_edit(conn: Conn, draft_id: int, body: DraftText) -> dict[str, Any]:
    try:
        drafts.edit(conn, draft_id, body.text)
        return drafts.get(conn, draft_id)
    except drafts.NotFound:
        raise HTTPException(status_code=404, detail="Entwurf nicht gefunden oder nicht fertig") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.delete("/drafts/{draft_id}")
def draft_delete(conn: Conn, draft_id: int) -> dict[str, Any]:
    try:
        drafts.delete(conn, draft_id)
    except drafts.NotFound:
        raise HTTPException(status_code=404, detail="Entwurf nicht gefunden oder noch in Arbeit") from None
    return {"deleted": draft_id}


class StyleIn(BaseModel):
    name: str = Field(max_length=100)
    note: str = Field(default="", max_length=200)
    text: str = Field(max_length=styles.STYLE_MAX_CHARS + 2000)  # genaue Grenze prüft styles._clean mit Meldung
    chapter_ordinal: int | None = None
    paragraph: int | None = None


@router.get("/styles")
def style_list(conn: Conn) -> dict[str, Any]:
    """Katalog der Stilvorlagen und die Grenzen (Zeichen je Vorlage, Vorlagen je Entwurf)."""
    return {"styles": styles.listing(conn), "max_chars": styles.STYLE_MAX_CHARS, "max_styles": styles.MAX_STYLES}


@router.post("/styles")
def style_create(conn: Conn, body: StyleIn) -> dict[str, Any]:
    try:
        style_id = styles.create(conn, body.name, body.text, body.note, body.chapter_ordinal, body.paragraph)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return styles.get_many(conn, [style_id])[0]


@router.put("/styles/{style_id}")
def style_update(conn: Conn, style_id: int, body: StyleIn) -> dict[str, Any]:
    try:
        styles.update(conn, style_id, body.name, body.text, body.note)
    except styles.NotFound:
        raise HTTPException(status_code=404, detail="Stilvorlage nicht gefunden") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return styles.get_many(conn, [style_id])[0]


@router.delete("/styles/{style_id}")
def style_delete(conn: Conn, style_id: int) -> dict[str, Any]:
    try:
        styles.delete(conn, style_id)
    except styles.NotFound:
        raise HTTPException(status_code=404, detail="Stilvorlage nicht gefunden") from None
    return {"deleted": style_id}


@router.get("/passage")
def passage(conn: Conn, chapter: int, paragraph: int) -> dict[str, Any]:
    """Absätze ab einer Stelle bis zur Größe einer Stilvorlage: Vorschlag für eine neue Vorlage."""
    try:
        return styles.passage(conn, chapter, paragraph)
    except styles.NotFound:
        raise HTTPException(status_code=404, detail="Stelle nicht gefunden") from None


def _llm_factory(settings: Settings, timeout_s: float | None = None) -> Callable[[], ChatClient]:
    def make() -> ChatClient:
        return LLMClient(base_url=settings.llm_base_url, api_key=settings.llm_api_key, model=settings.llm_model,
                         timeout_s=timeout_s or settings.llm_timeout_s, max_attempts=settings.llm_max_attempts)
    return make


class SharedEmbedder:
    """Ein Embedding-Modell für den ganzen Prozess (Einbettungslauf und Fragen), erst bei Bedarf geladen: bge-m3
    belegt rund 1 GB Arbeitsspeicher und soll nicht doppelt geladen werden."""

    name = MODEL_NAME

    def __init__(self, model_dir: Path, threads: int, factory: Callable[[], Embedder] | None = None) -> None:
        self._model_dir = model_dir
        self._factory = factory or (lambda: BgeM3(model_dir, threads))
        self._injected = factory is not None
        self._instance: Embedder | None = None
        self._lock = threading.Lock()

    def ready(self) -> bool:
        return self._injected or model_present(self._model_dir)

    def get(self) -> Embedder:
        with self._lock:
            if self._instance is None:
                self._instance = self._factory()
            return self._instance

    def encode(self, texts: list[str]):
        return self.get().encode(texts)


def create_app(settings: Settings | None = None, llm_factory: Callable[[], ChatClient] | None = None,
               embedder_factory: Callable[[], Embedder] | None = None) -> FastAPI:
    """llm_factory ersetzt in Tests den echten Client für strata, embedder_factory das Embedding-Modell (dann ohne
    Download)."""
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        s: Settings = app.state.settings
        s.data_dir.mkdir(parents=True, exist_ok=True)
        conn = db.connect(s.db_path)
        try:
            db.migrate(conn)
            drafts.interrupted(conn)
        finally:
            conn.close()
        yield

    app = FastAPI(title="knowha-fusion", lifespan=lifespan)
    app.state.settings = s = settings or get_settings()
    app.state.llm_factory = llm_factory or _llm_factory(s)
    app.state.bible_job = BibleJob(s.db_path, app.state.llm_factory, s.llm_model)
    app.state.summary_job = SummaryJob(s.db_path, app.state.llm_factory, s.llm_model)
    app.state.draft_job = DraftJob(s.db_path, llm_factory or _llm_factory(s, s.draft_timeout_s), s.llm_model)
    app.state.embedder = SharedEmbedder(s.model_dir, s.embed_threads, embedder_factory)
    app.state.vector_index = VectorIndex(MODEL_NAME)
    app.state.embed_job = EmbedJob(s.db_path, s.model_dir, app.state.embedder.get, MODEL_NAME,
                                   download=None if embedder_factory else download_model)
    app.include_router(router)
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app


app = create_app()
