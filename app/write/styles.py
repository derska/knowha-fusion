"""Stilvorlagen: ein Katalog von Passagen, von denen der Autor je Kapitelentwurf bis zu drei wählt.

Größe: höchstens STYLE_MAX_CHARS je Vorlage. 3.000 Zeichen sind etwa 1,7 Normseiten oder 750 Tokens: genug für
mehrere Absätze mit Dialog, an denen Satzlänge und Rhythmus erkennbar werden. Drei Vorlagen (9.000 Zeichen) nimmt
app/write/draft.py vom Budget für das Ende des vorigen Kapitels weg, damit der Prompt nicht wächst und mit Entwurf
und Denkphase im KV-residenten Kontext von strata bleibt (docs/bewertung.md, Abschnitt 4).
"""

from __future__ import annotations

import sqlite3
from typing import Any

from app.search.passages import chapter_paragraphs

STYLE_MAX_CHARS = 3_000
MAX_STYLES = 3
_NOW = "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"


class NotFound(LookupError):
    pass


def _clean(name: str, text: str) -> tuple[str, str]:
    name, text = name.strip(), text.replace("\r\n", "\n").strip()
    if not name:
        raise ValueError("Die Stilvorlage braucht einen Namen")
    if not text:
        raise ValueError("Die Stilvorlage braucht Text")
    if len(text) > STYLE_MAX_CHARS:
        raise ValueError(f"Höchstens {STYLE_MAX_CHARS:,} Zeichen je Stilvorlage (jetzt {len(text):,})".replace(",", "."))
    return name, text


def _row(r: sqlite3.Row) -> dict[str, Any]:
    return {"id": r["id"], "name": r["name"], "note": r["note"], "text": r["text"], "chars": len(r["text"]),
            "chapter_ordinal": r["chapter_ordinal"], "paragraph": r["paragraph"], "updated_at": r["updated_at"]}


def listing(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [_row(r) for r in conn.execute("SELECT * FROM style_template ORDER BY name COLLATE NOCASE, id")]


def get_many(conn: sqlite3.Connection, ids: list[int]) -> list[dict[str, Any]]:
    """Vorlagen in der gewählten Reihenfolge; nicht (mehr) vorhandene fallen weg."""
    found = {r["id"]: _row(r) for r in conn.execute(
        f"SELECT * FROM style_template WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else {}
    return [found[i] for i in dict.fromkeys(ids) if i in found]


def create(conn: sqlite3.Connection, name: str, text: str, note: str = "", chapter_ordinal: int | None = None,
           paragraph: int | None = None) -> int:
    name, text = _clean(name, text)
    cur = conn.execute("INSERT INTO style_template (name, note, text, chapter_ordinal, paragraph) VALUES (?, ?, ?, ?, ?)",
                       (name, note.strip(), text, chapter_ordinal, paragraph))
    conn.commit()
    return cur.lastrowid


def update(conn: sqlite3.Connection, style_id: int, name: str, text: str, note: str = "") -> None:
    name, text = _clean(name, text)
    cur = conn.execute(f"UPDATE style_template SET name = ?, note = ?, text = ?, updated_at = {_NOW} WHERE id = ?",
                       (name, note.strip(), text, style_id))
    conn.commit()
    if not cur.rowcount:
        raise NotFound(f"style {style_id}")


def delete(conn: sqlite3.Connection, style_id: int) -> None:
    cur = conn.execute("DELETE FROM style_template WHERE id = ?", (style_id,))
    conn.commit()
    if not cur.rowcount:
        raise NotFound(f"style {style_id}")


def passage(conn: sqlite3.Connection, ordinal: int, paragraph: int, max_chars: int = STYLE_MAX_CHARS) -> dict[str, Any]:
    """Absätze ab paragraph bis höchstens max_chars, an Absatzgrenzen: Vorschlag für eine neue Vorlage aus einem
    Treffer der Passagensuche. Ein einzelner überlanger Absatz wird am letzten Satzende vor der Grenze gekürzt."""
    row = conn.execute("SELECT title, text FROM chapter WHERE ordinal = ?", (ordinal,)).fetchone()
    if row is None:
        raise NotFound(f"chapter {ordinal}")
    paragraphs = chapter_paragraphs(row["text"])
    if not 1 <= paragraph <= len(paragraphs):
        raise NotFound(f"paragraph {paragraph}")
    kept, used = [], 0
    for p in paragraphs[paragraph - 1:]:
        if used + len(p) > max_chars:
            break
        kept.append(p)
        used += len(p) + 1
    if not kept:
        first = paragraphs[paragraph - 1][:max_chars]
        end = max(first.rfind(". "), first.rfind("! "), first.rfind("? "))
        kept = [first[:end + 1] if end > 0 else first]
    return {"chapter_ordinal": ordinal, "chapter_title": row["title"], "paragraph": paragraph,
            "paragraphs": len(kept), "text": "\n".join(kept)}


def copied_phrases(draft: str, templates: list[dict[str, Any]], size: int = 8) -> list[str]:
    """Stellen, an denen der Entwurf mindestens size Wörter am Stück wörtlich aus einer Stilvorlage übernimmt (das soll
    er nicht). Überlappende Treffer werden zu einer Stelle zusammengefasst."""
    def norm(w: str) -> str:
        return w.casefold().strip(".,;:!?„“\"'»«‚‘-–…")
    words = draft.split()
    keys = [tuple(norm(w) for w in words[i:i + size]) for i in range(len(words) - size + 1)]
    source: set[tuple[str, ...]] = set()
    for t in templates:
        tw = [norm(w) for w in t["text"].split()]
        source |= {tuple(tw[i:i + size]) for i in range(len(tw) - size + 1)}
    covered = [False] * len(words)
    for i, key in enumerate(keys):
        if key in source:
            covered[i:i + size] = [True] * size
    runs, start = [], None
    for i, c in enumerate([*covered, False]):
        if c and start is None:
            start = i
        elif not c and start is not None:
            runs.append(" ".join(words[start:i]))
            start = None
    return runs
