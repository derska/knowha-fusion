"""Passagensuche ohne Sprachmodell: Trefferliste aus dem Volltextindex (Ticket KH-103).

Ein Treffer ist ein Absatz mit Fundstelle (Kapitel, Szene, Absatz) und den Stellen, die hervorgehoben werden.

Modi:
- "words": alle Wörter im selben Absatz, in jeder Wortform (deutscher Stamm). Ein `*` am Wortende sucht nach
  Wortanfang („Leucht*“).
- "exact": genauer Wortlaut. Groß-/Kleinschreibung, Leerraum und die Typografie von Anführungszeichen und Strichen
  zählen nicht (Idee aus duke-knowha, Zitatabgleich in backend/app/llm/load.py).

Der Volltextindex über die Story-Stücke liefert die Kandidaten; geprüft und hervorgehoben wird am Absatz selbst,
den der gespeicherte Kapiteltext liefert. Absätze aus der Überlappung zweier Stücke erscheinen nur einmal.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

from app.search.text import stem_text

MODES = ("words", "exact")
SORTS = ("relevance", "book")
MAX_LIMIT = 500
# Obergrenze der Kandidaten aus dem Index; reicht für jedes Manuskript, schützt vor sehr häufigen Wörtern
MAX_CANDIDATES = 5000

_WORD = re.compile(r"\w+")
# 1:1-Ersetzungen, damit Positionen im Originaltext gültig bleiben
_TYPOGRAPHY = str.maketrans({
    "„": '"', "“": '"', "”": '"', "«": '"', "»": '"', "‚": "'", "‘": "'", "’": "'", "´": "'", "`": "'",
    "–": "-", "—": "-", "‑": "-", " ": " ",
})


class QueryError(ValueError):
    """Suchanfrage ohne verwertbares Wort."""


@dataclass(frozen=True)
class _Term:
    stem: str
    prefix: bool

    def matches(self, word_stem: str) -> bool:
        return word_stem.startswith(self.stem) if self.prefix else word_stem == self.stem


def _terms(query: str) -> list[_Term]:
    terms: list[_Term] = []
    for m in re.finditer(r"(\w+)(\*?)", query):
        prefix = bool(m.group(2))
        # Wortanfang: am Absatz wird gegen das Wort selbst geprüft, nicht gegen seinen Stamm. Gestemmt wäre
        # „Häuse*“ schon „haus“ und fände auch „Haus“.
        stem = m.group(1).casefold() if prefix else stem_text(m.group(1))
        if stem and _Term(stem, prefix) not in terms:
            terms.append(_Term(stem, prefix))
    if not terms:
        raise QueryError("Suchanfrage enthält kein Wort")
    return terms


def _phrase_regex(query: str) -> re.Pattern[str]:
    parts = query.translate(_TYPOGRAPHY).split()
    if not parts or not _WORD.search(query):
        raise QueryError("Suchanfrage enthält kein Wort")
    return re.compile(r"\s+".join(re.escape(p) for p in parts), re.IGNORECASE)


def _fts_expression(query: str, mode: str) -> str:
    """FTS5-Ausdruck aus der Anfrage. Stämme bestehen nur aus Wortzeichen, das Quoten ist daher sicher."""
    if mode == "exact":
        stems = stem_text(query).split()
        if not stems:
            raise QueryError("Suchanfrage enthält kein Wort")
        return '"' + " ".join(stems) + '"'
    parts = []
    for t in _terms(query):
        # Der Index enthält Stämme: Für den Wortanfang dessen Stamm nehmen („häuse“ → „haus“*). Das liefert eher zu
        # viele Kandidaten; die genaue Prüfung am Absatz sortiert sie aus.
        parts.append(f'"{stem_text(t.stem) or t.stem}"*' if t.prefix else f'"{t.stem}"')
    return " ".join(parts)


def _word_marks(paragraph: str, terms: list[_Term]) -> list[tuple[int, int]] | None:
    """Stellen der gesuchten Wörter; None, wenn nicht alle Wörter im Absatz vorkommen."""
    marks: list[tuple[int, int]] = []
    found: set[_Term] = set()
    for m in _WORD.finditer(paragraph):
        word = m.group()
        word_stem = stem_text(word)
        hit = [t for t in terms if t.matches(word.casefold() if t.prefix else word_stem)]
        if hit:
            found.update(hit)
            marks.append((m.start(), m.end()))
    return marks if len(found) == len(terms) else None


def _phrase_marks(paragraph: str, pattern: re.Pattern[str]) -> list[tuple[int, int]] | None:
    marks = [(m.start(), m.end()) for m in pattern.finditer(paragraph.translate(_TYPOGRAPHY))]
    return marks or None


def chapter_paragraphs(chapter_text: str) -> list[str]:
    """Absätze eines gespeicherten Kapitels, Nummer n = Index n-1. Erste Zeile ist der Titel (app/importer/parse.py)."""
    return [line for line in chapter_text.split("\n")[1:] if line.strip()]


def search_passages(
    conn: sqlite3.Connection, query: str, *, mode: str = "words", sort: str = "relevance", limit: int = 100,
) -> dict:
    if mode not in MODES:
        raise QueryError(f"Unbekannter Modus: {mode}")
    if sort not in SORTS:
        raise QueryError(f"Unbekannte Sortierung: {sort}")
    limit = max(1, min(limit, MAX_LIMIT))

    expression = _fts_expression(query, mode)
    if mode == "exact":
        pattern = _phrase_regex(query)
        marks_of = lambda p: _phrase_marks(p, pattern)  # noqa: E731
    else:
        terms = _terms(query)
        marks_of = lambda p: _word_marks(p, terms)  # noqa: E731

    candidates = conn.execute(
        "SELECT k.chapter_id, k.par_start, k.par_end, bm25(chunk_fts) AS rank "
        "FROM chunk_fts JOIN chunk k ON k.id = chunk_fts.rowid "
        "WHERE chunk_fts MATCH ? AND k.kind = 'story' ORDER BY rank LIMIT ?",
        (expression, MAX_CANDIDATES)).fetchall()

    chapter_ids = sorted({c["chapter_id"] for c in candidates})
    chapters: dict[int, dict] = {}
    scenes: dict[int, list[tuple[int, int, int]]] = {}
    if chapter_ids:
        placeholders = ",".join("?" * len(chapter_ids))
        for row in conn.execute(f"SELECT id, ordinal, title, text FROM chapter WHERE id IN ({placeholders})", chapter_ids):
            chapters[row["id"]] = {"ordinal": row["ordinal"], "title": row["title"],
                                   "paragraphs": chapter_paragraphs(row["text"])}
        for row in conn.execute(
                f"SELECT chapter_id, ordinal, par_start, par_end FROM scene WHERE chapter_id IN ({placeholders})",
                chapter_ids):
            scenes.setdefault(row["chapter_id"], []).append((row["par_start"], row["par_end"], row["ordinal"]))

    def scene_of(chapter_id: int, paragraph: int) -> int | None:
        return next((o for start, end, o in scenes.get(chapter_id, []) if start <= paragraph <= end), None)

    hits: list[dict] = []
    seen: set[tuple[int, int]] = set()
    for c in candidates:
        chapter = chapters[c["chapter_id"]]
        for n in range(c["par_start"], c["par_end"] + 1):
            key = (c["chapter_id"], n)
            if key in seen or n > len(chapter["paragraphs"]):
                continue
            seen.add(key)
            text = chapter["paragraphs"][n - 1]
            marks = marks_of(text)
            if marks is None:
                continue
            hits.append({
                "chapter_ordinal": chapter["ordinal"], "chapter_title": chapter["title"],
                "scene": scene_of(c["chapter_id"], n), "paragraph": n,
                "text": text, "marks": [list(m) for m in marks],
                "_rank": c["rank"],
            })

    if sort == "book":
        hits.sort(key=lambda h: (h["chapter_ordinal"], h["paragraph"]))
    else:
        hits.sort(key=lambda h: (h["_rank"], -len(h["marks"]), h["chapter_ordinal"], h["paragraph"]))
    for h in hits:
        del h["_rank"]
    return {"query": query, "mode": mode, "sort": sort, "total": len(hits), "hits": hits[:limit]}
