"""Orte, Ereignisse und Merkmale von Figuren eines Kapitels vom Sprachmodell vorschlagen lassen.

Zweiter Durchgang der Story-Bibel, nach den Figuren (app/bible/extract.py): Das Modell bekommt die bekannten
Figuren des Kapitels mit, damit Beteiligte und Merkmale denselben Namen tragen. Hier wird nur gefragt und gelesen;
ob ein Beleg im Text steht und was gespeichert wird, entscheidet app/bible/world_store.py.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from app.bible.extract import MAX_TOKENS, ChatClient, ExtractError, split_parts
from app.llm.client import LLMError, LLMResult

PROMPT_VERSION = "welt-1"
PURPOSE = "bibel.welt"
MAX_EVENTS = 8  # je Abschnitt; die Zeitleiste soll das Wichtige zeigen, nicht jede Handlung
MAX_KNOWN_NAMES = 80

# Feste Bezeichnungen für häufige Merkmale, damit dasselbe Merkmal in allen Kapiteln gleich heißt
ATTRIBUTES = ("Augenfarbe", "Haarfarbe", "Größe", "Statur", "Alter", "Geburtstag", "Geburtsort", "Herkunft",
              "Wohnort", "Beruf", "Familienstand", "Narbe", "Besonderes Kennzeichen", "Sprache", "Religion")

SYSTEM = f"""Du liest einen Abschnitt aus einem Roman und erfasst Orte, Ereignisse und Merkmale von Figuren.

Regeln:
- Nur was im Abschnitt steht. Nichts erfinden, nichts aus Weltwissen ergänzen.
- Orte: Schauplätze und Orte, an denen etwas geschieht oder die erwähnt werden (Städte, Länder, Gebäude,
  Räume, Landschaften). name: so, wie der Ort im Text heißt; ohne Namen eine kurze Bezeichnung aus dem Text
  („die Küche“). aliase: andere Namen desselben Orts im Abschnitt. beschreibung: ein Satz, was der Abschnitt über
  den Ort sagt.
- Ereignisse: die wichtigsten Geschehnisse des Abschnitts, höchstens {MAX_EVENTS}, in der Reihenfolge des Texts.
  Wendepunkte, Begegnungen, Entdeckungen, Entscheidungen, Unfälle, Tode. Keine Nebensächlichkeiten.
  was: ein kurzer Satz im Präsens („Ilka findet den Brief im Schreibtisch“).
  beteiligte: Namen der beteiligten Figuren, so wie in der Liste der bekannten Figuren, wenn sie dort stehen.
  ort: wo es geschieht, wie bei den Orten benannt; leer, wenn unklar.
  zeitangabe: nur eine Zeitangabe, die im Text steht („am Morgen danach“, „im Winter 1923“); sonst leer.
- Merkmale: feste Eigenschaften einer Figur, die der Text nennt: Aussehen, Herkunft, Alter, Beruf und Ähnliches.
  Keine Stimmungen, keine einzelnen Handlungen, keine Kleidung.
  figur: Name der Figur wie in der Liste der bekannten Figuren, wenn sie dort steht.
  merkmal: wenn es passt, eine dieser Bezeichnungen: {", ".join(ATTRIBUTES)}. Sonst ein bis zwei Wörter.
  wert: knapp, so wie im Text („grün“, „Mitte vierzig“, „Hafenarbeiter“).
