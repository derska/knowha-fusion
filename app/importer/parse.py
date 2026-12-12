"""Textexport aus Papyrus in Kapitel, Szenen und Absätze zerlegen.

Regeln (festgelegt vom Autor nach dem ersten Test mit dem echten Export):
- Kapitelanfang: eine isolierte Zeile (davor eine Leerzeile, ein Szenentrenner oder der Textanfang,
  danach eine Leerzeile) mit höchstens TITLE_MAX_WORDS Wörtern, ohne Satzendezeichen am Ende,
  und die nächste Textzeile ist Fließtext. Diese Zeile ist der Titel.
- Szenenwechsel: eine Zeile nur aus Trennzeichen * - _ = ~ # •, mindestens drei (Leerzeichen dazwischen erlaubt,
  z. B. „***“ oder „* * *“).
- Absatz: jede Textzeile. Leerzeilen trennen nur, sie beginnen weder Szene noch Kapitel.
Text vor dem ersten Kapitel wird nicht übernommen (Warnung). Der Text wird nur gelesen, nie verändert.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

PARSER_VERSION = "2"
TITLE_MAX_WORDS = 8
# Satzende, auch schließende Anführungszeichen (Dialogzeilen sind keine Titel)
_SENTENCE_END = (".", "!", "?", "…", ":", ";", ",", "\"", "“", "”", "»", "«", "‘", "’", "'", "›", "‹")
_SEPARATOR = re.compile(r"^(?:[*\-_=~#•]\s*){3,}$")
_WORD = re.compile(r"\w")


def is_separator(line: str) -> bool:
    return bool(_SEPARATOR.match(line))


def _words(line: str) -> int:
    return sum(1 for token in line.split() if _WORD.search(token))


def _title_like(line: str) -> bool:
    """Kurz und ohne Satzende: so sieht ein Titel aus (die Lage im Text prüft parse_text)."""
    return _words(line) <= TITLE_MAX_WORDS and not line.endswith(_SENTENCE_END) and _words(line) > 0


def _prose(line: str) -> bool:
    """Fließtext: länger als ein Titel oder mit Satzende."""
    return not is_separator(line) and (_words(line) > TITLE_MAX_WORDS or line.endswith(_SENTENCE_END))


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

    def next_text(i: int) -> str | None:
        """Nächste Textzeile nach Zeile i (Leerzeilen und Szenentrenner zählen nicht)."""
        return next((lines[j] for j in range(i + 1, n) if lines[j] and not is_separator(lines[j])), None)

    chapters: list[ParsedChapter] = []
    current: ParsedChapter | None = None
    new_scene = False
    preamble: list[str] = []
    warnings: list[str] = []
    for i, line in enumerate(lines):
        if not line:
            continue
        if is_separator(line):
            new_scene = True
            continue
        isolated = (i == 0 or not lines[i - 1] or is_separator(lines[i - 1])) and i + 1 < n and not lines[i + 1]
        if isolated and _title_like(line):
            following = next_text(i)
            if following is not None and _prose(following):
                current = ParsedChapter(title=line, scenes=[])
                chapters.append(current)
                new_scene = False
                continue
            if current is not None:
                warnings.append(f"Kapitel {len(chapters)}, Absatz {len(current.paragraphs) + 1}: "
                                f"„{line}“ sieht aus wie ein Titel, danach folgt aber kein Fließtext. "
                                "Fehlt hier eine Kapitelgrenze?")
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
