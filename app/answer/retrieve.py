"""Stellen zu einer Frage finden, ohne Sprachmodell.

Vorgehen:
1. Die Wörter der Frage ohne Frage- und Füllwörter, deutsch gestemmt (wie der Volltextindex, app/search/text.py).
2. Kommt eine bekannte Figur in der Frage vor (Eigenname oder Alias aus der Story-Bibel), werden auch ihre anderen
   Eigennamen gesucht: „Ilka“ findet dann auch Stellen mit „Brenner“.
3. Volltextsuche mit ODER: Ein Absatz muss nicht alle Wörter enthalten. Absätze mit mehr verschiedenen Wörtern der
   Frage kommen zuerst, bei Gleichstand entscheidet die Rangfolge des Index (bm25).
   Ist die Bedeutungssuche eingerichtet (app/search/vectors.py), liefert sie eine zweite Rangliste: Absätze, deren
   Stücke der Frage dem Sinn nach ähneln, auch ohne gemeinsames Wort („las den Brief“ zu „liest“). Beide Listen
   werden mit Reciprocal Rank Fusion zusammengeführt (Rang r zählt 1/(60 + r) je Liste). Je Absatz wird vermerkt,
   welche Suche ihn gefunden hat.
4. Zu jedem Treffer der Absatz davor und danach als Zusammenhang. Benachbarte Ausschnitte desselben Kapitels werden
   zusammengelegt. Ausgegeben wird in Buchreihenfolge, nummeriert ab 1, bis die Obergrenze an Zeichen erreicht ist.

Optional nur bis Kapitel N (Stand der Geschichte bis dahin).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.bible.quotes import name_key
from app.search.passages import QueryError, chapter_paragraphs
from app.search.text import stem_text, words
from app.search.vectors import Semantic

MAX_HITS = 12            # Trefferabsätze, jeder mit Zusammenhang
CONTEXT = 1              # Absätze davor und danach
MAX_CONTEXT_CHARS = 24_000  # grob 6.000 Tokens Manuskripttext; lässt im Kontext von strata Platz für Denken und Antwort
MAX_CANDIDATES = 300     # Textstücke aus dem Index
RRF_K = 60               # übliche Konstante der Reciprocal Rank Fusion
SEMANTIC_TOP = 40        # ähnlichste Stücke aus der Bedeutungssuche
SEMANTIC_MIN = 0.45      # Mindestähnlichkeit (bge-m3): Fremdes lag am Beispielroman bei ≤ 0,38, Passendes ab 0,53
WORDS, MEANING = "wort", "bedeutung"

# Frage- und Füllwörter, die als Suchwort nichts taugen (klein geschrieben, ungestemmt)
STOPWORDS = frozenset("""
    wer wem wen wessen was wann wo wohin woher wie warum weshalb wieso welche welcher welches welchen welchem
    wozu womit wodurch worüber worauf wovon wofür
    der die das den dem des ein eine einer eines einem einen kein keine keinen keinem keiner
    und oder aber doch denn sondern als wie ob dass weil wenn falls
    ich du er sie es wir ihr mich dich sich uns euch ihm ihn ihnen mir dir
    mein dein sein ihr unser euer meine deine seine ihre unsere eure seinen ihren seinem ihrem seiner ihrer
    ist sind war waren wird werden wurde wurden worden sein gewesen hat haben hatte hatten habe hast
    kann können konnte konnten muss müssen musste soll sollen sollte will wollen wollte darf
    gibt gab gibt's es's
    in im an am auf aus bei mit nach von vom zu zum zur für über unter vor hinter neben zwischen durch gegen ohne um
    bis seit
    nicht nie noch schon auch nur sehr mehr viel viele etwas alles alle jemand niemand man
    hier dort da dann damals jetzt immer wieder eigentlich überhaupt genau
    tun tut tat getan macht machen machte gemacht
    eigentlich denn mal so
    kapitel kap passiert geschieht
