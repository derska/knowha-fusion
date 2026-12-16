"""Hintergrundlauf: Textstücke einbetten (Bedeutungssuche, KH-005).

Muster wie app/bible/job.py: ein Lauf zur Zeit, ein Thread im App-Prozess, Stand nur im Speicher. Was eingebettet
ist, steht in chunk.embedding_model; ein abgebrochener Lauf bettet beim nächsten Start nur ein, was noch fehlt.
Fehlt das Modell, wird es zuerst geladen (≈ 590 MB). Gestartet wird auf Wunsch des Autors.

Die Stücke gehen in kleinen Gruppen an das Modell und werden je Gruppe gespeichert. So bleibt der Speicherbedarf
klein, und ein Abbruch verliert höchstens eine Gruppe.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app import db
from app.search.embed import TOTAL_BYTES, EmbedError, Embedder, download_model, model_present
from app.search.vectors import pending, store

logger = logging.getLogger(__name__)

BATCH = 16


@dataclass
class EmbedState:
    running: bool = False
    phase: str | None = None     # "download" | "embed"
    total: int = 0
    done: int = 0
    downloaded: int = 0
    download_total: int = TOTAL_BYTES
    stop_requested: bool = False
    started_at: float | None = None
    finished_at: float | None = None
    errors: list[str] = field(default_factory=list)


class EmbedJob:
    def __init__(self, db_path: Path, model_dir: Path, embedder_factory: Callable[[], Embedder],
                 model_name: str, *, download: Callable[..., None] | None = download_model) -> None:
        self._db_path = db_path
        self._model_dir = model_dir
        self._factory = embedder_factory
        self._model_name = model_name
        self._download = download
        self._lock = threading.Lock()
        self._state = EmbedState()
        self._thread: threading.Thread | None = None

    def snapshot(self) -> dict:
        with self._lock:
            return asdict(self._state)

    def start(self) -> bool:
        with self._lock:
            if self._state.running:
                return False
            self._state = EmbedState(running=True, started_at=time.time())
            self._thread = threading.Thread(target=self._run, name="einbetten", daemon=True)
            self._thread.start()
            return True

    def stop(self) -> None:
        with self._lock:
            if self._state.running:
                self._state.stop_requested = True

    def wait(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _update(self, **values) -> None:
        with self._lock:
            for k, v in values.items():
                setattr(self._state, k, v)

    def _stopping(self) -> bool:
        with self._lock:
            return self._state.stop_requested

    def _run(self) -> None:
        conn = db.connect(self._db_path)
        try:
            if self._download is not None and not model_present(self._model_dir):
                self._update(phase="download")
                self._download(self._model_dir, progress=lambda n: self._update(downloaded=n), stop=self._stopping)
            todo = pending(conn, self._model_name)
            self._update(phase="embed", total=len(todo))
            if not todo:
                return
            embedder = self._factory()
            for i in range(0, len(todo), BATCH):
                if self._stopping():
                    break
                batch = todo[i:i + BATCH]
                vectors = embedder.encode([r["text"] for r in batch])
                store(conn, [r["id"] for r in batch], vectors, self._model_name)
                self._update(done=i + len(batch))
        except EmbedError as exc:
            self._error(str(exc))
        except Exception as exc:  # unerwartet: Lauf beenden, Meldung zeigen, nicht still sterben
            logger.exception("Einbetten abgebrochen")
            self._error(f"Einbetten abgebrochen: {exc.__class__.__name__}: {exc}")
        finally:
            conn.close()
            self._update(running=False, finished_at=time.time())

    def _error(self, text: str) -> None:
        with self._lock:
            self._state.errors.append(text)
