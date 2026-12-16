"""Kapitelentwurf aus Vorgaben: Kontext zusammenstellen und das Modell einen Entwurf schreiben lassen.

Der Kontext entsteht im Code, ohne Modell, und ist vorab einsehbar (preview): Story-Bibel der Figuren und Orte, die
die Vorgaben nennen, die Kapitelübersichten bis zum Kapitel davor, bis zu drei Stilvorlagen des Autors
(app/write/styles.py) und das Ende des vorigen Kapitels im Originaltext.
Das ganze Manuskript passt nicht in den Kontext (docs/bewertung.md, Abschnitt 4); deshalb diese Auswahl.
Das Modell schreibt freien Text (kein JSON) im Format des Papyrus-Exports: Titelzeile, Leerzeile, je Absatz eine
Zeile, Szenenwechsel als ***.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import asdict, dataclass, field
from typing import Any

from app.answer.retrieve import _ngrams, mentioned_figures
from app.bible.extract import ChatClient
from app.bible.graph import graph_data
from app.llm.client import LLMError, LLMResult
from app.search.passages import chapter_paragraphs
from app.summary.store import for_answers
from app.write import styles as style_store

PROMPT_VERSION = "entwurf-2"  # 2: Stilvorlagen
PURPOSE = "entwurf"
LENGTHS = {"kurz": 1500, "mittel": 3000, "lang": 5000}  # Wörter, ungefähr
TEMPERATURE = 0.7
# Zeichenbudgets, zusammen grob 15.000 Tokens Eingabe. Mit Entwurf und Denkphase bleibt das im KV-residenten
# Kontext von strata (32.768 Tokens), siehe docs/bewertung.md, Abschnitt 4.
SUMMARIES_MAX = 24_000
PREVIOUS_MAX = 20_000
PREVIOUS_MIN = 8_000  # so viel vom vorigen Kapitel bleibt auch mit drei Stilvorlagen (die vom selben Budget zehren)
BIBLE_MAX = 12_000
MAX_FIGURES = 12
EVENTS_PER_FIGURE = 4

SYSTEM = """Du schreibst als Co-Autor den Entwurf für das nächste Kapitel eines deutschsprachigen Romans.
Der Autor entscheidet, was davon bleibt.

Regeln:
- Setze die Vorgaben des Autors um, in ihrer Reihenfolge, wenn sie eine nennen. Keine Wendungen, die den Vorgaben
  widersprechen, und keine großen Ereignisse, die sie nicht verlangen.
- Bleib im Einklang mit der bisherigen Handlung und der Story-Bibel: Namen, Beziehungen, Merkmale, Orte. Eine Figur
  weiß nur, was sie nach der bisherigen Handlung wissen kann. Angaben „unbestätigt“ sind Vorschläge, die der Autor noch
  nicht geprüft hat: nutze sie, aber lehne dich nicht darauf.
- Übernimm Erzählperspektive, Tempus und Ton aus dem Ende des vorigen Kapitels, außer die Hinweise verlangen etwas
  anderes.
- Gibt es Stilvorlagen, richte Satzlänge, Rhythmus, Wortwahl, Dialogführung und Erzählhaltung an ihnen aus; für den
  Stil gehen sie dem vorigen Kapitel vor. Aus den Stilvorlagen keine Handlung, keine Namen und keine Sätze übernehmen.