- beleg: ein wörtliches, zusammenhängendes Zitat aus dem Abschnitt, höchstens zwei Sätze, Zeichen für Zeichen
  übernommen. Gibt es keinen passenden Beleg, die Angabe weglassen."""

_QUOTE = {"type": "string", "description": "wörtliches Zitat aus dem Abschnitt, das die Angabe belegt"}
SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["orte", "ereignisse", "merkmale"],
    "properties": {
        "orte": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["name", "aliase", "beschreibung", "beleg"],
            "properties": {"name": {"type": "string"}, "aliase": {"type": "array", "items": {"type": "string"}},
                           "beschreibung": {"type": "string"}, "beleg": _QUOTE}}},
        "ereignisse": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["was", "beteiligte", "ort", "zeitangabe", "beleg"],
            "properties": {"was": {"type": "string"}, "beteiligte": {"type": "array", "items": {"type": "string"}},
                           "ort": {"type": "string"}, "zeitangabe": {"type": "string"}, "beleg": _QUOTE}}},
        "merkmale": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["figur", "merkmal", "wert", "beleg"],
            "properties": {"figur": {"type": "string"}, "merkmal": {"type": "string"}, "wert": {"type": "string"},
                           "beleg": _QUOTE}}},
    },
}


@dataclass
class PlaceProposal:
    name: str
    aliases: list[str]
    description: str
    quote: str
    call_id: int | None = None


@dataclass
class EventProposal:
    summary: str
    figures: list[str]
    place: str
    story_time: str
    quote: str
    call_id: int | None = None


@dataclass
class FactProposal:
    figure: str
    attribute: str
    value: str
    quote: str
    call_id: int | None = None


@dataclass
class WorldExtraction:
    places: list[PlaceProposal] = field(default_factory=list)
    events: list[EventProposal] = field(default_factory=list)
    facts: list[FactProposal] = field(default_factory=list)
    call_ids: list[int] = field(default_factory=list)
    duration_ms: int = 0
    skipped: int = 0


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _names(value: Any) -> list[str]:
    return [v.strip() for v in value or [] if isinstance(v, str) and v.strip()] if isinstance(value, list) else []


def parse_answer(text: str, into: WorldExtraction, call_id: int | None = None) -> None:
    """Antwort tolerant lesen: Einträge mit fehlenden Pflichtfeldern zählen als übersprungen, der Rest bleibt."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ExtractError(f"Antwort ist kein gültiges JSON ({exc.msg})") from None
    if not isinstance(data, dict):
        raise ExtractError("Antwort hat nicht die erwartete Form")
    for item in data.get("orte") or []:
        if not isinstance(item, dict) or not _text(item.get("name")) or not _text(item.get("beleg")):
            into.skipped += 1
            continue
        into.places.append(PlaceProposal(_text(item["name"]), _names(item.get("aliase")),
                                         _text(item.get("beschreibung")), _text(item["beleg"]), call_id))
    for item in (data.get("ereignisse") or [])[:MAX_EVENTS * 2]:
        if not isinstance(item, dict) or not _text(item.get("was")) or not _text(item.get("beleg")):
            into.skipped += 1
            continue
        into.events.append(EventProposal(_text(item["was"]), _names(item.get("beteiligte")), _text(item.get("ort")),
                                         _text(item.get("zeitangabe")), _text(item["beleg"]), call_id))
    for item in data.get("merkmale") or []:
        if not isinstance(item, dict) or not all(_text(item.get(k)) for k in ("figur", "merkmal", "wert", "beleg")):
            into.skipped += 1
            continue
        into.facts.append(FactProposal(_text(item["figur"]), _text(item["merkmal"]), _text(item["wert"]),
                                       _text(item["beleg"]), call_id))


def known_names(conn: sqlite3.Connection, chapter_id: int) -> list[str]:
    """Namen der Figuren, die im Kapitel belegt sind (Hauptname und Eigennamen), für die Zuordnung im Prompt."""
    rows = conn.execute(
        "SELECT DISTINCT f.id, f.name FROM figure f WHERE f.status <> 'rejected' AND ("
        " EXISTS (SELECT 1 FROM evidence e WHERE e.figure_id = f.id AND e.chapter_id = ?)"
        " OR EXISTS (SELECT 1 FROM evidence e JOIN relation r ON r.id = e.relation_id"
        "            WHERE e.chapter_id = ? AND (r.from_id = f.id OR r.to_id = f.id))) ORDER BY f.name",
        (chapter_id, chapter_id)).fetchall()
    out = []
    for r in rows[:MAX_KNOWN_NAMES]:
        others = [a[0] for a in conn.execute(
            "SELECT alias FROM figure_alias WHERE figure_id = ? AND (chapter_id IS NULL OR chapter_id = ?) "
            "AND alias <> ? ORDER BY id LIMIT 4", (r["id"], chapter_id, r["name"]))]
        out.append(f"{r['name']} (auch: {', '.join(others)})" if others else r["name"])
    return out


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


def extract_world(conn: sqlite3.Connection, client: ChatClient, *, model: str, ordinal: int, title: str,
                  paragraphs: list[str], names: list[str]) -> WorldExtraction:
    """Ein Aufruf je Abschnitt des Kapitels. Jeder Aufruf steht mit Rohantwort in llm_call."""
    result = WorldExtraction()
    known = ("Bekannte Figuren in diesem Kapitel: " + "; ".join(names) + "\n\n") if names else ""
    parts = split_parts(paragraphs)
    for n, part in enumerate(parts, start=1):
        label = f" (Teil {n} von {len(parts)})" if len(parts) > 1 else ""
        user = f"{known}Kapitel {ordinal} „{title}“{label}:\n\n" + "\n".join(part)
        try:
            answer = client.chat(SYSTEM, user, max_tokens=MAX_TOKENS, json_schema=SCHEMA, schema_name="welt")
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
