"""Geparsten Export in die Datenbank übernehmen, nur geänderte Kapitel neu aufbauen (Ticket KH-004).

Zuordnung der Kapitel des Exports zu den gespeicherten, in Reihenfolge:
1. gleicher Inhalts-Hash → unverändert (Titel und Text gleich; nur die Position wird nachgeführt)
2. sonst gleicher Titel → geändert: Kapitel behält seine ID, Szenen und Stücke werden neu angelegt
3. sonst → neu
Gespeicherte Kapitel ohne Gegenstück im Export werden samt Szenen und Stücken entfernt.
Alles in einer Transaktion: Scheitert der Import, bleibt der alte Stand.
Probelauf (dry_run): derselbe Ablauf, am Ende zurückgerollt. Die Übersicht zeigt also genau, was ein echter Import
täte, ohne etwas zu ändern. Ein Export ohne erkanntes Kapitel wird abgelehnt, bevor etwas geschrieben wird.

Die ID eines geänderten Kapitels bleibt, damit spätere Daten (Zusammenfassung, Fakten) am Kapitel hängen bleiben
und als „prüfen“ markiert werden können, statt zu verschwinden.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from app.importer.chunking import chapter_pieces
from app.importer.parse import PARSER_VERSION, ParsedChapter, ParseResult, decode_export, parse_text
from app.search.text import stem_text


@dataclass
class ImportSummary:
    file_name: str
    encoding: str
    new: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    titles: list[str] = field(default_factory=list)  # alle Kapitel in Reihenfolge des Exports
    warnings: list[str] = field(default_factory=list)
    dry_run: bool = False


class NoChaptersError(ValueError):
    """Im Export wurde kein Kapitel erkannt; es wird nichts geändert."""


@contextmanager
def _transaction(conn: sqlite3.Connection, dry_run: bool) -> Iterator[None]:
    """Eine Transaktion; beim Probelauf und bei Fehlern zurückgerollt."""
    try:
        yield
    except BaseException:
        conn.rollback()
        raise
    if dry_run:
        conn.rollback()
    else:
        conn.commit()


def import_file(conn: sqlite3.Connection, path: Path, *, dry_run: bool = False) -> ImportSummary:
    return import_bytes(conn, path.read_bytes(), file_name=path.name, dry_run=dry_run)


def import_bytes(conn: sqlite3.Connection, raw: bytes, *, file_name: str, dry_run: bool = False) -> ImportSummary:
    text, encoding = decode_export(raw)
    summary = import_text(conn, text, file_name=file_name, file_sha256=hashlib.sha256(raw).hexdigest(),
                          dry_run=dry_run)
    summary.encoding = encoding
    return summary


def import_text(
    conn: sqlite3.Connection, text: str, *, file_name: str, file_sha256: str, dry_run: bool = False,
) -> ImportSummary:
    parsed: ParseResult = parse_text(text)
    if not parsed.chapters:
        raise NoChaptersError("Im Export wurde kein Kapitel erkannt. Ist es der Textexport aus Papyrus?")
    summary = ImportSummary(file_name=file_name, encoding="utf-8", warnings=list(parsed.warnings),
                            titles=[c.title for c in parsed.chapters], dry_run=dry_run)
    with _transaction(conn, dry_run):
        stored = [dict(r) for r in conn.execute("SELECT id, title, content_hash FROM chapter ORDER BY ordinal, id")]
        used: set[int] = set()

        def take(match) -> dict | None:
            for row in stored:
                if row["id"] not in used and match(row):
                    used.add(row["id"])
                    return row
            return None

        plan: list[tuple[int, ParsedChapter, dict | None, str]] = []
        for ordinal, chapter in enumerate(parsed.chapters, start=1):
            row = take(lambda r: r["content_hash"] == chapter.content_hash)
            if row:
                plan.append((ordinal, chapter, row, "unchanged"))
        for ordinal, chapter in enumerate(parsed.chapters, start=1):
            if any(p[0] == ordinal for p in plan):
                continue
            row = take(lambda r: r["title"] == chapter.title)
            plan.append((ordinal, chapter, row, "changed" if row else "new"))
        plan.sort(key=lambda p: p[0])

        for row in stored:
            if row["id"] not in used:
                conn.execute("DELETE FROM chapter WHERE id = ?", (row["id"],))
                summary.removed.append(row["title"])
        if summary.removed:
            # Belege der entfernten Kapitel sind mitgelöscht; Vorschläge der Story-Bibel ohne Beleg fallen weg
            from app.bible.store import cleanup
            cleanup(conn)

        for ordinal, chapter, row, state in plan:
            if state == "unchanged":
                conn.execute("UPDATE chapter SET ordinal = ? WHERE id = ?", (ordinal, row["id"]))
                summary.unchanged.append(chapter.title)
                continue
            if state == "changed":
                chapter_id = row["id"]
                conn.execute("DELETE FROM scene WHERE chapter_id = ?", (chapter_id,))
                conn.execute("DELETE FROM chunk WHERE chapter_id = ?", (chapter_id,))
                conn.execute(
                    "UPDATE chapter SET ordinal = ?, title = ?, content_hash = ?, text = ?, word_count = ?, "
                    "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
                    (ordinal, chapter.title, chapter.content_hash, chapter.text, chapter.word_count, chapter_id))
                summary.changed.append(chapter.title)
            else:
                chapter_id = conn.execute(
                    "INSERT INTO chapter (ordinal, title, content_hash, text, word_count) VALUES (?, ?, ?, ?, ?)",
                    (ordinal, chapter.title, chapter.content_hash, chapter.text, chapter.word_count)).lastrowid
                summary.new.append(chapter.title)
            _write_scenes_and_chunks(conn, chapter_id, chapter)

        conn.execute(
            "INSERT INTO import_run (file_name, file_sha256, parser_version, chapters_new, chapters_changed, "
            "chapters_unchanged, chapters_removed) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (file_name, file_sha256, PARSER_VERSION, len(summary.new), len(summary.changed), len(summary.unchanged),
             len(summary.removed)))
    return summary


def _write_scenes_and_chunks(conn: sqlite3.Connection, chapter_id: int, chapter: ParsedChapter) -> None:
    scene_ids: list[int] = []
    first = 1
    for ordinal, scene in enumerate(chapter.scenes, start=1):
        scene_ids.append(conn.execute(
            "INSERT INTO scene (chapter_id, ordinal, par_start, par_end) VALUES (?, ?, ?, ?)",
            (chapter_id, ordinal, first, first + len(scene) - 1)).lastrowid)
        first += len(scene)
    counters = {"story": 0, "fact": 0}
    for scene_index, piece in chapter_pieces(chapter.scenes):
        counters[piece.kind] += 1
        conn.execute(
            "INSERT INTO chunk (chapter_id, scene_id, kind, ordinal, text, text_stemmed, par_start, par_end) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (chapter_id, scene_ids[scene_index], piece.kind, counters[piece.kind], piece.text, stem_text(piece.text),
             piece.par_start, piece.par_end))


def format_summary(s: ImportSummary) -> str:
    lines = [
        f"{'Probelauf, nichts geändert: ' if s.dry_run else ''}Import {s.file_name} ({s.encoding})",
        f"Kapitel: {len(s.titles)} erkannt · neu {len(s.new)} · geändert {len(s.changed)} · "
        f"unverändert {len(s.unchanged)} · entfernt {len(s.removed)}",
        "",
        "Erkannte Kapitel (bitte mit Papyrus abgleichen):",
        *(f"  {n:3d}  {t}" for n, t in enumerate(s.titles, start=1)),
    ]
    if s.removed:
        lines += ["", "Entfernt:", *(f"       {t}" for t in s.removed)]
    if s.warnings:
        lines += ["", "Warnungen:", *(f"  - {w}" for w in s.warnings)]
    return "\n".join(lines)
