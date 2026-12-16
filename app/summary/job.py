"""Hintergrundlauf: Kapitel nacheinander zusammenfassen lassen.

Muster wie app/bible/job.py: ein Lauf zur Zeit, ein Thread im App-Prozess, Stand nur im Speicher; was geschrieben
ist, steht in summary. Gestartet wird nur auf Wunsch des Autors. Läuft gerade der Lesedurchgang der Story-Bibel,
lehnt die API den Start ab (beide fragen dasselbe Modell, das sonst doppelt so lange braucht).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app import db
from app.bible.extract import ChatClient
from app.search.passages import chapter_paragraphs
from app.summary.store import record_error, save
from app.summary.summarize import SummaryError, summarize_chapter

logger = logging.getLogger(__name__)


@dataclass
class SummaryState:
    running: bool = False
    total: int = 0
    done: int = 0
    current: str | None = None
    stop_requested: bool = False
    started_at: float | None = None
    finished_at: float | None = None
    duration_ms: int = 0
    errors: list[str] = field(default_factory=list)


class SummaryJob:
    def __init__(self, db_path: Path, client_factory: Callable[[], ChatClient], model: str) -> None:
        self._db_path = db_path
        self._client_factory = client_factory
        self._model = model
        self._lock = threading.Lock()
        self._state = SummaryState()
        self._thread: threading.Thread | None = None

    def snapshot(self) -> dict:
        with self._lock:
            return asdict(self._state)

    def running(self) -> bool:
        with self._lock:
            return self._state.running

    def start(self, chapter_ids: list[int]) -> bool:
        with self._lock:
            if self._state.running:
                return False
            self._state = SummaryState(running=True, total=len(chapter_ids), started_at=time.time())
            self._thread = threading.Thread(target=self._run, args=(list(chapter_ids),), name="zusammenfassen",
                                            daemon=True)
            self._thread.start()
            return True

    def stop(self) -> None:
        with self._lock:
            if self._state.running:
                self._state.stop_requested = True

    def wait(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self, chapter_ids: list[int]) -> None:
        conn = db.connect(self._db_path)
        try:
            client = self._client_factory()
            for chapter_id in chapter_ids:
                with self._lock:
                    if self._state.stop_requested:
                        break
                row = conn.execute("SELECT id, ordinal, title, text, content_hash FROM chapter WHERE id = ?",
                                   (chapter_id,)).fetchone()
                if row is None:  # inzwischen durch einen Import entfernt
                    self._advance()
                    continue
                label = f"Kapitel {row['ordinal']} „{row['title']}“"
                with self._lock:
                    self._state.current = label
                try:
                    summary = summarize_chapter(conn, client, model=self._model, ordinal=row["ordinal"],
                                                title=row["title"], paragraphs=chapter_paragraphs(row["text"]))
                except SummaryError as exc:
                    record_error(conn, row["id"], row["content_hash"], str(exc))
                    self._advance(error=f"{label}: {exc}")
                    continue
                save(conn, row["id"], row["content_hash"], summary)
                self._advance(duration_ms=summary.duration_ms)
        except Exception as exc:  # unerwartet: Lauf beenden, Meldung zeigen, nicht still sterben
            logger.exception("Zusammenfassen abgebrochen")
            self._advance(error=f"Lauf abgebrochen: {exc.__class__.__name__}: {exc}", count=False)
        finally:
            conn.close()
            with self._lock:
                self._state.running = False
                self._state.current = None
                self._state.finished_at = time.time()

    def _advance(self, *, error: str | None = None, duration_ms: int = 0, count: bool = True) -> None:
        with self._lock:
            if count:
                self._state.done += 1
            self._state.duration_ms += duration_ms
            if error:
                self._state.errors.append(error)
