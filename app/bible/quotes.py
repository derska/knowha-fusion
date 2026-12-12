"""Zitatprüfung und Namensschlüssel für die Story-Bibel.

Übernommen aus duke-knowha (backend/app/llm/load.py: name_key, quote_forms, quote_in_text, _TYPOGRAPHY) und
gekürzt: Die Silbentrennung am Zeilenende aus der PDF-Auslese entfällt, ein Papyrus-Export hat keine.
Neu: locate() bestimmt den Absatz, in dem ein Zitat steht.
"""

from __future__ import annotations

import re
import unicodedata

# Was beim Vergleich von Zitat und Text nicht zählt: typografische Varianten, die den Wortlaut nicht ändern.
# Der gespeicherte Text bleibt unverändert; die Angleichung gilt nur für den Vergleich.
_TYPOGRAPHY = str.maketrans({
    "„": '"', "“": '"', "”": '"', "«": '"', "»": '"', "‚": "'", "‘": "'", "’": "'", "´": "'", "`": "'",
    "‹": "'", "›": "'", "–": "-", "—": "-", "‑": "-", " ": " ", "­": "", "…": "...",
})
_TRAILING = " .,;:!?\"'"
_UMLAUT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue"})


def name_key(name: str) -> str:
    """Schreibvarianten desselben Namens ergeben denselben Schlüssel: Groß-/Kleinschreibung, typografische Zeichen,
    Bindestriche und Satzzeichen fallen weg, ä = ae, é = e. „Hans-Peter“ = „Hans Peter“ = „hanspeter“."""
    s = unicodedata.normalize("NFKC", name or "").translate(_TYPOGRAPHY).casefold().translate(_UMLAUT)
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", "", s)


def comparable(text: str) -> str:
    """Fassung für den Zitatabgleich: Typografie angeglichen, Leerraum zusammengefasst, Kleinschreibung."""
    plain = unicodedata.normalize("NFKC", text).translate(_TYPOGRAPHY)
    return re.sub(r"\s+", " ", plain).strip().casefold()


def quote_in_text(quote: str, text: str) -> bool:
    """True, wenn das Zitat wörtlich im Text steht; Satzzeichen am Rand des Zitats zählen nicht."""
    q = comparable(quote)
    candidates = dict.fromkeys(c for c in (q, q.strip(_TRAILING)) if len(c) >= MIN_QUOTE_CHARS)
    t = comparable(text)
    return any(c in t for c in candidates)


MIN_QUOTE_CHARS = 8  # kürzere „Zitate“ (ein Name, ein Wort) belegen nichts


def locate(quote: str, paragraphs: list[str]) -> int | None:
    """Nummer des Absatzes (ab 1), in dem das Zitat steht. Reicht es über eine Absatzgrenze, zählt der erste der
    beiden Absätze. None, wenn es nicht im Text steht."""
    for n, paragraph in enumerate(paragraphs, start=1):
        if quote_in_text(quote, paragraph):
            return n
    for n in range(1, len(paragraphs)):
        if quote_in_text(quote, paragraphs[n - 1] + " " + paragraphs[n]):
            return n
    return None
