"""Eine Frage beantworten lassen: Stellen finden, das lokale Modell fragen, die Zitate der Antwort prüfen.

Muster aus duke-knowha (Antwort mit JSON-Schema, wörtlicher Beleg, Zitatprüfung gegen den Text) und aus
chroma-knowha (Prompt „sag, was fehlt“). Das Modell sieht nur die gefundenen Stellen und die vom Autor bestätigten
Angaben der Story-Bibel. Jedes Zitat wird gegen die Stellen geprüft: Steht es nicht wörtlich darin, wird es als
nicht belegt markiert, nicht stillschweigend gezeigt.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

from app.answer.retrieve import Passage, Retrieval, retrieve
from app.bible.extract import ChatClient
from app.bible.graph import graph_data
from app.bible.world_store import facts_for_answers
from app.bible.quotes import locate
from app.llm.client import LLMError, LLMResult
from app.search.passages import QueryError
from app.search.vectors import Semantic
from app.summary import store as summary_store

PROMPT_VERSION = "antwort-3"  # 2: Kapitelzusammenfassungen als Quelle [K3]; 3: bestätigte Merkmale der Figuren
PURPOSE = "antwort"
MAX_TOKENS = 12_000  # die Denkphase zählt mit
# Kapitelübersicht im Prompt: bei 14 Kapiteln à ≈ 2.000 Zeichen passen alle; sonst die wichtigsten zuerst
SUMMARY_MAX_CHARS = 30_000
_CHAPTER_REF = re.compile(r"\bKap(?:itel|\.)?\s*(\d{1,3})\b", re.IGNORECASE)

SYSTEM = """Du beantwortest Fragen des Autors zu seinem Roman. Grundlage sind nur die nummerierten Stellen aus dem
Manuskript, die Kapitelübersicht (Zusammenfassungen der Kapitel) und die vom Autor bestätigten Angaben aus der
Story-Bibel, soweit sie mitgeschickt werden.

Regeln:
- Antworte auf Deutsch, knapp und sachlich.
- Nur was in den Stellen steht. Nichts erfinden, nichts aus Weltwissen ergänzen, keine Vermutung als Tatsache.
  Wenn etwas nur angedeutet ist, sag, dass es angedeutet ist.
- Setze hinter jede Aussage die Nummer der Stelle in eckigen Klammern, zum Beispiel [2] oder [1][4].
- belege: für jede Stelle, auf die du dich stützt, ein wörtliches Zitat aus genau dieser Stelle, höchstens zwei
  Sätze, Zeichen für Zeichen übernommen.
- Die Kapitelübersicht hilft bei Fragen zum Zusammenhang und zum Verlauf. Verweise auf eine Zusammenfassung mit
  [K] und der Kapitelnummer, zum Beispiel [K3]. Zusammenfassungen sind kein Originaltext: Zitate in belege stammen
  nur aus den Stellen. Steht dieselbe Angabe in einer Stelle, verweise auf die Stelle.
- Angaben aus der Story-Bibel darfst du nutzen; kennzeichne sie mit (Story-Bibel). Sie haben keine Stellennummer
  und keinen Beleg.
