"""Szenen in suchbare Stücke zerlegen: story (Absätze) und fact (wenige Sätze).

Idee übernommen aus chroma-knowha (import_files_in_db_dual.py: split_story_structural, build_fact_chunks,
split_sentences), umgebaut:
- Stücke überschreiten nie eine Szenengrenze und tragen ihre Absatznummern (par_start, par_end, ab 1 im Kapitel).
- Längen in Zeichen statt geschätzten Tokens.
- Satz-Split mit Abkürzungsliste und Ordnungszahlen („Dr.“, „z. B.“, „3. Oktober“).
- Nur eine Überlappung (story: der letzte Absatz, wenn er kurz ist; fact: ein Satz), statt doppelter Überlappung.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

STORY_MAX_CHARS = 1500
STORY_OVERLAP_MAX_CHARS = 400  # der letzte Absatz wird ins nächste Stück übernommen, wenn er nicht länger ist
FACT_WINDOW_SENTENCES = 2
FACT_MAX_CHARS = 450

ABBREVIATIONS = {
    "dr", "prof", "hr", "fr", "frl", "st", "nr", "bzw", "usw", "ca", "vgl", "evtl", "ggf", "inkl", "bspw", "sog",
    "z", "b", "d", "h", "u", "a", "o", "ä", "s", "v", "chr", "jh", "mio", "mrd", "str", "tel", "abs", "kap",
}
# Satzende: . ! ? … mit optional schließenden Anführungszeichen, dann Leerraum und ein möglicher Satzanfang
_BOUNDARY = re.compile(r"[.!?…]+[\"“”»«'’)]*\s+(?=[\"„“‚‘»«(]?[A-ZÄÖÜ0-9])")
_LAST_WORD = re.compile(r"(\w+)\W*$")


@dataclass(frozen=True)
class Piece:
    kind: str  # "story" | "fact"
    text: str
    par_start: int
    par_end: int


def split_sentences(paragraph: str) -> list[str]:
    sentences: list[str] = []
    start = 0
    for m in _BOUNDARY.finditer(paragraph):
        candidate = paragraph[start:m.start()]
        punct = paragraph[m.start():m.end()].strip()
        if punct.startswith(".") and not punct.startswith(".."):
            word = _LAST_WORD.search(candidate)
            if word and (word.group(1).casefold() in ABBREVIATIONS or word.group(1).isdigit()):
                continue
        sentences.append(paragraph[start:m.end()].strip())
        start = m.end()
    rest = paragraph[start:].strip()
    if rest:
        sentences.append(rest)
    return sentences


def _split_long(paragraph: str, max_chars: int) -> list[str]:
    """Zu langen Absatz an Satzgrenzen teilen; ein einzelner überlanger Satz bleibt ganz."""
    parts: list[str] = []
    current = ""
    for sentence in split_sentences(paragraph):
        if current and len(current) + 1 + len(sentence) > max_chars:
            parts.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        parts.append(current)
    return parts


def story_pieces(scene: list[str], first_par: int) -> list[Piece]:
    """Absätze einer Szene zu Stücken bis STORY_MAX_CHARS bündeln. first_par: Nummer des ersten Absatzes."""
    units: list[tuple[int, str]] = []
    for offset, paragraph in enumerate(scene):
        for part in _split_long(paragraph, STORY_MAX_CHARS) if len(paragraph) > STORY_MAX_CHARS else [paragraph]:
            units.append((first_par + offset, part))

    pieces: list[Piece] = []
    current: list[tuple[int, str]] = []
    for unit in units:
        size = sum(len(t) + 1 for _, t in current)
        if current and size + len(unit[1]) > STORY_MAX_CHARS:
            pieces.append(_story(current))
            last = current[-1]
            current = [last] if len(last[1]) <= STORY_OVERLAP_MAX_CHARS else []
            if current and sum(len(t) + 1 for _, t in current) + len(unit[1]) > STORY_MAX_CHARS:
                current = []
        current.append(unit)
    if current:
        pieces.append(_story(current))
    return pieces


def _story(units: list[tuple[int, str]]) -> Piece:
    return Piece("story", "\n".join(t for _, t in units), units[0][0], units[-1][0])


def fact_pieces(scene: list[str], first_par: int) -> list[Piece]:
    """Fenster aus FACT_WINDOW_SENTENCES Sätzen mit einem Satz Überlappung, innerhalb der Szene."""
    sentences = [(first_par + offset, s) for offset, p in enumerate(scene) for s in split_sentences(p)]
    if not sentences:
        return []
    step = max(1, FACT_WINDOW_SENTENCES - 1)
    pieces: list[Piece] = []
    seen: set[str] = set()
    for i in range(0, max(1, len(sentences) - FACT_WINDOW_SENTENCES + 1), step):
        window = sentences[i:i + FACT_WINDOW_SENTENCES]
        text = " ".join(s for _, s in window)
        if len(text) > FACT_MAX_CHARS and len(window) > 1:
            candidates = [[w] for w in window]  # zu lang: Sätze einzeln
        else:
            candidates = [window]
        for cand in candidates:
            t = " ".join(s for _, s in cand)
            if t not in seen:
                seen.add(t)
                pieces.append(Piece("fact", t, cand[0][0], cand[-1][0]))
    return pieces


def chapter_pieces(scenes: list[list[str]]) -> list[tuple[int, Piece]]:
    """Alle Stücke eines Kapitels als (Szenen-Index ab 0, Stück)."""
    out: list[tuple[int, Piece]] = []
    first_par = 1
    for index, scene in enumerate(scenes):
        out += [(index, p) for p in story_pieces(scene, first_par)]
        out += [(index, p) for p in fact_pieces(scene, first_par)]
        first_par += len(scene)
    return out
