"""Orte, Ereignisse und Merkmale in SQLite: Vorschläge übernehmen, Entscheidungen des Autors, Widersprüche.

Grundsätze wie in app/bible/store.py:
- Jede Angabe braucht ein Zitat, das wörtlich im Kapitel steht, sonst wird sie verworfen (gezählt in „dropped“).
- Wird ein Kapitel neu gelesen, fallen seine Belege und vorgeschlagenen Ereignisse weg. Was der Autor bestätigt oder
  verworfen hat, bleibt.
- Widersprüche erkennt der Code, nicht das Modell: verschiedene Werte desselben festen Merkmals einer Figur.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from app.bible.quotes import comparable, is_descriptor, locate, name_key
from app.bible.store import STATUSES, NameTaken, NotFound, _find, _transaction, _usable
from app.bible.world import ATTRIBUTES, PROMPT_VERSION, WorldExtraction
from app.search.passages import chapter_paragraphs

_NOW = "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"

# Gleiches Merkmal, andere Bezeichnung des Modells → ein Schlüssel
_SYNONYMS = {name_key(k): name_key(v) for k, v in {
    "Augen": "Augenfarbe", "Farbe der Augen": "Augenfarbe", "Haare": "Haarfarbe", "Haar": "Haarfarbe",
    "Farbe der Haare": "Haarfarbe", "Körpergröße": "Größe", "Figur": "Statur", "Körperbau": "Statur",
    "Herkunftsort": "Herkunft", "Heimat": "Herkunft", "Nationalität": "Herkunft", "Geburtsdatum": "Geburtstag",
    "Wohnsitz": "Wohnort", "Arbeit": "Beruf", "Tätigkeit": "Beruf", "Kennzeichen": "Besonderes Kennzeichen",
}.items()}
_DISPLAY = {name_key(a): a for a in ATTRIBUTES}
# Merkmale, die sich im Lauf einer Geschichte ändern dürfen: verschiedene Werte sind dort kein Widerspruch
CHANGEABLE = frozenset(name_key(a) for a in (
    "Alter", "Wohnort", "Beruf", "Familienstand", "Aufenthaltsort", "Rang", "Titel", "Zustand", "Gesundheit",
    "Stimmung", "Kleidung", "Haarlänge", "Frisur", "Gewicht", "Besitz", "Amt"))


def attribute_key(attribute: str) -> str:
    key = name_key(attribute)
    return _SYNONYMS.get(key, key)


def attribute_label(attribute: str) -> str:
    return _DISPLAY.get(attribute_key(attribute), attribute.strip())


def compatible(a: str, b: str) -> bool:
    """Zwei Werte widersprechen sich nicht, wenn einer im anderen steckt („grün“ und „grüne Augen“, „braun“ und
    „dunkelbraun“). Mehr Sprachverstand hat der Code nicht; im Zweifel warnt er und der Autor entscheidet."""
    ka, kb = name_key(a), name_key(b)
    return ka in kb or kb in ka


# --- Lesestand --------------------------------------------------------------------------------

def is_stale(conn: sqlite3.Connection, chapter_id: int) -> bool:
    row = conn.execute(
        "SELECT w.chapter_id IS NULL OR w.content_hash <> c.content_hash OR w.prompt_version <> ? "
        "OR w.status = 'error' FROM chapter c LEFT JOIN world_reading w ON w.chapter_id = c.id WHERE c.id = ?",
        (PROMPT_VERSION, chapter_id)).fetchone()
    return bool(row and row[0])


def record_error(conn: sqlite3.Connection, chapter_id: int, content_hash: str, error: str) -> None:
    with _transaction(conn):
        conn.execute(
            "INSERT INTO world_reading (chapter_id, content_hash, prompt_version, status, error) "
            "VALUES (?, ?, ?, 'error', ?) ON CONFLICT (chapter_id) DO UPDATE SET content_hash = excluded.content_hash, "
            "prompt_version = excluded.prompt_version, status = 'error', error = excluded.error, "
            "read_at = excluded.read_at", (chapter_id, content_hash, PROMPT_VERSION, error))


def counts(conn: sqlite3.Connection) -> dict[str, dict[str, int]]:
    out = {t: {s: 0 for s in STATUSES} for t in ("place", "event", "fact")}
    for table in out:
        for status, n in conn.execute(f"SELECT status, count(*) FROM {table} GROUP BY status"):
            out[table][status] = n
    return out


# --- Vorschläge übernehmen --------------------------------------------------------------------

def _find_place(conn: sqlite3.Connection, names: list[str], chapter_id: int | None) -> int | None:
    for name in names:
        row = conn.execute(
            "SELECT place_id FROM place_alias WHERE alias_key = ? AND (chapter_id IS NULL OR chapter_id IS ?) "
            "ORDER BY chapter_id IS NULL LIMIT 1", (name_key(name), chapter_id)).fetchone()
        if row:
            return row[0]
    return None


def _place(conn: sqlite3.Connection, chapter_id: int, name: str, aliases: list[str], description: str = "") -> int:
    names = [n for n in [name, *aliases] if len(name_key(n)) >= 2]
    place_id = _find_place(conn, names, chapter_id)
    if place_id is None:
        place_id = conn.execute("INSERT INTO place (name, description) VALUES (?, ?)", (name, description)).lastrowid
    elif description:
        conn.execute("UPDATE place SET description = ? WHERE id = ? AND description = ''", (description, place_id))
    for n in names:
        scope = chapter_id if is_descriptor(n) else None
        conn.execute("INSERT OR IGNORE INTO place_alias (place_id, alias, alias_key, chapter_id) VALUES (?, ?, ?, ?)",
                     (place_id, n, name_key(n), scope))
    return place_id


def _world_evidence(conn: sqlite3.Connection, chapter_id: int, paragraph: int, quote: str, note: str, *,
                    place_id: int | None = None, fact_id: int | None = None, call_id: int | None = None) -> None:
    exists = conn.execute("SELECT 1 FROM world_evidence WHERE chapter_id = ? AND paragraph = ? AND quote = ? "
                          "AND place_id IS ? AND fact_id IS ?", (chapter_id, paragraph, quote, place_id, fact_id))
    if not exists.fetchone():
        conn.execute("INSERT INTO world_evidence (chapter_id, paragraph, quote, note, place_id, fact_id, llm_call_id) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)", (chapter_id, paragraph, quote, note, place_id, fact_id, call_id))


def _fact(conn: sqlite3.Connection, figure_id: int, attribute: str, value: str, status: str = "proposed") -> int:
    akey, vkey = attribute_key(attribute), name_key(value)
    row = conn.execute("SELECT id FROM fact WHERE figure_id = ? AND attribute_key = ? AND value_key = ?",
                       (figure_id, akey, vkey)).fetchone()
    if row:
        return row[0]
    return conn.execute("INSERT INTO fact (figure_id, attribute, attribute_key, value, value_key, status) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (figure_id, attribute_label(attribute), akey, value.strip(), vkey, status)).lastrowid


def cleanup(conn: sqlite3.Connection) -> None:
    """Vorschläge ohne Beleg entfernen. Ein Ort bleibt auch, solange ein Ereignis auf ihn verweist."""
    conn.execute("DELETE FROM fact WHERE status = 'proposed' "
                 "AND NOT EXISTS (SELECT 1 FROM world_evidence e WHERE e.fact_id = fact.id)")
    conn.execute("DELETE FROM place WHERE status = 'proposed' "
                 "AND NOT EXISTS (SELECT 1 FROM world_evidence e WHERE e.place_id = place.id) "
                 "AND NOT EXISTS (SELECT 1 FROM event v WHERE v.place_id = place.id)")


def apply_world(conn: sqlite3.Connection, chapter_id: int, content_hash: str,
                extraction: WorldExtraction) -> dict[str, int] | None:
    """Vorschläge eines Kapitels übernehmen. None, wenn sich das Kapitel inzwischen geändert hat."""
    with _transaction(conn):
        row = conn.execute("SELECT text, content_hash FROM chapter WHERE id = ?", (chapter_id,)).fetchone()
        if row is None or row["content_hash"] != content_hash:
            return None
        paragraphs = chapter_paragraphs(row["text"])
        conn.execute("DELETE FROM world_evidence WHERE chapter_id = ?", (chapter_id,))
        conn.execute("DELETE FROM event WHERE chapter_id = ? AND status = 'proposed'", (chapter_id,))
        kept = conn.execute("SELECT summary_key, quote FROM event WHERE chapter_id = ?", (chapter_id,)).fetchall()
        kept_keys = {k["summary_key"] for k in kept} | {comparable(k["quote"]) for k in kept}
        places, events, facts, dropped = set(), 0, set(), extraction.skipped

        for p in extraction.places:
            paragraph = locate(p.quote, paragraphs)
            if paragraph is None or len(name_key(p.name)) < 2:
                dropped += 1
                continue
            place_id = _place(conn, chapter_id, p.name, p.aliases, p.description)
            _world_evidence(conn, chapter_id, paragraph, p.quote, p.description, place_id=place_id, call_id=p.call_id)
            places.add(place_id)

        for f in extraction.facts:
            paragraph = locate(f.quote, paragraphs)
            figure_id = _find(conn, [f.figure], chapter_id) if _usable(f.figure) else None
            if paragraph is None or figure_id is None or not name_key(f.attribute) or not name_key(f.value):
                dropped += 1
                continue
            fact_id = _fact(conn, figure_id, f.attribute, f.value)
            _world_evidence(conn, chapter_id, paragraph, f.quote, f"{attribute_label(f.attribute)}: {f.value}",
                            fact_id=fact_id, call_id=f.call_id)
            facts.add(fact_id)

        for e in extraction.events:
            paragraph = locate(e.quote, paragraphs)
            if paragraph is None:
                dropped += 1
                continue
            key = name_key(e.summary)
            if key in kept_keys or comparable(e.quote) in kept_keys:
                continue  # der Autor hat über dieses Ereignis schon entschieden
            kept_keys |= {key, comparable(e.quote)}
            place_id = _place(conn, chapter_id, e.place, []) if len(name_key(e.place)) >= 2 else None
            figure_ids, others = [], []
            for name in e.figures:
                fid = _find(conn, [name], chapter_id) if _usable(name) else None
                if fid is None:
                    others.append(name)
                elif fid not in figure_ids:
                    figure_ids.append(fid)
            event_id = conn.execute(
                "INSERT INTO event (chapter_id, paragraph, summary, summary_key, story_time, place_id, others, quote, "
                "llm_call_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (chapter_id, paragraph, e.summary, key, e.story_time, place_id, ", ".join(others), e.quote,
                 e.call_id)).lastrowid
            conn.executemany("INSERT INTO event_figure (event_id, figure_id) VALUES (?, ?)",
                             [(event_id, fid) for fid in figure_ids])
            events += 1

        cleanup(conn)
        result = {"places": len(places), "events": events, "facts": len(facts), "dropped": dropped}
        conn.execute(
            "INSERT INTO world_reading (chapter_id, content_hash, prompt_version, status, error, places, events, facts, "
            "dropped, duration_ms) VALUES (?, ?, ?, 'ok', NULL, ?, ?, ?, ?, ?) ON CONFLICT (chapter_id) DO UPDATE SET "
            "content_hash = excluded.content_hash, prompt_version = excluded.prompt_version, status = 'ok', "
            "error = NULL, places = excluded.places, events = excluded.events, facts = excluded.facts, "
            "dropped = excluded.dropped, duration_ms = excluded.duration_ms, read_at = excluded.read_at",
            (chapter_id, content_hash, PROMPT_VERSION, result["places"], events, result["facts"], dropped,
             extraction.duration_ms))
        return result


# --- Figuren zusammenführen oder trennen (aufgerufen aus app/bible/store.py) ------------------

def move_figure_data(conn: sqlite3.Connection, source: int, target: int, chapter_ids: list[int] | None = None) -> None:
    """Merkmale und Ereignisse von source zu target. chapter_ids=None: alles (Zusammenführen), sonst nur, was in diesen
    Kapiteln belegt ist (Trennen). Läuft in der Transaktion des Aufrufers."""
    marks = ",".join("?" * len(chapter_ids)) if chapter_ids else ""
    for f in conn.execute("SELECT * FROM fact WHERE figure_id = ?", (source,)).fetchall():
        twin = conn.execute("SELECT id, status FROM fact WHERE figure_id = ? AND attribute_key = ? AND value_key = ?",
                            (target, f["attribute_key"], f["value_key"])).fetchone()
        if chapter_ids is None:
            if twin is None:
                conn.execute("UPDATE fact SET figure_id = ? WHERE id = ?", (target, f["id"]))
                continue
            conn.execute("UPDATE world_evidence SET fact_id = ? WHERE fact_id = ?", (twin["id"], f["id"]))
            if twin["status"] == "proposed" and f["status"] != "proposed":
                conn.execute("UPDATE fact SET status = ? WHERE id = ?", (f["status"], twin["id"]))
            conn.execute("DELETE FROM fact WHERE id = ?", (f["id"],))
            continue
        moving = conn.execute(f"SELECT count(*) FROM world_evidence WHERE fact_id = ? AND chapter_id IN ({marks})",
                              (f["id"], *chapter_ids)).fetchone()[0]
        if not moving:
            continue
        target_fact = twin["id"] if twin else _fact(conn, target, f["attribute"], f["value"], f["status"])
        conn.execute(f"UPDATE world_evidence SET fact_id = ? WHERE fact_id = ? AND chapter_id IN ({marks})",
                     (target_fact, f["id"], *chapter_ids))
    if chapter_ids is None:
        conn.execute("INSERT OR IGNORE INTO event_figure (event_id, figure_id) "
                     "SELECT event_id, ? FROM event_figure WHERE figure_id = ?", (target, source))
        conn.execute("DELETE FROM event_figure WHERE figure_id = ?", (source,))
    elif chapter_ids:
        scope = f"event_id IN (SELECT id FROM event WHERE chapter_id IN ({marks}))"
        conn.execute(f"INSERT OR IGNORE INTO event_figure (event_id, figure_id) "
                     f"SELECT event_id, ? FROM event_figure WHERE figure_id = ? AND {scope}",
                     (target, source, *chapter_ids))
        conn.execute(f"DELETE FROM event_figure WHERE figure_id = ? AND {scope}", (source, *chapter_ids))
    conn.execute("DELETE FROM contradiction_ok WHERE figure_id IN (?, ?)", (source, target))
    cleanup(conn)


# --- Entscheidungen des Autors ----------------------------------------------------------------

def set_status(conn: sqlite3.Connection, table: str, item_id: int, status: str) -> None:
    if table not in ("place", "event", "fact") or status not in STATUSES:
        raise ValueError(f"unbekannt: {table}/{status}")
    with _transaction(conn):
        cur = conn.execute(f"UPDATE {table} SET status = ?, updated_at = {_NOW} WHERE id = ?", (status, item_id))
        if not cur.rowcount:
            raise NotFound(f"{table} {item_id}")


def edit_event(conn: sqlite3.Connection, event_id: int, *, summary: str | None = None,
               story_time: str | None = None) -> None:
    """Text oder Zeitangabe eines Ereignisses ändern. Eine Änderung ist eine Entscheidung: das Ereignis gilt danach
    als bestätigt und übersteht erneutes Lesen."""
    with _transaction(conn):
        row = conn.execute("SELECT summary, story_time FROM event WHERE id = ?", (event_id,)).fetchone()
        if row is None:
            raise NotFound(f"event {event_id}")
        new_summary = row["summary"] if summary is None else summary.strip()
        if not name_key(new_summary):
            raise ValueError("Das Ereignis braucht einen Text")
        new_time = row["story_time"] if story_time is None else story_time.strip()
        conn.execute(f"UPDATE event SET summary = ?, summary_key = ?, story_time = ?, status = 'confirmed', "
                     f"updated_at = {_NOW} WHERE id = ?", (new_summary, name_key(new_summary), new_time, event_id))


def rename_place(conn: sqlite3.Connection, place_id: int, name: str) -> None:
    name = name.strip()
    if len(name_key(name)) < 2:
        raise ValueError("Kein brauchbarer Name")
    with _transaction(conn):
        if not conn.execute("SELECT 1 FROM place WHERE id = ?", (place_id,)).fetchone():
            raise NotFound(f"place {place_id}")
        other = conn.execute("SELECT p.id, p.name FROM place_alias a JOIN place p ON p.id = a.place_id "
                             "WHERE a.alias_key = ? AND a.chapter_id IS NULL AND p.id <> ?",
                             (name_key(name), place_id)).fetchone()
        if other:
            raise NameTaken(other["id"], other["name"])
        conn.execute(f"UPDATE place SET name = ?, updated_at = {_NOW} WHERE id = ?", (name, place_id))
        conn.execute("INSERT OR IGNORE INTO place_alias (place_id, alias, alias_key) VALUES (?, ?, ?)",
                     (place_id, name, name_key(name)))


def merge_places(conn: sqlite3.Connection, source_id: int, target_id: int) -> None:
    """source in target aufgehen lassen: Namen, Belege und Ereignisse wandern mit, source verschwindet."""
    if source_id == target_id:
        raise ValueError("Ein Ort kann nicht mit sich selbst zusammengeführt werden")
    with _transaction(conn):
        rows = {r["id"]: r for r in conn.execute("SELECT * FROM place WHERE id IN (?, ?)", (source_id, target_id))}
        if len(rows) < 2:
            raise NotFound("Ort nicht gefunden")
        for a in conn.execute("SELECT * FROM place_alias WHERE place_id = ?", (source_id,)).fetchall():
            clash = conn.execute("SELECT 1 FROM place_alias WHERE place_id = ? AND alias_key = ? AND chapter_id IS ?",
                                 (target_id, a["alias_key"], a["chapter_id"])).fetchone()
            if clash:
                conn.execute("DELETE FROM place_alias WHERE id = ?", (a["id"],))
            else:
                conn.execute("UPDATE place_alias SET place_id = ? WHERE id = ?", (target_id, a["id"]))
        conn.execute("UPDATE world_evidence SET place_id = ? WHERE place_id = ?", (target_id, source_id))
        conn.execute("UPDATE event SET place_id = ? WHERE place_id = ?", (target_id, source_id))
        if not rows[target_id]["description"] and rows[source_id]["description"]:
            conn.execute("UPDATE place SET description = ? WHERE id = ?", (rows[source_id]["description"], target_id))
        if rows[target_id]["status"] == "proposed" and rows[source_id]["status"] == "confirmed":
            conn.execute("UPDATE place SET status = 'confirmed' WHERE id = ?", (target_id,))
        conn.execute("DELETE FROM place WHERE id = ?", (source_id,))
        conn.execute(f"UPDATE place SET updated_at = {_NOW} WHERE id = ?", (target_id,))


# --- Widersprüche -----------------------------------------------------------------------------

def _evidence(conn: sqlite3.Connection, column: str, item_id: int) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(
        "SELECT e.id, e.chapter_id, c.ordinal AS chapter_ordinal, c.title AS chapter_title, e.paragraph, e.quote, "
        f"e.note FROM world_evidence e JOIN chapter c ON c.id = e.chapter_id WHERE e.{column} = ? "
        "ORDER BY c.ordinal, e.paragraph", (item_id,))]


def _values_key(facts: list[sqlite3.Row]) -> str:
    return "|".join(sorted({f["value_key"] for f in facts}))


def contradictions(conn: sqlite3.Connection, figure_id: int | None = None) -> list[dict[str, Any]]:
    """Feste Merkmale einer Figur mit Werten, die nicht zueinander passen. Verworfene Werte und verworfene Figuren
    zählen nicht; was der Autor als „kein Widerspruch“ erklärt hat, auch nicht (solange die Werte gleich bleiben)."""
    rows = conn.execute(
        "SELECT x.*, f.name AS figure_name FROM fact x JOIN figure f ON f.id = x.figure_id "
        "WHERE x.status <> 'rejected' AND f.status <> 'rejected' AND (? IS NULL OR x.figure_id = ?) "
        "ORDER BY f.name, x.attribute_key, x.id", (figure_id, figure_id)).fetchall()
    groups: dict[tuple[int, str], list[sqlite3.Row]] = {}
    for r in rows:
        if r["attribute_key"] not in CHANGEABLE:
            groups.setdefault((r["figure_id"], r["attribute_key"]), []).append(r)
    accepted = {(r["figure_id"], r["attribute_key"]): r["values_key"]
                for r in conn.execute("SELECT * FROM contradiction_ok")}
    out = []
    for (fid, akey), facts in groups.items():
        if not any(not compatible(a["value"], b["value"]) for i, a in enumerate(facts) for b in facts[i + 1:]):
            continue
        if accepted.get((fid, akey)) == _values_key(facts):
            continue
        out.append({
            "figure_id": fid, "figure_name": facts[0]["figure_name"], "attribute_key": akey,
            "attribute": facts[0]["attribute"],
            "values": [{"fact_id": f["id"], "value": f["value"], "status": f["status"],
                        "evidence": _evidence(conn, "fact_id", f["id"])} for f in facts],
        })
    out.sort(key=lambda c: min((e["chapter_ordinal"] for v in c["values"] for e in v["evidence"]), default=0))
    return out


def accept_contradiction(conn: sqlite3.Connection, figure_id: int, attribute: str) -> None:
    """„Kein Widerspruch“: gilt für die jetzigen Werte."""
    akey = attribute_key(attribute)
    with _transaction(conn):
        facts = conn.execute("SELECT value_key FROM fact WHERE figure_id = ? AND attribute_key = ? "
                             "AND status <> 'rejected'", (figure_id, akey)).fetchall()
        if not facts:
            raise NotFound(f"Merkmal {attribute} von Figur {figure_id}")
        conn.execute("INSERT INTO contradiction_ok (figure_id, attribute_key, values_key) VALUES (?, ?, ?) "
                     "ON CONFLICT (figure_id, attribute_key) DO UPDATE SET values_key = excluded.values_key, "
                     "decided_at = excluded.decided_at", (figure_id, akey, _values_key(facts)))


def resolve_contradiction(conn: sqlite3.Connection, fact_id: int) -> None:
    """„Dieser Wert stimmt“: ihn bestätigen, die unverträglichen Werte desselben Merkmals verwerfen."""
    with _transaction(conn):
        fact = conn.execute("SELECT * FROM fact WHERE id = ?", (fact_id,)).fetchone()
        if fact is None:
            raise NotFound(f"fact {fact_id}")
        conn.execute(f"UPDATE fact SET status = 'confirmed', updated_at = {_NOW} WHERE id = ?", (fact_id,))
        for other in conn.execute("SELECT id, value FROM fact WHERE figure_id = ? AND attribute_key = ? AND id <> ?",
                                  (fact["figure_id"], fact["attribute_key"], fact_id)).fetchall():
            if not compatible(other["value"], fact["value"]):
                conn.execute(f"UPDATE fact SET status = 'rejected', updated_at = {_NOW} WHERE id = ?", (other["id"],))


# --- Abfragen für die Oberfläche --------------------------------------------------------------

def _status_where(status: str, column: str) -> tuple[str, tuple]:
    return {"open": (f"{column} <> 'rejected'", ()), "all": ("1", ())}.get(status, (f"{column} = ?", (status,)))


def place_list(conn: sqlite3.Connection, status: str = "open") -> list[dict[str, Any]]:
    where, args = _status_where(status, "p.status")
    rows = conn.execute(
        "SELECT p.id, p.name, p.status, p.description, "
        "(SELECT count(*) FROM world_evidence e WHERE e.place_id = p.id) AS evidence, "
        "(SELECT count(DISTINCT ch) FROM (SELECT e.chapter_id AS ch FROM world_evidence e WHERE e.place_id = p.id "
        " UNION SELECT v.chapter_id FROM event v WHERE v.place_id = p.id)) AS chapters, "
        "(SELECT min(c.ordinal) FROM chapter c WHERE c.id IN (SELECT e.chapter_id FROM world_evidence e "
        " WHERE e.place_id = p.id UNION SELECT v.chapter_id FROM event v WHERE v.place_id = p.id)) AS first_chapter, "
        "(SELECT count(*) FROM event v WHERE v.place_id = p.id AND v.status <> 'rejected') AS events "
        f"FROM place p WHERE {where} ORDER BY chapters DESC, evidence DESC, p.name", args).fetchall()
    aliases: dict[int, list[str]] = {}
    for a in conn.execute("SELECT a.place_id, a.alias, a.alias_key, p.name FROM place_alias a "
                          "JOIN place p ON p.id = a.place_id ORDER BY a.id"):
        if a["alias_key"] != name_key(a["name"]):
            aliases.setdefault(a["place_id"], []).append(a["alias"])
    return [{**dict(r), "aliases": aliases.get(r["id"], [])} for r in rows]


def event_list(conn: sqlite3.Connection, *, start: int | None = None, until: int | None = None,
               figure_id: int | None = None, place_id: int | None = None, status: str = "open") -> list[dict[str, Any]]:
    """Ereignisse in Buchreihenfolge, wahlweise für einen Kapitelbereich, eine Figur oder einen Ort."""
    where, args = _status_where(status, "v.status")
    rows = conn.execute(
        "SELECT v.id, v.chapter_id, c.ordinal AS chapter_ordinal, c.title AS chapter_title, v.paragraph, v.summary, "
        "v.story_time, v.place_id, p.name AS place_name, v.others, v.quote, v.status FROM event v "
        "JOIN chapter c ON c.id = v.chapter_id LEFT JOIN place p ON p.id = v.place_id "
        f"WHERE {where} AND (? IS NULL OR c.ordinal >= ?) AND (? IS NULL OR c.ordinal <= ?) "
        "AND (? IS NULL OR v.place_id = ?) "
        "AND (? IS NULL OR EXISTS (SELECT 1 FROM event_figure ef WHERE ef.event_id = v.id AND ef.figure_id = ?)) "
        "ORDER BY c.ordinal, v.paragraph, v.id",
        (*args, start, start, until, until, place_id, place_id, figure_id, figure_id)).fetchall()
    figures: dict[int, list[dict[str, Any]]] = {}
    ids = [r["id"] for r in rows]
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for ef in conn.execute(
                f"SELECT ef.event_id, f.id, f.name FROM event_figure ef JOIN figure f ON f.id = ef.figure_id "
                f"WHERE ef.event_id IN ({','.join('?' * len(chunk))}) ORDER BY f.name", chunk):
            figures.setdefault(ef["event_id"], []).append({"id": ef["id"], "name": ef["name"]})
    return [{**dict(r), "figures": figures.get(r["id"], []),
             "others": [o.strip() for o in r["others"].split(",") if o.strip()]} for r in rows]


def place_detail(conn: sqlite3.Connection, place_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT id, name, status, description FROM place WHERE id = ?", (place_id,)).fetchone()
    if row is None:
        raise NotFound(f"place {place_id}")
    names = [{"id": a["id"], "alias": a["alias"], "chapter_ordinal": a["ordinal"]} for a in conn.execute(
        "SELECT a.id, a.alias, a.alias_key, c.ordinal FROM place_alias a LEFT JOIN chapter c ON c.id = a.chapter_id "
        "WHERE a.place_id = ? ORDER BY a.id", (place_id,)) if a["alias_key"] != name_key(row["name"])]
    return {**dict(row), "aliases": [n["alias"] for n in names], "names": names,
            "evidence": _evidence(conn, "place_id", place_id),
            "events": event_list(conn, place_id=place_id, status="all")}


def figure_world(conn: sqlite3.Connection, figure_id: int) -> dict[str, Any]:
    """Merkmale (gruppiert nach Merkmal, mit Belegen), Widersprüche und Ereignisse einer Figur."""
    facts = [{**dict(f), "changeable": f["attribute_key"] in CHANGEABLE,
              "evidence": _evidence(conn, "fact_id", f["id"])} for f in conn.execute(
        "SELECT x.id, x.attribute, x.attribute_key, x.value, x.status, "
        "(SELECT min(c.ordinal) FROM world_evidence e JOIN chapter c ON c.id = e.chapter_id WHERE e.fact_id = x.id) "
        "AS first_chapter FROM fact x WHERE x.figure_id = ? ORDER BY x.attribute, first_chapter", (figure_id,))]
    return {"facts": facts, "contradictions": contradictions(conn, figure_id),
            "events": event_list(conn, figure_id=figure_id, status="all")}


def facts_for_answers(conn: sqlite3.Connection, figure_ids: list[int], until: int | None) -> list[str]:
    """Bestätigte Merkmale der Figuren aus der Frage, mit Beleg bis Kapitel N, als Sätze für den Prompt."""
    if not figure_ids:
        return []
    marks = ",".join("?" * len(figure_ids))
    rows = conn.execute(
        "SELECT f.name, x.attribute, x.value, min(c.ordinal) AS first FROM fact x JOIN figure f ON f.id = x.figure_id "
        "JOIN world_evidence e ON e.fact_id = x.id JOIN chapter c ON c.id = e.chapter_id "
        f"WHERE x.status = 'confirmed' AND x.figure_id IN ({marks}) AND (? IS NULL OR c.ordinal <= ?) "
        "GROUP BY x.id ORDER BY f.name, x.attribute, first", (*figure_ids, until, until)).fetchall()
    return [f"{r['name']}: {r['attribute']} {r['value']} (ab Kapitel {r['first']})." for r in rows]
