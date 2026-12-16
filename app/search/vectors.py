"""Vektoren der Textstücke ablegen und durchsuchen (Bedeutungssuche, KH-005).

Ablage: chunk.embedding als float16 (2 KB je Stück), chunk.embedding_model sagt, welches Modell ihn erzeugt hat.
Suche: alle Vektoren eines Modells als eine numpy-Matrix im Speicher, Skalarprodukt mit dem Fragevektor (die Vektoren
sind normiert, das ist die Kosinus-Ähnlichkeit). Bei 15.000 Stücken sind das rund 60 MB und wenige Millisekunden;
ein Vektorindex lohnt sich bei dieser Größe nicht (docs/bewertung.md, Abschnitt 3). Die Matrix wird neu geladen,
sobald sich Zahl oder höchste Nummer der eingebetteten Stücke ändert, also nach einem Import oder Einbettungslauf.
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass

import numpy as np

from app.search.embed import Embedder


def pending(conn: sqlite3.Connection, model: str, limit: int | None = None) -> list[sqlite3.Row]:
    """Stücke ohne Vektor dieses Modells, Kapitel für Kapitel."""
    sql = ("SELECT k.id, k.text FROM chunk k JOIN chapter c ON c.id = k.chapter_id "
           "WHERE k.embedding_model IS NOT ? OR k.embedding IS NULL ORDER BY c.ordinal, k.id")
    if limit is not None:
        sql += f" LIMIT {int(limit)}"
    return conn.execute(sql, (model,)).fetchall()


def counts(conn: sqlite3.Connection, model: str) -> dict[str, int]:
    row = conn.execute("SELECT count(*) AS total, "
                       "sum(CASE WHEN embedding_model = ? AND embedding IS NOT NULL THEN 1 ELSE 0 END) AS done "
                       "FROM chunk", (model,)).fetchone()
    total, done = row["total"], row["done"] or 0
    return {"total": total, "done": done, "missing": total - done}


def store(conn: sqlite3.Connection, ids: list[int], vectors: np.ndarray, model: str) -> None:
    conn.executemany("UPDATE chunk SET embedding = ?, embedding_model = ? WHERE id = ?",
                     [(v.astype(np.float16).tobytes(), model, i) for i, v in zip(ids, vectors)])
    conn.commit()


@dataclass
class _Matrix:
    key: tuple[int, int]
    vectors: np.ndarray        # (n, d) float32
    chapter_id: np.ndarray
    ordinal: np.ndarray        # Kapitelnummer
    par_start: np.ndarray
    par_end: np.ndarray


class VectorIndex:
    """Matrix der Vektoren eines Modells, im Speicher gehalten, bei Änderungen neu geladen."""

    def __init__(self, model: str) -> None:
        self.model = model
        self._matrix: _Matrix | None = None
        self._lock = threading.Lock()

    def _load(self, conn: sqlite3.Connection) -> _Matrix | None:
        key = tuple(conn.execute("SELECT count(*), coalesce(max(id), 0) FROM chunk WHERE embedding_model = ? "
                                 "AND embedding IS NOT NULL", (self.model,)).fetchone())
        with self._lock:
            if self._matrix is not None and self._matrix.key == key:
                return self._matrix
            if key[0] == 0:
                self._matrix = None
                return None
            rows = conn.execute(
                "SELECT k.embedding, k.chapter_id, c.ordinal, k.par_start, k.par_end FROM chunk k "
                "JOIN chapter c ON c.id = k.chapter_id WHERE k.embedding_model = ? AND k.embedding IS NOT NULL",
                (self.model,)).fetchall()
            vectors = np.vstack([np.frombuffer(r[0], dtype=np.float16) for r in rows]).astype(np.float32)
            self._matrix = _Matrix(key=key, vectors=vectors,
                                   chapter_id=np.array([r[1] for r in rows]), ordinal=np.array([r[2] for r in rows]),
                                   par_start=np.array([r[3] for r in rows]), par_end=np.array([r[4] for r in rows]))
            return self._matrix

    def available(self, conn: sqlite3.Connection) -> bool:
        return self._load(conn) is not None

    def paragraphs(self, conn: sqlite3.Connection, query: np.ndarray, *, until: int | None = None,
                   top: int = 60, min_score: float = 0.0) -> list[tuple[int, int, float]]:
        """Absätze nach Ähnlichkeit zur Frage: (chapter_id, Absatz, Ähnlichkeit), beste zuerst. Ein Stück gibt
        seine Ähnlichkeit an alle seine Absätze weiter; je Absatz zählt das beste Stück."""
        m = self._load(conn)
        if m is None:
            return []
        scores = m.vectors @ query.astype(np.float32)
        if until is not None:
            scores = np.where(m.ordinal <= until, scores, -1.0)
        order = np.argsort(-scores)[:top]
        best: dict[tuple[int, int], float] = {}
        for i in order:
            score = float(scores[i])
            if score < min_score:
                break
            for n in range(int(m.par_start[i]), int(m.par_end[i]) + 1):
                key = (int(m.chapter_id[i]), n)
                best[key] = max(best.get(key, -1.0), score)
        return sorted(((c, n, s) for (c, n), s in best.items()), key=lambda t: -t[2])


@dataclass
class Semantic:
    """Bedeutungssuche für die Antworten: Embedder für die Frage plus Index über die Stücke."""
    embedder: Embedder
    index: VectorIndex

    def rank(self, conn: sqlite3.Connection, question: str, *, until: int | None = None, top: int = 60,
             min_score: float = 0.0) -> list[tuple[int, int, float]]:
        if not self.index.available(conn):
            return []
        query = self.embedder.encode([question])[0]
        return self.index.paragraphs(conn, query, until=until, top=top, min_score=min_score)
