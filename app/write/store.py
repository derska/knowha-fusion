"""Kapitelentwürfe in SQLite. Ein Entwurf ist ein Vorschlag; er ändert weder Manuskript noch Papyrus."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from app.write.draft import PROMPT_VERSION, Brief, Draft, brief_from_json, brief_json, word_count

_NOW = "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"


class NotFound(LookupError):
    pass


def create(conn: sqlite3.Connection, brief: Brief, after: int | None) -> int:
    cur = conn.execute("INSERT INTO draft (after_ordinal, title, brief, prompt_version) VALUES (?, ?, ?, ?)",
                       (after, brief.title.strip(), json.dumps(brief_json(brief), ensure_ascii=False), PROMPT_VERSION))
    conn.commit()
    return cur.lastrowid


def finish(conn: sqlite3.Connection, draft_id: int, draft: Draft, context: dict[str, Any]) -> None:
    title = conn.execute("SELECT title FROM draft WHERE id = ?", (draft_id,)).fetchone()
    first_line = draft.text.split("\n", 1)[0].strip()
    conn.execute(
        f"UPDATE draft SET status = 'ok', text = ?, truncated = ?, error = NULL, context = ?, llm_call_id = ?, "
        f"duration_ms = ?, title = ?, updated_at = {_NOW} WHERE id = ?",
        (draft.text, int(draft.truncated), json.dumps(context, ensure_ascii=False), draft.call_id, draft.duration_ms,
         (title and title[0]) or first_line[:200], draft_id))
    conn.commit()


def fail(conn: sqlite3.Connection, draft_id: int, error: str, context: dict[str, Any] | None = None) -> None:
    conn.execute(f"UPDATE draft SET status = 'error', error = ?, context = coalesce(?, context), updated_at = {_NOW} "
                 "WHERE id = ?", (error, json.dumps(context, ensure_ascii=False) if context else None, draft_id))
    conn.commit()


def interrupted(conn: sqlite3.Connection) -> None:
    """Beim Start: Entwürfe, die beim letzten Beenden der App noch liefen, als abgebrochen vermerken."""
    conn.execute(f"UPDATE draft SET status = 'error', error = 'abgebrochen (App neu gestartet)', updated_at = {_NOW} "
                 "WHERE status = 'running'")
    conn.commit()


def _row(r: sqlite3.Row, full: bool) -> dict[str, Any]:
    brief = json.loads(r["brief"])
    out = {"id": r["id"], "after": r["after_ordinal"], "title": r["title"], "status": r["status"],
           "truncated": bool(r["truncated"]), "edited": bool(r["edited"]), "error": r["error"],
           "words": word_count(r["text"]), "target_words": brief_from_json(brief).words(),
           "duration_ms": r["duration_ms"], "created_at": r["created_at"], "updated_at": r["updated_at"],
           "brief": brief, "prompt_version": r["prompt_version"]}
    if full:
        out["text"] = r["text"]
        out["context"] = json.loads(r["context"] or "{}")
    else:
        out["excerpt"] = r["text"].split("\n\n", 1)[-1][:240]
    return out


def listing(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [_row(r, False) for r in conn.execute("SELECT * FROM draft ORDER BY id DESC")]


def get(conn: sqlite3.Connection, draft_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM draft WHERE id = ?", (draft_id,)).fetchone()
    if row is None:
        raise NotFound(f"draft {draft_id}")
    return _row(row, True)


def edit(conn: sqlite3.Connection, draft_id: int, text: str) -> None:
    text = text.replace("\r\n", "\n").strip()
    if not text:
        raise ValueError("Der Entwurf ist leer; zum Entfernen „Löschen“ nehmen")
    cur = conn.execute(f"UPDATE draft SET text = ?, edited = 1, updated_at = {_NOW} WHERE id = ? AND status = 'ok'",
                       (text, draft_id))
    conn.commit()
    if not cur.rowcount:
        raise NotFound(f"draft {draft_id}")


def delete(conn: sqlite3.Connection, draft_id: int) -> None:
    cur = conn.execute("DELETE FROM draft WHERE id = ? AND status <> 'running'", (draft_id,))
    conn.commit()
    if not cur.rowcount:
        raise NotFound(f"draft {draft_id}")


def brief_of(conn: sqlite3.Connection, draft_id: int) -> Brief:
    row = conn.execute("SELECT brief FROM draft WHERE id = ?", (draft_id,)).fetchone()
    if row is None:
        raise NotFound(f"draft {draft_id}")
    return brief_from_json(json.loads(row[0]))