- Beantworten die Stellen die Frage nicht oder nur zum Teil, sag das in der Antwort deutlich und schreibe unter
  fehlt, was sich nicht finden ließ. Ist die Frage vollständig beantwortet, bleibt fehlt leer."""

SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["antwort", "belege", "fehlt"],
    "properties": {
        "antwort": {"type": "string"},
        "belege": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["stelle", "zitat"],
            "properties": {"stelle": {"type": "integer"},
                           "zitat": {"type": "string", "description": "wörtliches Zitat aus der Stelle"}}}},
        "fehlt": {"type": "string"},
    },
}


class AnswerError(Exception):
    """Modell nicht erreichbar oder Antwort nicht lesbar."""


@dataclass
class Citation:
    stelle: int | None
    quote: str
    verified: bool
    chapter_ordinal: int | None = None
    chapter_title: str | None = None
    paragraph: int | None = None
    text: str | None = None


def bible_facts(conn: sqlite3.Connection, figure_ids: list[int], until: int | None) -> tuple[list[str], list[str]]:
    """Bestätigte Figuren aus der Frage, ihre bestätigten Beziehungen im Stand bis Kapitel N und ihre bestätigten
    Merkmale mit Beleg bis Kapitel N. Ergibt (Namen, Sätze für den Prompt)."""
    if not figure_ids:
        return [], []
    data = graph_data(conn, until=until, include_isolated=True)  # nur Bestätigtes
    names = {n["id"]: n["name"] for n in data["nodes"]}
    marks = ",".join("?" * len(figure_ids))
    for r in conn.execute(f"SELECT id, name FROM figure WHERE status = 'confirmed' AND id IN ({marks})", figure_ids):
        names.setdefault(r["id"], r["name"])
    asked = [fid for fid in figure_ids if fid in names]
    lines = []
    for e in data["edges"]:
        if e["source"] in asked or e["target"] in asked:
            when = "besteht" if e["state"] == "aktiv" else "vergangen"
            lines.append(f"{names[e['source']]} ist {e['kind']} von {names[e['target']]} ({when}).")
    lines += facts_for_answers(conn, asked, until)
    return [names[fid] for fid in asked], lines


def mentioned_chapters(question: str) -> list[int]:
    """Kapitelnummern, die die Frage ausdrücklich nennt („Was passiert in Kapitel 7?“)."""
    return sorted({int(m.group(1)) for m in _CHAPTER_REF.finditer(question)})


def choose_summaries(available: list[dict[str, Any]], mentioned: list[int], passage_chapters: set[int],
                     limit: int = SUMMARY_MAX_CHARS) -> list[dict[str, Any]]:
    """Alle Zusammenfassungen, wenn sie ins Budget passen. Sonst zuerst die genannten Kapitel, dann die Kapitel der
    Fundstellen, dann die übrigen in Buchreihenfolge, solange Platz ist. Ausgabe in Buchreihenfolge."""
    if sum(len(s["text"]) for s in available) <= limit:
        return available
    def priority(s: dict[str, Any]) -> tuple[int, int]:
        rank = 0 if s["ordinal"] in mentioned else 1 if s["chapter_id"] in passage_chapters else 2
        return rank, s["ordinal"]
    chosen, used = [], 0
    for s in sorted(available, key=priority):
        if used + len(s["text"]) > limit:
            continue
        chosen.append(s)
        used += len(s["text"])
    return sorted(chosen, key=lambda s: s["ordinal"])


def build_prompt(question: str, retrieval: Retrieval, facts: list[str], until: int | None,
                 summaries: list[dict[str, Any]] | None = None) -> str:
    parts = []
    if until is not None:
        parts.append(f"Es zählt nur der Stand der Geschichte bis einschließlich Kapitel {until}.")
    parts.append(f"Frage: {question.strip()}")
    if facts:
        parts.append("Story-Bibel (vom Autor bestätigt):\n" + "\n".join(f"- {f}" for f in facts))
    if summaries:
        parts.append("Kapitelübersicht (Zusammenfassungen, kein Originaltext):\n\n" + "\n\n".join(
            f"[K{s['ordinal']}] Kapitel {s['ordinal']} „{s['title']}“"
            + (" (Kapitel seither geändert, Zusammenfassung evtl. veraltet)" if s["stale"] else "")
            + f"\n{s['text']}" for s in summaries))
    if retrieval.passages:
        parts.append("Stellen aus dem Manuskript:\n\n" + "\n\n".join(
            p.header() + "\n" + "\n".join(p.paragraphs) for p in retrieval.passages))
    else:
        parts.append("Stellen aus dem Manuskript: keine gefunden.")
    return "\n\n".join(parts)


def parse_answer(text: str) -> dict[str, Any]:
    """Tolerant: auch mit Codezaun oder Text um das JSON herum."""
    raw = text.strip()
    try:
        data = json.loads(raw)
    except ValueError:
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if not m:
            raise AnswerError("Antwort des Modells ist kein JSON") from None
        try:
            data = json.loads(m.group())
        except ValueError:
            raise AnswerError("Antwort des Modells ist kein gültiges JSON") from None
    if not isinstance(data, dict) or not isinstance(data.get("antwort"), str) or not data["antwort"].strip():
        raise AnswerError("Antwort des Modells ohne Text")
    belege = []
    for b in data.get("belege") or []:
        if not isinstance(b, dict) or not isinstance(b.get("zitat"), str) or not b["zitat"].strip():
            continue
        stelle = b.get("stelle")
        belege.append({"stelle": stelle if isinstance(stelle, int) else None, "zitat": b["zitat"].strip()})
    fehlt = data.get("fehlt") if isinstance(data.get("fehlt"), str) else ""
    return {"antwort": data["antwort"].strip(), "belege": belege, "fehlt": fehlt.strip()}


def _find(quote: str, passage: Passage) -> int | None:
    n = locate(quote, passage.paragraphs)
    return None if n is None else passage.par_start + n - 1


def check_citations(belege: list[dict[str, Any]], passages: list[Passage]) -> list[Citation]:
    """Steht das Zitat in der genannten Stelle? Sonst in einer anderen der Stellen (dann gilt diese)? Sonst nicht
    belegt. Doppelte Zitate erscheinen einmal."""
    by_n = {p.n: p for p in passages}
    result: list[Citation] = []
    seen: set[tuple[int | None, int | None, str]] = set()
    for b in belege:
        quote = b["zitat"]
        order = ([by_n[b["stelle"]]] if b["stelle"] in by_n else []) + [p for p in passages if p.n != b["stelle"]]
        citation = Citation(stelle=b["stelle"], quote=quote, verified=False)
        for p in order:
            paragraph = _find(quote, p)
            if paragraph is not None:
                citation = Citation(stelle=p.n, quote=quote, verified=True, chapter_ordinal=p.chapter_ordinal,
                                    chapter_title=p.chapter_title, paragraph=paragraph,
                                    text=p.paragraphs[paragraph - p.par_start])
                break
        key = (citation.stelle, citation.paragraph, quote.casefold())
        if key not in seen:
            seen.add(key)
            result.append(citation)
    return result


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


def answer_question(conn: sqlite3.Connection, client: ChatClient | None, *, model: str, question: str,
                    until: int | None = None, semantic: Semantic | None = None) -> dict[str, Any]:
    """Findet die Stellen und fragt das Modell. Ohne gefundene Stelle wird das Modell nicht gefragt, es sei denn, die
    Frage nennt ein Kapitel, zu dem es eine Zusammenfassung gibt („Was passiert in Kapitel 7?“).
    client darf None sein, wenn nur die Stellen gebraucht werden (dann answer None).
    semantic: Bedeutungssuche, wenn eingerichtet."""
    mentioned = [n for n in mentioned_chapters(question) if until is None or n <= until]
    available = summary_store.for_answers(conn, until)
    named = [s for s in available if s["ordinal"] in mentioned]
    try:
        retrieval = retrieve(conn, question, until=until, semantic=semantic)
    except QueryError:
        if not named:
            raise
        retrieval = Retrieval(terms=[], figure_ids=[], passages=[])
    figures, facts = bible_facts(conn, retrieval.figure_ids, until)
    chosen = choose_summaries(available, mentioned, {p.chapter_id for p in retrieval.passages})
    result: dict[str, Any] = {
        "question": question.strip(), "until": until, "terms": retrieval.terms, "figures": figures, "facts": facts,
        "passages": [p.as_dict() for p in retrieval.passages], "truncated": retrieval.truncated,
        "semantic": retrieval.semantic,
        "summaries": [{"ordinal": s["ordinal"], "title": s["title"], "text": s["text"], "stale": s["stale"]}
                      for s in chosen],
        "answer": None, "missing": None, "citations": [], "call_id": None, "duration_ms": None,
    }
    if (not retrieval.passages and not named) or client is None:
        return result
    prompt = build_prompt(question, retrieval, facts, until, chosen)
    try:
        reply = client.chat(SYSTEM, prompt, max_tokens=MAX_TOKENS, json_schema=SCHEMA, schema_name="antwort")
    except LLMError as exc:
        _log_call(conn, model, len(prompt), None, str(exc))
        raise AnswerError(str(exc)) from None
    result["call_id"] = _log_call(conn, model, len(prompt), reply, None)
    result["duration_ms"] = reply.duration_ms
    if reply.finish_reason == "length":
        raise AnswerError(f"Antwort an der Längengrenze abgeschnitten ({MAX_TOKENS} Tokens)")
    parsed = parse_answer(reply.text)
    result["answer"] = parsed["antwort"]
    result["missing"] = parsed["fehlt"] or None
    result["citations"] = [c.__dict__ for c in check_citations(parsed["belege"], retrieval.passages)]
    return result
