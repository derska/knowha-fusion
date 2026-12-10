"""Text für den Volltextindex: Wörter klein, deutsch gestemmt (Snowball).

FTS5 hat keinen deutschen Stemmer. Deshalb wird beim Import und bei der Abfrage dieselbe Funktion benutzt
(chroma-knowha, Ticket KH-005): „Leuchttürme“ und „Leuchtturm“ ergeben denselben Stamm.
"""

from __future__ import annotations

import re
from functools import lru_cache

import snowballstemmer

_WORD = re.compile(r"\w+")


@lru_cache(maxsize=1)
def _stemmer():
    return snowballstemmer.stemmer("german")


def words(text: str) -> list[str]:
    return _WORD.findall(text.casefold())


def stem_text(text: str) -> str:
    return " ".join(_stemmer().stemWords(words(text)))