- Neue Figuren nur, wenn die Vorgaben sie brauchen, und dann als Nebenfiguren.
- Zeige statt zu erklären. Wörtliche Rede mit deutschen Anführungszeichen „…“.
- Ausgabe: nur der Kapiteltext. Erste Zeile der Titel, dann eine Leerzeile, dann die Absätze, je Absatz eine Zeile.
  Ein Szenenwechsel ist eine eigene Zeile mit ***. Keine Überschriften, kein Markdown, keine Anmerkungen."""


class DraftError(Exception):
    """Entwurf konnte nicht geschrieben werden (Modell nicht erreichbar, leere Antwort)."""


@dataclass
class Brief:
    """Vorgaben des Autors. after: Kapitelnummer, nach der der Entwurf spielt (None: nach dem letzten Kapitel)."""
    brief: str
    title: str = ""
    style: str = ""
    length: str = "mittel"
    after: int | None = None
    styles: list[int] = field(default_factory=list)  # Stilvorlagen, höchstens style_store.MAX_STYLES

    def words(self) -> int:
        return LENGTHS.get(self.length, LENGTHS["mittel"])


@dataclass
class Context:
    after: int | None = None
    after_title: str = ""
    figures: list[dict[str, Any]] = field(default_factory=list)  # id, name
    places: list[str] = field(default_factory=list)
    bible: list[str] = field(default_factory=list)
    summaries: list[dict[str, Any]] = field(default_factory=list)  # ordinal, title, text, stale
    summaries_missing: list[int] = field(default_factory=list)  # Kapitel ohne Übersicht oder aus Platzgründen weg
    previous: list[str] = field(default_factory=list)
    previous_cut: bool = False
    styles: list[dict[str, Any]] = field(default_factory=list)  # id, name, note, text
    styles_missing: list[int] = field(default_factory=list)  # gewählt, aber inzwischen gelöscht

    def info(self) -> dict[str, Any]:
        """Was das Modell liest, ohne den Text selbst: für die Oberfläche und für draft.context."""
        return {
            "after": self.after, "after_title": self.after_title, "figures": self.figures, "places": self.places,
            "bible_lines": len(self.bible), "bible_chars": sum(len(b) for b in self.bible),
            "summaries": [s["ordinal"] for s in self.summaries],
            "summaries_stale": [s["ordinal"] for s in self.summaries if s["stale"]],
            "summaries_missing": self.summaries_missing,
            "summaries_chars": sum(len(s["text"]) for s in self.summaries),
            "previous_paragraphs": len(self.previous), "previous_chars": sum(len(p) for p in self.previous),
            "previous_cut": self.previous_cut,
            "styles": [{"id": t["id"], "name": t["name"], "chars": len(t["text"])} for t in self.styles],
            "styles_missing": self.styles_missing,
        }


def _last_ordinal(conn: sqlite3.Connection) -> int | None:
    return conn.execute("SELECT max(ordinal) FROM chapter").fetchone()[0]


def _places(conn: sqlite3.Connection, text: str) -> list[sqlite3.Row]:
    keys = _ngrams(text.split())
    if not keys:
        return []
    marks = ",".join("?" * len(keys))
    return conn.execute(
        f"SELECT DISTINCT p.id, p.name, p.description, p.status FROM place_alias a JOIN place p ON p.id = a.place_id "
        f"WHERE a.chapter_id IS NULL AND p.status <> 'rejected' AND a.alias_key IN ({marks}) ORDER BY p.name",
        sorted(keys)).fetchall()


def _mark(status: str) -> str:
    return "" if status == "confirmed" else " (unbestätigt)"


def bible_lines(conn: sqlite3.Connection, figure_ids: list[int], places: list[sqlite3.Row],
                until: int | None) -> list[str]:
    """Story-Bibel der genannten Figuren im Stand bis Kapitel until: Beschreibung, Merkmale, Beziehungen, letzte
    Ereignisse; dazu die genannten Orte. Bestätigtes und Vorschläge, Vorschläge gekennzeichnet; Verworfenes nie."""
    lines: list[str] = []
    graph = graph_data(conn, until=until, include_proposed=True, include_isolated=True)
    names = {n["id"]: n["name"] for n in graph["nodes"]}
    for fid in figure_ids:
        fig = conn.execute("SELECT id, name, description, status FROM figure WHERE id = ?", (fid,)).fetchone()
        if fig is None:
            continue
        names.setdefault(fid, fig["name"])
        aliases = [a[0] for a in conn.execute(
            "SELECT alias FROM figure_alias WHERE figure_id = ? AND chapter_id IS NULL AND alias <> ? ORDER BY id",
            (fid, fig["name"]))]
        head = f"{fig['name']}{_mark(fig['status'])}"
        if aliases:
            head += f", auch {', '.join(aliases)}"
        lines.append(head + (f": {fig['description']}" if fig["description"] else ""))
        for x in conn.execute(
                "SELECT x.attribute, x.value, x.status FROM fact x WHERE x.figure_id = ? AND x.status <> 'rejected' "
                "AND EXISTS (SELECT 1 FROM world_evidence e JOIN chapter c ON c.id = e.chapter_id "
                "            WHERE e.fact_id = x.id AND (? IS NULL OR c.ordinal <= ?)) ORDER BY x.attribute",
                (fid, until, until)):
            lines.append(f"  {x['attribute']}: {x['value']}{_mark(x['status'])}")
        for e in graph["edges"]:
            if fid in (e["source"], e["target"]) and e["source"] in names and e["target"] in names:
                when = "" if e["state"] == "aktiv" else ", vorbei"
                lines.append(f"  {names[e['source']]} ist {e['kind']} von {names[e['target']]}"
                             f"{when}{_mark(e['status'])}")
        events = conn.execute(
            "SELECT v.summary, c.ordinal, v.status FROM event v JOIN chapter c ON c.id = v.chapter_id "
            "JOIN event_figure ef ON ef.event_id = v.id WHERE ef.figure_id = ? AND v.status <> 'rejected' "
            "AND (? IS NULL OR c.ordinal <= ?) ORDER BY c.ordinal DESC, v.paragraph DESC LIMIT ?",
            (fid, until, until, EVENTS_PER_FIGURE)).fetchall()
        for v in reversed(events):
            lines.append(f"  Kapitel {v['ordinal']}: {v['summary']}{_mark(v['status'])}")
    for p in places:
        lines.append(f"Ort {p['name']}{_mark(p['status'])}" + (f": {p['description']}" if p["description"] else ""))
    lines = list(dict.fromkeys(lines))  # eine Beziehung zwischen zwei genannten Figuren nur einmal
    out, used = [], 0
    for line in lines:
        if used + len(line) > BIBLE_MAX:
            break
        out.append(line)
        used += len(line) + 1
    return out


def build_context(conn: sqlite3.Connection, brief: Brief) -> Context:
    last = _last_ordinal(conn)
    after = brief.after if brief.after is not None else last
    ctx = Context(after=after)
    probe = " ".join((brief.title, brief.brief, brief.style))
    figure_ids = mentioned_figures(conn, probe)[:MAX_FIGURES]
    ctx.figures = [{"id": r["id"], "name": r["name"]} for r in conn.execute(
        f"SELECT id, name FROM figure WHERE id IN ({','.join('?' * len(figure_ids))})", figure_ids)] if figure_ids else []
    places = _places(conn, probe)
    ctx.places = [p["name"] for p in places]
    ctx.bible = bible_lines(conn, figure_ids, places, after)
    chosen_styles = list(dict.fromkeys(brief.styles))[:style_store.MAX_STYLES]
    ctx.styles = style_store.get_many(conn, chosen_styles)
    ctx.styles_missing = [i for i in chosen_styles if i not in {t["id"] for t in ctx.styles}]
    if after is None:
        return ctx

    # Kapitelübersichten bis „after“; passen nicht alle, gehen die jüngsten mit (die Zeit vor dem Entwurf zählt mehr)
    available = for_answers(conn, after)
    chosen, used = [], 0
    for s in reversed(available):
        if used + len(s["text"]) > SUMMARIES_MAX:
            break
        chosen.append(s)
        used += len(s["text"])
    ctx.summaries = list(reversed(chosen))
    have = {s["ordinal"] for s in ctx.summaries}
    ctx.summaries_missing = [r[0] for r in conn.execute(
        "SELECT ordinal FROM chapter WHERE ordinal <= ? ORDER BY ordinal", (after,)) if r[0] not in have]

    # Ende des vorigen Kapitels im Originaltext: Stil, Perspektive und der Moment, an dem es weitergeht
    row = conn.execute("SELECT title, text FROM chapter WHERE ordinal = ?", (after,)).fetchone()
    if row is not None:
        ctx.after_title = row["title"]
        paragraphs = chapter_paragraphs(row["text"])
        budget = max(PREVIOUS_MIN, PREVIOUS_MAX - sum(len(t["text"]) for t in ctx.styles))
        kept, used = [], 0
        for p in reversed(paragraphs):
            if used + len(p) > budget and kept:
                break
            kept.append(p)
            used += len(p) + 1
        ctx.previous = list(reversed(kept))
        ctx.previous_cut = len(kept) < len(paragraphs)
    return ctx


def build_prompt(brief: Brief, ctx: Context) -> str:
    parts = []
    if ctx.bible:
        parts.append("Story-Bibel der Figuren und Orte aus den Vorgaben, Stand bis zum vorigen Kapitel:\n"
                     + "\n".join(ctx.bible))
    if ctx.summaries:
        parts.append("Bisherige Handlung (Kapitelübersichten, kein Originaltext):\n\n" + "\n\n".join(
            f"[K{s['ordinal']}] Kapitel {s['ordinal']} „{s['title']}“"
            + (" (veraltet)" if s["stale"] else "") + f"\n{s['text']}" for s in ctx.summaries))
    if ctx.styles:
        parts.append("Stilvorlagen des Autors (nur für den Stil, nicht für den Inhalt):\n\n" + "\n\n".join(
            f"[Stilvorlage {n}: {t['name']}" + (f", {t['note']}" if t["note"] else "") + f"]\n{t['text']}"
            for n, t in enumerate(ctx.styles, start=1)))
    if ctx.previous:
        cut = ", Anfang weggelassen" if ctx.previous_cut else ""
        parts.append(f"Ende des vorigen Kapitels (Kapitel {ctx.after} „{ctx.after_title}“{cut}), Originaltext:\n\n"
                     + "\n".join(ctx.previous))
    number = (ctx.after or 0) + 1
    wishes = [f"Vorgaben des Autors für das neue Kapitel {number}:"]
    if brief.title.strip():
        wishes.append(f"Titel: {brief.title.strip()}")
    wishes.append(f"Was geschehen soll:\n{brief.brief.strip()}")
    if brief.style.strip():
        wishes.append(f"Stil und Hinweise:\n{brief.style.strip()}")
    wishes.append(f"Länge: etwa {brief.words():,} Wörter.".replace(",", "."))
    parts.append("\n".join(wishes))
    return "\n\n---\n\n".join(parts)


_FENCE = re.compile(r"^```\w*\s*$")


def clean_text(text: str) -> str:
    """Kapiteltext aus der Antwort: Codezäune und Markdown-Überschriftzeichen weg, Zeilenenden vereinheitlicht,
    Absätze durch genau eine Zeile getrennt, *** als eigene Zeile mit Leerzeilen davor und danach."""
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
    lines = [line for line in lines if not _FENCE.match(line.strip())]
    out: list[str] = []
    for line in lines:
        stripped = re.sub(r"^#+\s*", "", line.strip())
        if not stripped:
            continue
        if re.fullmatch(r"[*\-_=~#•]( ?[*\-_=~#•]){2,}", stripped):
            out += ["", "***", ""]
            continue
        out.append(stripped)
    if out and out[0]:
        out.insert(1, "")  # Leerzeile nach dem Titel
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def word_count(text: str) -> int:
    return len([w for w in text.split() if w != "***"])


@dataclass
class Draft:
    text: str
    truncated: bool
    call_id: int
    duration_ms: int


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


def max_tokens(brief: Brief) -> int:
    """Deutsch braucht grob 1,6 Tokens je Wort; dazu Raum für die Denkphase des Modells."""
    return min(24_000, int(brief.words() * 2) + 8_000)


def write_draft(conn: sqlite3.Connection, client: ChatClient, *, model: str, brief: Brief, ctx: Context) -> Draft:
    user = build_prompt(brief, ctx)
    try:
        answer = client.chat(SYSTEM, user, max_tokens=max_tokens(brief), temperature=TEMPERATURE)
    except LLMError as exc:
        _log_call(conn, model, len(user), None, str(exc))
        raise DraftError(str(exc)) from None
    call_id = _log_call(conn, model, len(user), answer, None)
    text = clean_text(answer.text or "")
    if not text:
        raise DraftError("Das Modell hat keinen Text geliefert"
                         + (" (Längengrenze in der Denkphase erreicht)" if answer.finish_reason == "length" else ""))
    return Draft(text, answer.finish_reason == "length", call_id, answer.duration_ms)


def brief_from_json(data: dict[str, Any]) -> Brief:
    return Brief(**{k: data[k] for k in ("brief", "title", "style", "length", "after", "styles") if k in data})


def brief_json(brief: Brief) -> dict[str, Any]:
    return asdict(brief)
