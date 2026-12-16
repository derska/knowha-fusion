"""Hintergrundlauf: Kapitel nacheinander vom Sprachmodell lesen lassen.

Ein Lauf zur Zeit, in einem Thread des einen App-Prozesses (die App läuft mit einem Prozess, siehe Dockerfile).
Der Stand lebt nur im Speicher; was gelesen ist, steht in bible_reading. Ein abgebrochener oder durch einen
Neustart verlorener Lauf wird einfach neu gestartet und liest dann nur, was noch fehlt.
Gestartet wird nur auf Wunsch des Autors (Knopf in der Oberfläche), nie automatisch.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app import db
from app.bible.extract import ChatClient, ExtractError, Focus, extract_chapter
from app.bible import world_store
from app.bible.store import apply_extraction, figures_stale, record_error
from app.bible.world import extract_world, known_names
from app.search.passages import chapter_paragraphs

logger = logging.getLogger(__name__)


@dataclass
class JobState:
    running: bool = False
    total: int = 0
    done: int = 0
    current: str | None = None
    focus: str | None = None  # Name der Figur bei einem gezielten Durchgang
    stop_requested: bool = False
    started_at: float | None = None
    finished_at: float | None = None
    figures: int = 0
    relations: int = 0
    places: int = 0
    events: int = 0
    facts: int = 0
    dropped: int = 0
    errors: list[str] = field(default_factory=list)


class BibleJob:
    def __init__(self, db_path: Path, client_factory: Callable[[], ChatClient], model: str) -> None:
        self._db_path = db_path
        self._client_factory = client_factory
        self._model = model
        self._lock = threading.Lock()
        self._state = JobState()
        self._thread: threading.Thread | None = None

    def snapshot(self) -> dict:
        with self._lock:
            return asdict(self._state)

    def start(self, chapter_ids: list[int], focus: Focus | None = None, force: bool = False) -> bool:
        """False, wenn schon ein Lauf aktiv ist. Mit focus: gezielter Durchgang für diese Figur (nur Figuren).
        Je Kapitel laufen beide Durchgänge (Figuren, dann Orte und Ereignisse), aber nur die veralteten;
        force: beide, auch wenn sie aktuell sind."""
        with self._lock:
            if self._state.running:
                return False
            self._state = JobState(running=True, total=len(chapter_ids), started_at=time.time(),
                                   focus=focus.name if focus else None)
            self._thread = threading.Thread(target=self._run, args=(list(chapter_ids), focus, force), name="bibel",
                                            daemon=True)
            self._thread.start()
            return True

    def stop(self) -> None:
        with self._lock:
            if self._state.running:
                self._state.stop_requested = True

    def wait(self, timeout: float | None = None) -> None:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def _update(self, **values) -> None:
        with self._lock:
            for k, v in values.items():
                setattr(self._state, k, v)

    def _run(self, chapter_ids: list[int], focus: Focus | None = None, force: bool = False) -> None:
        conn = db.connect(self._db_path)
        try:
            client = self._client_factory()
            for chapter_id in chapter_ids:
                if self.snapshot()["stop_requested"]:
                    break
                row = conn.execute("SELECT id, ordinal, title, text, content_hash FROM chapter WHERE id = ?",
                                   (chapter_id,)).fetchone()
                if row is None:  # inzwischen durch einen Import entfernt
                    self._advance()
                    continue
                label = f"Kapitel {row['ordinal']} „{row['title']}“"
                paragraphs = chapter_paragraphs(row["text"])
                counts: dict[str, int] = {}
                errors = []
                if focus is not None or force or figures_stale(conn, row["id"]):
                    self._update(current=f"{label}, Figuren")
                    try:
                        extraction = extract_chapter(conn, client, model=self._model, ordinal=row["ordinal"],
                                                     title=row["title"], paragraphs=paragraphs, focus=focus)
                        counts.update(apply_extraction(conn, row["id"], row["content_hash"], extraction,
                                                       additive=focus is not None) or {})
                    except ExtractError as exc:
                        if focus is None:  # ein gezielter Durchgang ändert den Lesestand des Kapitels nicht
                            record_error(conn, row["id"], row["content_hash"], str(exc))
                        errors.append(f"{label} (Figuren): {exc}")
                if focus is None and (force or world_store.is_stale(conn, row["id"])):
                    if self.snapshot()["stop_requested"] and counts:
                        self._advance(counts=counts)  # Figuren sind gelesen; Orte folgen beim nächsten Lauf
                        break
                    self._update(current=f"{label}, Orte und Ereignisse")
                    try:
                        world = extract_world(conn, client, model=self._model, ordinal=row["ordinal"],
                                              title=row["title"], paragraphs=paragraphs,
                                              names=known_names(conn, row["id"]))
                        for key, n in (world_store.apply_world(conn, row["id"], row["content_hash"], world)
                                       or {}).items():
                            counts[key] = counts.get(key, 0) + n
                    except ExtractError as exc:
                        world_store.record_error(conn, row["id"], row["content_hash"], str(exc))
                        errors.append(f"{label} (Orte und Ereignisse): {exc}")
                self._advance(counts=counts, error="; ".join(errors) or None)
        except Exception as exc:  # unerwartet: Lauf beenden, Meldung zeigen, nicht still sterben
            logger.exception("Lauf der Story-Bibel abgebrochen")
            self._advance(error=f"Lauf abgebrochen: {exc.__class__.__name__}: {exc}", count=False)
        finally:
            conn.close()
            self._update(running=False, current=None, finished_at=time.time())

    def _advance(self, *, counts: dict[str, int] | None = None, error: str | None = None, count: bool = True) -> None:
        with self._lock:
            s = self._state
            if count:
                s.done += 1
            for key in ("figures", "relations", "places", "events", "facts", "dropped"):
                setattr(s, key, getattr(s, key) + (counts or {}).get(key, 0))
            if error:
                s.errors.append(error)
