"""Figuren und Beziehungen eines Kapitels vom Sprachmodell vorschlagen lassen.

Muster aus duke-knowha (Extraktion mit JSON-Schema, wörtlicher Beleg, tolerantes Laden), Prompt und Schema neu.
Hier wird nur gefragt und die Antwort gelesen; ob ein Beleg im Text steht und was gespeichert wird, entscheidet
app/bible/store.py.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.llm.client import LLMError, LLMResult

PROMPT_VERSION = "figuren-2"  # 2: Zeit der Beziehung (besteht, früher, beginnt, endet)
PURPOSE = "bibel.figuren"
# Längere Kapitel werden an Absatzgrenzen geteilt. 40.000 Zeichen sind grob 10.000 Tokens und lassen im
# KV-residenten Kontext von strata (32.768 Tokens) Platz für Denkphase und Antwort.
PART_MAX_CHARS = 40_000
MAX_TOKENS = 16_000

SYSTEM = """Du liest einen Abschnitt aus einem Roman und erfasst die Figuren und ihre Beziehungen zueinander.

Regeln:
- Nur was im Abschnitt steht. Nichts erfinden, nichts aus Weltwissen ergänzen.
- Figuren: Personen, auch Tiere oder Wesen, wenn sie handeln oder sprechen. Auch Figuren, die nur erwähnt werden.
  name: so, wie die Figur im Text heißt. Hat sie keinen Namen, eine kurze Bezeichnung aus dem Text („der Fährmann“).
  aliase: andere Namen oder Bezeichnungen derselben Figur im Abschnitt (Vorname, Nachname, Spitzname, Anrede).
  Keine Pronomen.
  beschreibung: ein bis zwei Sätze, was der Abschnitt über die Figur sagt.
- Beziehungen: dauerhafte Verhältnisse zwischen zwei Figuren, zum Beispiel Onkel, Schwester, verheiratet,
  befreundet, verfeindet, verliebt, Nachbar, Kollege, Vorgesetzter. Keine einzelnen Handlungen wie „bringt Tee“
  oder „schweigt“. art: ein bis drei Wörter, gelesen als „von ist art von zu“: „Jonte ist der Nachbar von Ilka“
  ergibt von Jonte, zu Ilka, art Nachbar. Die Art ohne Zeitwörter: „Diener“, nicht „ehemaliger Diener“.
  zeit: wie die Beziehung zur Zeit der Handlung in diesem Abschnitt steht:
  besteht = gilt jetzt; frueher = bestand früher und ist vorbei (ehemaliger Diener, frühere Frau);
  beginnt = entsteht in diesem Abschnitt; endet = endet in diesem Abschnitt (Entlassung, Trennung, Tod).
