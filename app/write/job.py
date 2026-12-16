"""Hintergrundlauf: einen Kapitelentwurf schreiben lassen.

Muster wie app/summary/job.py: ein Entwurf zur Zeit, ein Thread im App-Prozess. Was entsteht, steht in draft;
der Stand im Speicher sagt nur, ob gerade einer läuft. Story-Bibel, Zusammenfassungen und Entwürfe laufen nicht
gleichzeitig (alle fragen dasselbe Modell); das prüft die API.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from app import db
from app.bible.extract import ChatClient
from app.write import store
from app.write.draft import DraftError, build_context, write_draft
from app.write.styles import copied_phrases

logger = logging.getLogger(__name__)


@dataclass
class DraftState:
    running: bool = False
    draft_id: int | None = None
    started_at: float | None = None
    finished_at: float | None = None


class DraftJob:
    def __init__(self, db_path: Path, client_factory: Callable[[], ChatClient], model: str) -> None:
        self._db_path = db_path
        self._client_factory = client_factory
        self._model = model
        self._lock = threading.Lock()
        self._state = DraftState()
        self._thread: threading.Thread | None = None

    def snapshot(self) -> dict:
        with self._lock:
            return asdict(self._state)

    def running(self) -> bool:
        with self._lock:
            return self._state.running

    def start(self, draft_id: int) -> bool:
        with self._lock:
            if self._state.running:
                return False
            self._state = DraftState(running=True, draft_id=draft_id, started_at=time.time())
            self._thread = threading.Thread(target=self._run, args=(draft_id,), name="entwurf", daemon=True)
            self._thread.start()
            return True

    def wait(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self, draft_id: int) -> None:
        conn = db.connect(self._db_path)
        context = None
        try:
            brief = store.brief_of(conn, draft_id)
            ctx = build_context(conn, brief)
            context = ctx.info()
            draft = write_draft(conn, self._client_factory(), model=self._model, brief=brief, ctx=ctx)
            context["copied"] = copied_phrases(draft.text, ctx.styles)[:5]
            store.finish(conn, draft_id, draft, context)
        except DraftError as exc:
            store.fail(conn, draft_id, str(exc), context)
        except store.NotFound:
            pass  # inzwischen gelöscht
        except Exception as exc:  # unerwartet: vermerken, nicht still sterben
            logger.exception("Entwurf abgebrochen")
            store.fail(conn, draft_id, f"{exc.__class__.__name__}: {exc}", context)
        finally:
            conn.close()
            with self._lock:
                self._state.running = False
                self._state.finished_at = time.time()
