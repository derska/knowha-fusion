"""Textexport aus Papyrus in Kapitel, Szenen und Absätze zerlegen.

Regeln (festgelegt vom Autor, Neufassung 2026-12-12 nach Tests mit dem echten Export):
- Kapitelanfang: mehr als zwei Leerzeilen (oder der Textanfang), dann eine Zeile mit weniger als 10 Wörtern,
  dann mindestens eine Leerzeile, dann Text. Der Text darf auch mit wörtlicher Rede beginnen. Die Zeile ist der Titel.
- Szenenwechsel: eine Zeile nur aus Trennzeichen * - _ = ~ # •, mindestens drei (Leerzeichen dazwischen erlaubt,
  z. B. „***“ oder „* * *“).
- Absatz: jede Textzeile. Leerzeilen trennen nur, sie beginnen keine Szene.
Zeilen nur aus Leerraum zählen als Leerzeilen. Text vor dem ersten Kapitel wird nicht übernommen (Warnung).
Der Text wird nur gelesen, nie verändert.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

PARSER_VERSION = "3"
CHAPTER_MIN_BLANK = 3   # „mehr als zwei Leerzeilen“
TITLE_MAX_WORDS = 9     # „weniger als 10 Wörter“
_SEPARATOR = re.compile(r"^(?:[*\-_=~#•]\s*){3,}$")
_WORD = re.compile(r"\w")


def is_separator(line: str) -> bool:
    return bool(_SEPARATOR.match(line))


def words(line: str) -> int:
    return sum(1 for token in line.split() if _WORD.search(token))


@dataclass
class ParsedChapter:
    title: str
    scenes: list[list[str]]  # je Szene die Absätze

    @property
    def paragraphs(self) -> list[str]:
        return [p for scene in self.scenes for p in scene]

    @property
    def text(self) -> str:
        """Normalisierte Fassung: Titel, Leerzeile, Szenen durch Leerzeile, Absätze durch Zeilenumbruch."""
        return "\n\n".join([self.title, *("\n".join(scene) for scene in self.scenes)])

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    @property
    def word_count(self) -> int:
        return sum(len(re.findall(r"\w+", p)) for p in self.paragraphs)


@dataclass
class ParseResult:
    chapters: list[ParsedChapter]
    warnings: list[str] = field(default_factory=list)


def read_export(path: Path) -> tuple[str, str]:
    """Liest den Export; liefert (Text, Kodierung)."""
    return decode_export(path.read_bytes())


def decode_export(raw: bytes) -> tuple[str, str]:
    """Bytes eines Exports als Text: UTF-8 (auch mit BOM), sonst Windows-1252."""
    try:
        return raw.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace"), "cp1252"


def parse_text(text: str) -> ParseResult:
    lines = [ln.strip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    n = len(lines)

    def text_follows(i: int) -> bool:
        """Nach Zeile i: mindestens eine Leerzeile, dann eine Textzeile (kein Szenentrenner)."""
        if i + 1 >= n or lines[i + 1]:
            return False
        nxt = next((ln for ln in lines[i + 1:] if ln), None)
        return nxt is not None and not is_separator(nxt)

    chapters: list[ParsedChapter] = []
    current: ParsedChapter | None = None
    new_scene = False
    preamble: list[str] = []
    warnings: list[str] = []
    blank = 0
    seen_text = False
    for i, line in enumerate(lines):
        if not line:
            blank += 1
            continue
        before, blank = blank, 0
        if is_separator(line):
            new_scene = True
            continue
        boundary = before >= CHAPTER_MIN_BLANK or not seen_text
        seen_text = True
        if boundary and 0 < words(line) <= TITLE_MAX_WORDS and text_follows(i):
            current = ParsedChapter(title=line, scenes=[])
            chapters.append(current)
            new_scene = False
            continue
        if before >= CHAPTER_MIN_BLANK and current is not None:
            warnings.append(f"Kapitel {len(chapters)}, Absatz {len(current.paragraphs) + 1}: nach {before} Leerzeilen "
                            f"beginnt kein neues Kapitel (keine kurze Titelzeile mit Leerzeile danach): "
                            f"„{line[:60]}“")
        if current is None:
            preamble.append(line)
        elif not current.scenes or new_scene:
            current.scenes.append([line])
            new_scene = False
        else:
            current.scenes[-1].append(line)

    if preamble and chapters:
        warnings.insert(0, f"Vor dem ersten Kapitel stehen {len(preamble)} Zeilen, sie werden nicht übernommen "
                           f"(erste: „{preamble[0][:60]}“).")
    elif preamble:
        warnings.insert(0, f"Kein Kapitelanfang erkannt, {len(preamble)} Zeilen ohne Kapitel.")
    return ParseResult(chapters, warnings)