- beleg: ein wörtliches, zusammenhängendes Zitat aus dem Abschnitt, höchstens zwei Sätze, Zeichen für Zeichen
  übernommen. Gibt es keinen passenden Beleg, die Angabe weglassen."""

# Zeit einer Beziehung je Beleg, aus Sicht der Handlung im jeweiligen Kapitel
TIMES = ("besteht", "frueher", "beginnt", "endet")
# Zeitwörter, die das Modell trotz Anweisung in die Art schreibt: „ehemaliger Diener“ → Diener, früher
_PAST_PREFIX = re.compile(r"^(?:ehemalig|früher|frueher|einstig|vormalig|damalig)\w*\s+|^ex-\s*", re.IGNORECASE)

_QUOTE = {"type": "string", "description": "wörtliches Zitat aus dem Abschnitt, das die Angabe belegt"}
SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["figuren", "beziehungen"],
    "properties": {
        "figuren": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["name", "aliase", "beschreibung", "beleg"],
            "properties": {"name": {"type": "string"}, "aliase": {"type": "array", "items": {"type": "string"}},
                           "beschreibung": {"type": "string"}, "beleg": _QUOTE}}},
        "beziehungen": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["von", "zu", "art", "zeit", "beleg"],
            "properties": {"von": {"type": "string"}, "zu": {"type": "string"}, "art": {"type": "string"},
                           "zeit": {"type": "string", "enum": list(TIMES)}, "beleg": _QUOTE}}},
    },
}


class ChatClient(Protocol):
    def chat(self, system: str, user: str, *, max_tokens: int | None = None, temperature: float = 0.0,
             json_schema: dict[str, Any] | None = None, schema_name: str = "antwort") -> LLMResult: ...


class ExtractError(Exception):
    """Kapitel konnte nicht gelesen werden (Modell nicht erreichbar, Antwort abgeschnitten oder unlesbar)."""


@dataclass
class FigureProposal:
    name: str
    aliases: list[str]
    description: str
    quote: str
    call_id: int | None = None


@dataclass
class RelationProposal:
    source: str
    target: str
    kind: str
    quote: str
    call_id: int | None = None
    time: str = "besteht"


@dataclass
class Extraction:
    figures: list[FigureProposal] = field(default_factory=list)
    relations: list[RelationProposal] = field(default_factory=list)
    call_ids: list[int] = field(default_factory=list)
    duration_ms: int = 0
    skipped: int = 0  # Einträge der Antwort, die nicht dem Schema entsprachen


def split_parts(paragraphs: list[str], max_chars: int = PART_MAX_CHARS) -> list[list[str]]:
    """Absätze in Abschnitte bis max_chars; ein einzelner überlanger Absatz bildet einen eigenen Abschnitt."""
    parts: list[list[str]] = [[]]
    size = 0
    for p in paragraphs:
        if parts[-1] and size + len(p) > max_chars:
            parts.append([])
            size = 0
        parts[-1].append(p)
        size += len(p) + 1
    return [p for p in parts if p]


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def split_time(kind: str, time: str = "") -> tuple[str, str]:
    """Art ohne Zeitwort und Zeit der Beziehung. Unbekannte Zeit gilt als „besteht“."""
    time = time.casefold().replace("ü", "ue")
    time = time if time in TIMES else "besteht"
    stripped = _PAST_PREFIX.sub("", kind).strip()
    if stripped != kind.strip():
        return stripped, "frueher" if time == "besteht" else time
    return kind.strip(), time


def parse_answer(text: str, into: Extraction, call_id: int | None = None) -> None:
    """Antwort tolerant lesen: Einträge mit fehlenden Pflichtfeldern zählen als übersprungen, der Rest bleibt."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ExtractError(f"Antwort ist kein gültiges JSON ({exc.msg})") from None
    if not isinstance(data, dict):
        raise ExtractError("Antwort hat nicht die erwartete Form")
    for item in data.get("figuren") or []:
        if not isinstance(item, dict) or not _text(item.get("name")) or not _text(item.get("beleg")):
            into.skipped += 1
            continue
        aliases = [a.strip() for a in item.get("aliase") or [] if isinstance(a, str) and a.strip()]
        into.figures.append(FigureProposal(_text(item["name"]), aliases, _text(item.get("beschreibung")),
                                           _text(item["beleg"]), call_id))
    for item in data.get("beziehungen") or []:
        if not isinstance(item, dict) or not all(_text(item.get(k)) for k in ("von", "zu", "art", "beleg")):
            into.skipped += 1
            continue
        kind, time = split_time(_text(item["art"]), _text(item.get("zeit")))
        if not kind:
            into.skipped += 1
            continue
        into.relations.append(RelationProposal(_text(item["von"]), _text(item["zu"]), kind, _text(item["beleg"]),
                                               call_id, time))


def _log_call(conn: sqlite3.Connection, model: str, input_chars: int, result: LLMResult | None,
              error: str | None) -> int:
    cur = conn.execute(
        "INSERT INTO llm_call (purpose, prompt_version, model, input_chars, response_text, reasoning_text, "
        "finish_reason, tokens_in, tokens_out, duration_ms, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (PURPOSE, PROMPT_VERSION, result.model if result else model, input_chars,
         result.text if result else None, result.reasoning if result else None,
         result.finish_reason if result else None, result.tokens_in if result else None,
         result.tokens_out if result else None, result.duration_ms if result else None, error))
    conn.commit()
    return cur.lastrowid


def extract_chapter(conn: sqlite3.Connection, client: ChatClient, *, model: str, ordinal: int, title: str,
                    paragraphs: list[str]) -> Extraction:
    """Ein Aufruf je Abschnitt des Kapitels. Jeder Aufruf steht mit Rohantwort in llm_call."""
    result = Extraction()
    parts = split_parts(paragraphs)
    for n, part in enumerate(parts, start=1):
        label = f" (Teil {n} von {len(parts)})" if len(parts) > 1 else ""
        user = f"Kapitel {ordinal} „{title}“{label}:\n\n" + "\n".join(part)
        try:
            answer = client.chat(SYSTEM, user, max_tokens=MAX_TOKENS, json_schema=SCHEMA, schema_name="figuren")
        except LLMError as exc:
            _log_call(conn, model, len(user), None, str(exc))
            raise ExtractError(str(exc)) from None
        call_id = _log_call(conn, model, len(user), answer, None)
        result.call_ids.append(call_id)
        result.duration_ms += answer.duration_ms
        if answer.finish_reason == "length":
            raise ExtractError(f"Antwort an der Längengrenze abgeschnitten ({MAX_TOKENS} Tokens)")
        parse_answer(answer.text, result, call_id)
    return result
