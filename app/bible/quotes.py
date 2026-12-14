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


# Artikel und Possessivpronomen am Anfang machen einen Namen zur Bezeichnung („der Händler“, „die Südländer“,
# „sein Vater“). Bezeichnungen meinen in verschiedenen Kapiteln oft verschiedene Figuren und gelten deshalb nur im
# Kapitel, in dem sie vorkommen. Gleiche Liste in app/migrations/0003_bezeichnungen_je_kapitel.sql.
DESCRIPTOR_WORDS = frozenset(
    "der die das den dem des ein eine einer eines einem einen".split()
    + [stem + end for stem in ("mein", "dein", "sein", "ihr", "unser") for end in ("", "e", "er", "em", "en", "es")]
    + "euer eure eurer eurem euren eures".split())


def is_descriptor(name: str) -> bool:
    first, _, rest = (name or "").strip().partition(" ")
    return bool(rest.strip()) and first.casefold() in DESCRIPTOR_WORDS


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
