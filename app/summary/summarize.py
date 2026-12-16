"""Ein Kapitel vom lokalen Modell zusammenfassen lassen.

Anforderungen aus KH-007 (chroma-knowha, Tickets): Handlung, beteiligte Figuren, Orte, Enthüllungen und Wendepunkte,
zeitliche Einordnung; rund 150–400 Wörter. Das Modell antwortet mit JSON (Schema unten); daraus wird ein schlichter
Text, den der Autor in der Oberfläche lesen und bearbeiten kann. Lange Kapitel werden in Teile zerlegt (wie bei der
Story-Bibel), jeder Teil zusammengefasst und die Teilfassungen in einem weiteren Aufruf zu einer zusammengeführt.
Jeder Aufruf steht mit Rohantwort in llm_call.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from app.bible.extract import ChatClient, split_parts
from app.llm.client import LLMError, LLMResult

PROMPT_VERSION = "zusammenfassung-1"
PURPOSE = "zusammenfassung"
MAX_TOKENS = 12_000  # die Denkphase zählt mit

SYSTEM = """Du fasst ein Kapitel eines Romans für seinen Autor zusammen. Der Autor kennt sein Buch; die
Zusammenfassung dient ihm als Überblick und dem Werkzeug als Grundlage für Fragen zum Zusammenhang.

Regeln:
- Nur was im Kapitel steht. Nichts erfinden, nichts deuten, was der Text offen lässt, kein Urteil über den Stil.
- handlung: die Handlung in der Reihenfolge des Kapitels, im Präsens, sachlich, 150 bis 300 Wörter. Figuren mit
  dem Namen, unter dem sie im Text vorkommen.
- figuren: die Figuren, die im Kapitel handeln, sprechen oder wichtig erwähnt werden.
- orte: die Schauplätze des Kapitels.
- wendepunkte: Enthüllungen, Entscheidungen und Wendepunkte, je ein kurzer Satz. Leer, wenn es keine gibt.
- zeit: die zeitliche Einordnung, wenn der Text sie nennt oder klar erkennen lässt (Datum, Jahreszeit, „drei Tage
  später“). Sonst leer."""

COMBINE = """Du bekommst Zusammenfassungen mehrerer aufeinanderfolgender Teile eines Romankapitels und führst sie
zu einer Zusammenfassung des ganzen Kapitels zusammen. Es gelten dieselben Regeln: nur was in den Teilfassungen
steht, handlung im Präsens in der Reihenfolge des Kapitels, 150 bis 300 Wörter, figuren, orte, wendepunkte und zeit
ohne Doppelungen."""

SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False,
    "required": ["handlung", "figuren", "orte", "wendepunkte", "zeit"],
    "properties": {
        "handlung": {"type": "string"},
        "figuren": {"type": "array", "items": {"type": "string"}},
        "orte": {"type": "array", "items": {"type": "string"}},
        "wendepunkte": {"type": "array", "items": {"type": "string"}},
        "zeit": {"type": "string"},
    },
}


class SummaryError(Exception):
    """Kapitel konnte nicht zusammengefasst werden (Modell nicht erreichbar, Antwort abgeschnitten oder unlesbar)."""


@dataclass
class Summary:
    handlung: str
    figuren: list[str] = field(default_factory=list)
    orte: list[str] = field(default_factory=list)
    wendepunkte: list[str] = field(default_factory=list)
    zeit: str = ""
    call_ids: list[int] = field(default_factory=list)
    duration_ms: int = 0

    def text(self) -> str:
        """Bearbeitbarer Text: Handlung, darunter die Listen als „Feld: …“-Zeilen."""
        lines = [self.handlung.strip(), ""]
        if self.figuren:
            lines.append("Figuren: " + ", ".join(self.figuren))
        if self.orte:
            lines.append("Orte: " + ", ".join(self.orte))
        if self.zeit:
            lines.append("Zeit: " + self.zeit)
        if self.wendepunkte:
            lines.append("Wendepunkte:")
            lines += [f"- {w}" for w in self.wendepunkte]
        return "\n".join(lines).strip()


def _strings(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    seen: dict[str, None] = {}
    for v in value:
        if isinstance(v, str) and v.strip():
            seen.setdefault(v.strip(), None)
    return list(seen)


def parse_answer(text: str) -> Summary:
    """Tolerant: Codezaun oder Text um das JSON herum, fehlende Listen. Ohne Handlung ist die Antwort unbrauchbar."""
    raw = text.strip()
    try:
        data = json.loads(raw)
    except ValueError:
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        try:
            data = json.loads(m.group()) if m else None
        except ValueError:
            data = None
    if not isinstance(data, dict):
        raise SummaryError("Antwort des Modells ist kein JSON")
    handlung = data.get("handlung")
    if not isinstance(handlung, str) or not handlung.strip():
        raise SummaryError("Antwort des Modells ohne Handlung")
    zeit = data.get("zeit") if isinstance(data.get("zeit"), str) else ""
    return Summary(handlung=handlung.strip(), figuren=_strings(data.get("figuren")), orte=_strings(data.get("orte")),
                   wendepunkte=_strings(data.get("wendepunkte")), zeit=zeit.strip())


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


def _ask(conn: sqlite3.Connection, client: ChatClient, model: str, system: str, user: str,
         total: Summary | None) -> Summary:
    try:
        reply = client.chat(system, user, max_tokens=MAX_TOKENS, json_schema=SCHEMA, schema_name="zusammenfassung")
    except LLMError as exc:
        _log_call(conn, model, len(user), None, str(exc))
        raise SummaryError(str(exc)) from None
    call_id = _log_call(conn, model, len(user), reply, None)
    if total is not None:
        total.call_ids.append(call_id)
        total.duration_ms += reply.duration_ms
    if reply.finish_reason == "length":
        raise SummaryError(f"Antwort an der Längengrenze abgeschnitten ({MAX_TOKENS} Tokens)")
    result = parse_answer(reply.text)
    result.call_ids, result.duration_ms = [call_id], reply.duration_ms
    return result


def summarize_chapter(conn: sqlite3.Connection, client: ChatClient, *, model: str, ordinal: int, title: str,
                      paragraphs: list[str]) -> Summary:
    parts = split_parts(paragraphs)
    if len(parts) == 1:
        return _ask(conn, client, model, SYSTEM, f"Kapitel {ordinal} „{title}“:\n\n" + "\n".join(parts[0]), None)
    calls = Summary(handlung="")
    pieces = []
    for n, part in enumerate(parts, start=1):
        s = _ask(conn, client, model, SYSTEM,
                 f"Kapitel {ordinal} „{title}“ (Teil {n} von {len(parts)}):\n\n" + "\n".join(part), calls)
        pieces.append(f"Teil {n}:\n{s.text()}")
    final = _ask(conn, client, model, COMBINE, f"Kapitel {ordinal} „{title}“, Teilfassungen:\n\n" + "\n\n".join(pieces),
                 calls)
    final.call_ids, final.duration_ms = calls.call_ids, calls.duration_ms
    return final
