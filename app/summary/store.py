"""Kapitelzusammenfassungen speichern, Stand bestimmen, Bearbeitungen des Autors festhalten.

Zustände je Kapitel (state):
- missing: noch keine Zusammenfassung
- current: passt zum Kapiteltext (und, wenn vom Modell, zur aktuellen Leseanweisung)
- outdated: vom Modell, Kapitel oder Leseanweisung seither geändert; wird beim nächsten Lauf neu geschrieben
- check: vom Autor bearbeitet, Kapitel seither geändert; wird nie still überschrieben, sondern zum Prüfen gezeigt
- error: der letzte Versuch scheiterte
"""

from __future__ import annotations

import sqlite3
from typing import Any

from app.summary.summarize import PROMPT_VERSION, Summary

STATES = ("missing", "current", "outdated", "check", "error")


class NotFound(LookupError):
    pass


def _state(row: sqlite3.Row) -> str:
    if row["status"] is None:
        return "missing"
    if row["status"] == "error":
        return "error"
    if row["source_hash"] != row["content_hash"]:
        return "check" if row["edited"] else "outdated"
    if not row["edited"] and row["prompt_version"] != PROMPT_VERSION:
        return "outdated"
    return "current"


_SELECT = ("SELECT c.id AS chapter_id, c.ordinal, c.title, c.word_count, c.content_hash, s.text, s.status, s.error, "
           "s.edited, s.source_hash, s.prompt_version, s.duration_ms, s.updated_at "
           "FROM chapter c LEFT JOIN summary s ON s.chapter_id = c.id")


def listing(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    out = []
    for r in conn.execute(_SELECT + " ORDER BY c.ordinal"):
        out.append({"chapter_id": r["chapter_id"], "ordinal": r["ordinal"], "title": r["title"],
                    "word_count": r["word_count"], "state": _state(r), "text": r["text"] or "",
                    "edited": bool(r["edited"]), "error": r["error"], "duration_ms": r["duration_ms"],
                    "updated_at": r["updated_at"]})
    return out


def overview(conn: sqlite3.Connection) -> dict[str, int]:
    counts = {s: 0 for s in STATES}
    for item in listing(conn):
        counts[item["state"]] += 1
    counts["total"] = sum(counts[s] for s in STATES)
    return counts


def chapters_to_write(conn: sqlite3.Connection) -> list[int]:
    """Was ein Lauf „neue und geänderte“ schreibt: fehlend, veraltet, mit Fehler. Nie vom Autor Bearbeitetes."""
    return [i["chapter_id"] for i in listing(conn) if i["state"] in ("missing", "outdated", "error")]


def is_edited(conn: sqlite3.Connection, chapter_id: int) -> bool:
    row = conn.execute("SELECT edited FROM summary WHERE chapter_id = ?", (chapter_id,)).fetchone()
    return bool(row and row[0])


def save(conn: sqlite3.Connection, chapter_id: int, content_hash: str, summary: Summary) -> None:
    """Vom Modell geschrieben: ersetzt auch eine bearbeitete Fassung (nur auf ausdrücklichen Wunsch gestartet)."""
    conn.execute(
        "INSERT INTO summary (chapter_id, text, source_hash, prompt_version, status, error, edited, llm_call_ids, "
        "duration_ms, updated_at) VALUES (?, ?, ?, ?, 'ok', NULL, 0, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now')) "
        "ON CONFLICT (chapter_id) DO UPDATE SET text = excluded.text, source_hash = excluded.source_hash, "
        "prompt_version = excluded.prompt_version, status = 'ok', error = NULL, edited = 0, "
        "llm_call_ids = excluded.llm_call_ids, duration_ms = excluded.duration_ms, updated_at = excluded.updated_at",
        (chapter_id, summary.text(), content_hash, PROMPT_VERSION, ",".join(map(str, summary.call_ids)),
         summary.duration_ms))
    conn.commit()


def record_error(conn: sqlite3.Connection, chapter_id: int, content_hash: str, error: str) -> None:
    """Fehler vermerken. Eine vorhandene Zusammenfassung bleibt mit ihrem Text erhalten, nur der Zustand wechselt;
    eine vom Autor bearbeitete wird gar nicht angetastet."""
    if is_edited(conn, chapter_id):
        return
    conn.execute(
        "INSERT INTO summary (chapter_id, text, source_hash, prompt_version, status, error) "
        "VALUES (?, '', ?, ?, 'error', ?) ON CONFLICT (chapter_id) DO UPDATE SET status = 'error', "
        "error = excluded.error, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')",
        (chapter_id, content_hash, PROMPT_VERSION, error))
    conn.commit()


def _chapter_hash(conn: sqlite3.Connection, chapter_id: int) -> str:
    row = conn.execute("SELECT content_hash FROM chapter WHERE id = ?", (chapter_id,)).fetchone()
    if row is None:
        raise NotFound(chapter_id)
    return row[0]


def edit(conn: sqlite3.Connection, chapter_id: int, text: str) -> None:
    """Vom Autor geschrieben oder geändert: gilt ab jetzt für den aktuellen Kapiteltext und wird nie still ersetzt."""
    content_hash = _chapter_hash(conn, chapter_id)
    conn.execute(
        "INSERT INTO summary (chapter_id, text, source_hash, prompt_version, status, edited) "
        "VALUES (?, ?, ?, ?, 'ok', 1) ON CONFLICT (chapter_id) DO UPDATE SET text = excluded.text, "
        "source_hash = excluded.source_hash, status = 'ok', error = NULL, edited = 1, "
        "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')",
        (chapter_id, text.strip(), content_hash, PROMPT_VERSION))
    conn.commit()


def mark_checked(conn: sqlite3.Connection, chapter_id: int) -> None:
    """Der Autor hat seine Fassung nach einer Kapiteländerung geprüft: passt weiter."""
    content_hash = _chapter_hash(conn, chapter_id)
    if conn.execute("UPDATE summary SET source_hash = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') "
                    "WHERE chapter_id = ? AND status = 'ok'", (content_hash, chapter_id)).rowcount == 0:
        raise NotFound(chapter_id)
    conn.commit()


def for_answers(conn: sqlite3.Connection, until: int | None = None) -> list[dict[str, Any]]:
    """Zusammenfassungen mit Text für die Antworten, in Buchreihenfolge, optional nur bis Kapitel N.
    Veraltete und zu prüfende gehen mit, gekennzeichnet: Eine leicht veraltete Übersicht ist besser als keine."""
    out = []
    for item in listing(conn):
        if until is not None and item["ordinal"] > until:
            continue
        if item["text"] and item["state"] != "missing":
            out.append({"chapter_id": item["chapter_id"], "ordinal": item["ordinal"], "title": item["title"],
                        "text": item["text"], "stale": item["state"] in ("outdated", "check", "error")})
    return out
