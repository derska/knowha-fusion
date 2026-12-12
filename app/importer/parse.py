"""Textexport aus Papyrus in Kapitel, Szenen und Absätze zerlegen.

Format (festgelegt vom Autor, docs/bewertung.md, „Offene Punkte“):
- Kapitel: davor mindestens CHAPTER_MIN_BLANK Leerzeilen (im Export 5). Die erste Zeile ist der Titel.
- Szene: 1 bis CHAPTER_MIN_BLANK - 1 Leerzeilen.
- Absatz: ein Zeilenumbruch.
Leerzeilen direkt nach der Titelzeile beginnen keine Szene. Zeilen nur aus Leerraum zählen als Leerzeilen.
Der Text wird nur gelesen, nie verändert.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

PARSER_VERSION = "1"
CHAPTER_MIN_BLANK = 3
# Titel, die so aussehen, deuten auf eine fehlende Kapitelgrenze hin (Warnung, kein Fehler)
TITLE_MAX_CHARS = 100
_SENTENCE_END = (".", "!", "?", "…", ":", ";", ",", "“", "\"", "»")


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
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    chapters: list[ParsedChapter] = []
    current: ParsedChapter | None = None
    blank = 0
    for line in lines:
        if not line.strip():
            blank += 1
            continue
        line = line.strip()
        if current is None or blank >= CHAPTER_MIN_BLANK:
            current = ParsedChapter(title=line, scenes=[])
            chapters.append(current)
        elif not current.scenes or blank > 0:
            # erster Absatz nach dem Titel (Leerzeilen dort zählen nicht) oder neue Szene
            current.scenes.append([line])
        else:
            current.scenes[-1].append(line)
        blank = 0

    warnings = []
    for n, ch in enumerate(chapters, start=1):
        if len(ch.title) > TITLE_MAX_CHARS or ch.title.endswith(_SENTENCE_END):
            warnings.append(f"Kapitel {n}: Titel sieht aus wie ein Satz, fehlt davor eine Kapitelgrenze? "
                            f"({len(ch.title)} Zeichen)")
        if not ch.scenes:
            warnings.append(f"Kapitel {n}: kein Text nach dem Titel")
    return ParseResult(chapters, warnings)