""".split())


@dataclass
class Passage:
    n: int
    chapter_id: int
    chapter_ordinal: int
    chapter_title: str
    par_start: int
    par_end: int
    paragraphs: list[str]
    hit_paragraphs: list[int] = field(default_factory=list)
    hit_sources: dict[int, list[str]] = field(default_factory=dict)  # Absatz -> gefunden über Wort/Bedeutung

    def header(self) -> str:
        span = f"Absatz {self.par_start}" if self.par_start == self.par_end else f"Absätze {self.par_start}–{self.par_end}"
        return f"[{self.n}] Kapitel {self.chapter_ordinal} „{self.chapter_title}“, {span}"

    def as_dict(self) -> dict[str, Any]:
        return {"n": self.n, "chapter_id": self.chapter_id, "chapter_ordinal": self.chapter_ordinal,
                "chapter_title": self.chapter_title, "par_start": self.par_start, "par_end": self.par_end,
                "paragraphs": self.paragraphs, "hit_paragraphs": self.hit_paragraphs,
                "hit_sources": {str(n): src for n, src in self.hit_sources.items()}}


@dataclass
class Retrieval:
    terms: list[str]                 # gestemmte Suchwörter
    figure_ids: list[int]            # in der Frage erkannte Figuren
    passages: list[Passage]
    truncated: bool = False          # weitere Treffer passten nicht mehr ins Budget
    semantic: bool = False           # Bedeutungssuche hat mitgewirkt


def _ngrams(tokens: list[str], longest: int = 3) -> set[str]:
    keys = set()
    for size in range(1, longest + 1):
        for i in range(len(tokens) - size + 1):
            keys.add(name_key(" ".join(tokens[i:i + size])))
    keys.discard("")
    return keys


def mentioned_figures(conn: sqlite3.Connection, question: str) -> list[int]:
    """Figuren (nicht verworfen), deren Eigenname oder kapitelübergreifender Alias in der Frage vorkommt.
    Bezeichnungen wie „der Händler“ gelten nur je Kapitel und werden hier nicht erkannt."""
    keys = _ngrams(question.split())
    if not keys:
        return []
    marks = ",".join("?" * len(keys))
    rows = conn.execute(
        f"SELECT DISTINCT a.figure_id FROM figure_alias a JOIN figure f ON f.id = a.figure_id "
        f"WHERE a.chapter_id IS NULL AND f.status != 'rejected' AND a.alias_key IN ({marks}) ORDER BY a.figure_id",
        sorted(keys)).fetchall()
    return [r[0] for r in rows]


def _figure_terms(conn: sqlite3.Connection, figure_ids: list[int]) -> list[str]:
    if not figure_ids:
        return []
    marks = ",".join("?" * len(figure_ids))
    names = [r[0] for r in conn.execute(
        f"SELECT name FROM figure WHERE id IN ({marks}) UNION "
        f"SELECT alias FROM figure_alias WHERE chapter_id IS NULL AND figure_id IN ({marks})",
        figure_ids + figure_ids)]
    return [w for name in names for w in words(name) if w not in STOPWORDS and len(w) > 1]


def query_terms(conn: sqlite3.Connection, question: str) -> tuple[list[str], list[int]]:
    figure_ids = mentioned_figures(conn, question)
    raw = [w for w in words(question) if w not in STOPWORDS and len(w) > 1]
    raw += _figure_terms(conn, figure_ids)
    terms: list[str] = []
    for w in raw:
        s = stem_text(w)
        if s and s not in terms:
            terms.append(s)
    if not terms:
        raise QueryError("Die Frage enthält kein Wort, nach dem sich suchen lässt")
    return terms, figure_ids


def _word_ranking(conn: sqlite3.Connection, terms: list[str], until: int | None,
                  chapter: Callable[[int], dict[str, Any]]) -> list[tuple[int, int]]:
    """Absätze aus dem Volltextindex, mit mehr verschiedenen Wörtern der Frage zuerst."""
    expression = " OR ".join(f'"{t}"' for t in terms)  # Stämme bestehen nur aus Wortzeichen
    params: list[Any] = [expression]
    limit_chapter = ""
    if until is not None:
        limit_chapter = "AND c.ordinal <= ?"
        params.append(until)
    params.append(MAX_CANDIDATES)
    candidates = conn.execute(
        "SELECT k.chapter_id, k.par_start, k.par_end, bm25(chunk_fts) AS rank "
        "FROM chunk_fts JOIN chunk k ON k.id = chunk_fts.rowid JOIN chapter c ON c.id = k.chapter_id "
        f"WHERE chunk_fts MATCH ? AND k.kind = 'story' {limit_chapter} ORDER BY rank LIMIT ?", params).fetchall()
    term_set = set(terms)
    scored: dict[tuple[int, int], tuple[int, float]] = {}
    for c in candidates:
        cid = c["chapter_id"]
        paragraphs = chapter(cid)["paragraphs"]
        for n in range(c["par_start"], min(c["par_end"], len(paragraphs)) + 1):
            if (cid, n) in scored:
                continue
            found = term_set & set(stem_text(paragraphs[n - 1]).split())
            if found:
                scored[(cid, n)] = (len(found), c["rank"])
    return sorted(scored, key=lambda k: (-scored[k][0], scored[k][1], chapter(k[0])["ordinal"], k[1]))


def retrieve(conn: sqlite3.Connection, question: str, *, until: int | None = None,
             semantic: Semantic | None = None) -> Retrieval:
    """semantic: Bedeutungssuche, wenn eingerichtet; ohne sie nur die Wortsuche."""
    chapters: dict[int, dict[str, Any]] = {}

    def chapter(cid: int) -> dict[str, Any]:
        if cid not in chapters:
            row = conn.execute("SELECT ordinal, title, text FROM chapter WHERE id = ?", (cid,)).fetchone()
            chapters[cid] = {"ordinal": row["ordinal"], "title": row["title"],
                             "paragraphs": chapter_paragraphs(row["text"])}
        return chapters[cid]

    try:
        terms, figure_ids = query_terms(conn, question)
    except QueryError:
        if semantic is None or not semantic.index.available(conn):
            raise
        terms, figure_ids = [], mentioned_figures(conn, question)

    lists: dict[str, list[tuple[int, int]]] = {}
    if terms:
        lists[WORDS] = _word_ranking(conn, terms, until, chapter)
    if semantic is not None:
        lists[MEANING] = [(c, n) for c, n, _ in
                          semantic.rank(conn, question, until=until, top=SEMANTIC_TOP, min_score=SEMANTIC_MIN)]
    fused: dict[tuple[int, int], float] = {}
    sources: dict[tuple[int, int], list[str]] = {}
    for name, ranking in lists.items():
        for rank, key in enumerate(ranking, start=1):
            fused[key] = fused.get(key, 0.0) + 1.0 / (RRF_K + rank)
            sources.setdefault(key, []).append(name)
    ranked = sorted(fused, key=lambda k: (-fused[k], chapter(k[0])["ordinal"], k[1]))
    for cid, _ in ranked:
        chapter(cid)

    # Treffer mit Zusammenhang sammeln, solange das Budget reicht
    spans: dict[int, list[list[int]]] = {}   # chapter_id -> [[start, end, hit...]]
    hits: dict[int, set[int]] = {}
    used = 0
    taken = 0
    truncated = False

    def span_chars(cid: int, start: int, end: int) -> int:
        return sum(len(p) for p in chapters[cid]["paragraphs"][start - 1:end])

    def covered(cid: int) -> set[int]:
        return {n for s, e in spans.get(cid, []) for n in range(s, e + 1)}

    for cid, n in ranked:
        if taken >= MAX_HITS:
            truncated = True
            break
        last = len(chapters[cid]["paragraphs"])
        start, end = max(1, n - CONTEXT), min(last, n + CONTEXT)
        new = set(range(start, end + 1)) - covered(cid)
        cost = sum(len(chapters[cid]["paragraphs"][m - 1]) for m in new)
        if used + cost > MAX_CONTEXT_CHARS:
            truncated = True
            if taken:
                continue  # ein kürzerer späterer Treffer passt vielleicht noch
            # Ein einzelner überlanger Treffer: nur der Absatz selbst
            start = end = n
            cost = span_chars(cid, n, n)
        spans.setdefault(cid, []).append([start, end])
        hits.setdefault(cid, set()).add(n)
        used += cost
        taken += 1

    passages: list[Passage] = []
    for cid in sorted(spans, key=lambda c: chapters[c]["ordinal"]):
        merged: list[list[int]] = []
        for s, e in sorted(spans[cid]):
            if merged and s <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        ch = chapters[cid]
        for s, e in merged:
            passages.append(Passage(n=0, chapter_id=cid, chapter_ordinal=ch["ordinal"], chapter_title=ch["title"],
                                    par_start=s, par_end=e, paragraphs=ch["paragraphs"][s - 1:e],
                                    hit_paragraphs=sorted(m for m in hits[cid] if s <= m <= e),
                                    hit_sources={m: sources[(cid, m)] for m in hits[cid] if s <= m <= e}))
    for i, p in enumerate(passages, start=1):
        p.n = i
    return Retrieval(terms=terms, figure_ids=figure_ids, passages=passages, truncated=truncated,
                     semantic=bool(lists.get(MEANING)))
