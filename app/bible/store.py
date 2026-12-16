"""Story-Bibel in SQLite: Vorschläge des Modells übernehmen, prüfen, bestätigen, zusammenführen.

Grundsätze (Muster Vorschlag → Beleg → Bestätigung aus duke-knowha, stark vereinfacht):
- Jede Angabe braucht ein Zitat, das wörtlich im Kapitel steht. Sonst wird sie verworfen (gezählt in „dropped“).
- Figuren werden über ihre Namen wiedergefunden (figure_alias.alias_key), auch kapitelübergreifend.
- Wird ein Kapitel neu gelesen, fallen seine alten Belege weg. Vorschläge ohne Beleg verschwinden dann;
  was der Autor bestätigt oder verworfen hat, bleibt mit seinem Status erhalten.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from app.bible.extract import PROMPT_VERSION, TIMES, Extraction, Focus
from app.bible.quotes import comparable, is_descriptor, locate, name_key
from app.bible.world import PROMPT_VERSION as WORLD_VERSION
from app.search.passages import chapter_paragraphs

STATUSES = ("proposed", "confirmed", "rejected")
ROLES = ("haupt", "neben", "sonstige")  # Rolle einer Figur, vom Autor gesetzt; None: nicht eingeordnet
FIGURE_SORTS = ("frequency", "role", "name")
# Bezeichnungen, die keine Figur benennen (das Modell liefert sie trotz Anweisung gelegentlich als Alias)
_NOT_A_NAME = {name_key(w) for w in (
    "ich du er sie es wir ihr man mich dich ihn ihm ihnen uns euch sich jemand niemand alle beide "
    "der die das ein eine einer mann frau kind junge mädchen").split()}


class NotFound(LookupError):
    pass


@dataclass
class NameTaken(Exception):
    figure_id: int
    figure_name: str


@contextmanager
def _transaction(conn: sqlite3.Connection):
    try:
        yield
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


def _usable(alias: str) -> bool:
    key = name_key(alias)
    return len(key) >= 2 and key not in _NOT_A_NAME


# --- Lesestand der Kapitel --------------------------------------------------------------------

# Ein Kapitel wird in zwei Durchgängen gelesen: Figuren und Beziehungen (bible_reading, PROMPT_VERSION), danach Orte,
# Ereignisse und Merkmale (world_reading, WORLD_VERSION). Ein Kapitel ist aktuell, wenn beide aktuell sind.
_STALE = ("{t}.chapter_id IS NULL OR {t}.content_hash <> c.content_hash OR {t}.prompt_version <> ? "
          "OR {t}.status = 'error'")
_READINGS = ("FROM chapter c LEFT JOIN bible_reading b ON b.chapter_id = c.id "
             "LEFT JOIN world_reading w ON w.chapter_id = c.id")


def chapters_to_read(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Kapitel, bei denen ein Durchgang noch nie, mit anderem Text, mit anderem Prompt oder mit Fehler lief."""
    return conn.execute(
        f"SELECT c.id, c.ordinal, c.title {_READINGS} WHERE ({_STALE.format(t='b')}) OR ({_STALE.format(t='w')}) "
        "ORDER BY c.ordinal", (PROMPT_VERSION, WORLD_VERSION)).fetchall()


def figures_stale(conn: sqlite3.Connection, chapter_id: int) -> bool:
    row = conn.execute(f"SELECT {_STALE.format(t='b')} {_READINGS} WHERE c.id = ?",
                       (PROMPT_VERSION, chapter_id)).fetchone()
    return bool(row and row[0])


def overview(conn: sqlite3.Connection) -> dict[str, Any]:
    from app.bible import world_store
    rows = conn.execute(
        f"SELECT c.id, c.ordinal, c.title, c.content_hash, b.status AS b_status, b.content_hash AS b_hash, "
        "b.prompt_version AS b_version, b.error AS b_error, b.dropped AS b_dropped, b.duration_ms AS b_ms, "
        "w.status AS w_status, w.content_hash AS w_hash, w.prompt_version AS w_version, w.error AS w_error, "
        f"w.dropped AS w_dropped, w.duration_ms AS w_ms {_READINGS} ORDER BY c.ordinal").fetchall()
    chapters = {"total": len(rows), "current": 0, "outdated": 0, "errors": 0, "unread": 0, "dropped": 0,
                "duration_ms": None}
    errors = []
    for r in rows:
        ok_b = r["b_status"] == "ok" and r["b_hash"] == r["content_hash"] and r["b_version"] == PROMPT_VERSION
        ok_w = r["w_status"] == "ok" and r["w_hash"] == r["content_hash"] and r["w_version"] == WORLD_VERSION
        if "error" in (r["b_status"], r["w_status"]):
            chapters["errors"] += 1
        elif ok_b and ok_w:
            chapters["current"] += 1
        elif r["b_status"] is None and r["w_status"] is None:
            chapters["unread"] += 1
        else:
            chapters["outdated"] += 1
        for prefix, status in (("b", r["b_status"]), ("w", r["w_status"])):
            if status == "ok":
                chapters["dropped"] += r[f"{prefix}_dropped"] or 0
                if r[f"{prefix}_ms"] is not None:
                    chapters["duration_ms"] = (chapters["duration_ms"] or 0) + r[f"{prefix}_ms"]
        for label, status, error in (("Figuren", r["b_status"], r["b_error"]),
                                     ("Orte und Ereignisse", r["w_status"], r["w_error"])):
            if status == "error":
                errors.append({"chapter_id": r["id"], "ordinal": r["ordinal"], "title": r["title"],
                               "error": f"{label}: {error}"})
    counts = {t: {s: 0 for s in STATUSES} for t in ("figure", "relation")}
    for table in counts:
        for status, n in conn.execute(f"SELECT status, count(*) FROM {table} GROUP BY status"):
            counts[table][status] = n
    world = world_store.counts(conn)
    return {"chapters": chapters, "figures": counts["figure"], "relations": counts["relation"],
            "places": world["place"], "events": world["event"], "facts": world["fact"],
            "contradictions": len(world_store.contradictions(conn)), "chapter_errors": errors}


def record_error(conn: sqlite3.Connection, chapter_id: int, content_hash: str, error: str) -> None:
    """Fehler vermerken; die Belege aus einem früheren Lesen bleiben stehen."""
    with _transaction(conn):
        conn.execute(
            "INSERT INTO bible_reading (chapter_id, content_hash, prompt_version, status, error) "
            "VALUES (?, ?, ?, 'error', ?) ON CONFLICT (chapter_id) DO UPDATE SET content_hash = excluded.content_hash, "
            "prompt_version = excluded.prompt_version, status = 'error', error = excluded.error, "
            "read_at = excluded.read_at", (chapter_id, content_hash, PROMPT_VERSION, error))


# --- Vorschläge übernehmen --------------------------------------------------------------------

def _find(conn: sqlite3.Connection, names: list[str], chapter_id: int | None) -> int | None:
    """Figur zu einem der Namen. Eigennamen gelten überall, Bezeichnungen nur in ihrem Kapitel."""
    for name in names:
        row = conn.execute(
            "SELECT figure_id FROM figure_alias WHERE alias_key = ? AND (chapter_id IS NULL OR chapter_id IS ?) "
            "ORDER BY chapter_id IS NULL LIMIT 1", (name_key(name), chapter_id)).fetchone()
        if row:
            return row[0]
    return None


def _add_aliases(conn: sqlite3.Connection, figure_id: int, names: list[str], chapter_id: int | None) -> None:
    """chapter_id: Kapitel, in dem die Namen vorkamen. Bezeichnungen werden daran gebunden, Eigennamen nicht."""
    for name in names:
        if _usable(name):
            scope = chapter_id if is_descriptor(name) else None
            conn.execute("INSERT OR IGNORE INTO figure_alias (figure_id, alias, alias_key, chapter_id) "
                         "VALUES (?, ?, ?, ?)", (figure_id, name, name_key(name), scope))


def _figure(conn: sqlite3.Connection, chapter_id: int, name: str, aliases: list[str], description: str = "") -> int:
    """Vorhandene Figur zu einem der Namen, sonst eine neue (vorgeschlagen)."""
    names = [n for n in [name, *aliases] if _usable(n)]
    figure_id = _find(conn, names, chapter_id)
    if figure_id is None:
        figure_id = conn.execute("INSERT INTO figure (name, description) VALUES (?, ?)",
                                 (name, description)).lastrowid
    _add_aliases(conn, figure_id, names, chapter_id)
    return figure_id


def _evidence(conn: sqlite3.Connection, chapter_id: int, paragraph: int, quote: str, note: str, *,
              figure_id: int | None = None, relation_id: int | None = None, call_id: int | None = None,
              time: str | None = None) -> None:
    exists = conn.execute(
        "SELECT 1 FROM evidence WHERE chapter_id = ? AND paragraph = ? AND quote = ? "
        "AND figure_id IS ? AND relation_id IS ?", (chapter_id, paragraph, quote, figure_id, relation_id)).fetchone()
    if not exists:
        conn.execute("INSERT INTO evidence (chapter_id, paragraph, quote, note, figure_id, relation_id, llm_call_id, "
                     "time_aspect) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (chapter_id, paragraph, quote, note, figure_id, relation_id, call_id, time))


def _relation(conn: sqlite3.Connection, source: int, target: int, kind: str) -> int:
    key = name_key(kind)
    row = conn.execute("SELECT id FROM relation WHERE from_id = ? AND to_id = ? AND kind_key = ?",
                       (source, target, key)).fetchone()
    if row:
        return row[0]
    return conn.execute("INSERT INTO relation (from_id, to_id, kind, kind_key) VALUES (?, ?, ?, ?)",
                        (source, target, kind, key)).lastrowid


def cleanup(conn: sqlite3.Connection) -> None:
    """Vorschläge ohne Beleg entfernen. Bestätigtes und Verworfenes bleibt, auch ohne Beleg."""
    conn.execute("DELETE FROM relation WHERE status = 'proposed' "
                 "AND NOT EXISTS (SELECT 1 FROM evidence e WHERE e.relation_id = relation.id)")
    conn.execute("DELETE FROM figure WHERE status = 'proposed' "
                 "AND NOT EXISTS (SELECT 1 FROM evidence e WHERE e.figure_id = figure.id) "
                 "AND NOT EXISTS (SELECT 1 FROM relation r WHERE r.from_id = figure.id OR r.to_id = figure.id) "
                 "AND NOT EXISTS (SELECT 1 FROM fact x WHERE x.figure_id = figure.id)")


def apply_extraction(conn: sqlite3.Connection, chapter_id: int, content_hash: str,
                     extraction: Extraction, *, additive: bool = False) -> dict[str, int] | None:
    """Vorschläge eines Kapitels übernehmen. None, wenn sich das Kapitel inzwischen geändert hat (dann nichts
    schreiben, beim nächsten Lauf neu lesen).
    additive (gezielter Durchgang für eine Figur): nur hinzufügen. Die Belege des normalen Lesens bleiben, und der
    Lesestand des Kapitels ändert sich nicht. Ein späteres normales Lesen des Kapitels ersetzt auch diese Belege;
    was der Autor bis dahin bestätigt hat, bleibt."""
    with _transaction(conn):
        row = conn.execute("SELECT text, content_hash FROM chapter WHERE id = ?", (chapter_id,)).fetchone()
        if row is None or row["content_hash"] != content_hash:
            return None
        paragraphs = chapter_paragraphs(row["text"])
        if not additive:
            conn.execute("DELETE FROM evidence WHERE chapter_id = ?", (chapter_id,))
        figures, relations, dropped = set(), set(), extraction.skipped
        for f in extraction.figures:
            paragraph = locate(f.quote, paragraphs)
            if paragraph is None or not _usable(f.name):
                dropped += 1
                continue
            figure_id = _figure(conn, chapter_id, f.name, f.aliases, f.description)
            _evidence(conn, chapter_id, paragraph, f.quote, f.description, figure_id=figure_id, call_id=f.call_id)
            figures.add(figure_id)
        for r in extraction.relations:
            paragraph = locate(r.quote, paragraphs)
            if paragraph is None or not (_usable(r.source) and _usable(r.target)):
                dropped += 1
                continue
            source, target = _figure(conn, chapter_id, r.source, []), _figure(conn, chapter_id, r.target, [])
            if source == target:
                dropped += 1
                continue
            relation_id = _relation(conn, source, target, r.kind)
            _evidence(conn, chapter_id, paragraph, r.quote, r.kind, relation_id=relation_id, call_id=r.call_id,
                      time=r.time)
            relations.add(relation_id)
        counts = {"figures": len(figures), "relations": len(relations), "dropped": dropped}
        if additive:
            return counts
        cleanup(conn)
        conn.execute(
            "INSERT INTO bible_reading (chapter_id, content_hash, prompt_version, status, error, figures, relations, "
            "dropped, duration_ms) VALUES (?, ?, ?, 'ok', NULL, ?, ?, ?, ?) ON CONFLICT (chapter_id) DO UPDATE SET "
            "content_hash = excluded.content_hash, prompt_version = excluded.prompt_version, status = 'ok', "
            "error = NULL, figures = excluded.figures, relations = excluded.relations, dropped = excluded.dropped, "
            "duration_ms = excluded.duration_ms, read_at = excluded.read_at",
            (chapter_id, content_hash, PROMPT_VERSION, counts["figures"], counts["relations"], dropped,
             extraction.duration_ms))
        return counts


# --- Gezielter Durchgang für eine Figur ------------------------------------------------------

def _mentioned(text: str, names: list[str]) -> bool:
    """Kommt einer der Namen im Text vor? Bei Bezeichnungen zählt das Wort nach dem Artikel („Händler“ auch in
    „dem Händler“)."""
    plain = comparable(text)
    for name in names:
        probe = name.strip().partition(" ")[2] if is_descriptor(name) else name
        probe = comparable(probe)
        if len(probe) >= 2 and probe in plain:
            return True
    return False


def focus_for(conn: sqlite3.Connection, *, figure_id: int | None = None,
              name: str | None = None) -> tuple[Focus, list[int]]:
    """Figur und Kapitel für einen gezielten Durchgang.
    figure_id: die Figur mit ihren Namen; Kapitel, in denen ein Eigenname vorkommt, dazu die Kapitel ihrer
    Bezeichnungen und ihrer Belege. name: frei eingegeben, auch für eine Person, die noch keine Figur ist; gehört
    der Name schon zu einer Figur, zählen deren Eigennamen mit."""
    if figure_id is None:
        name = (name or "").strip()
        if not _usable(name):
            raise ValueError("Bitte einen Namen angeben")
        row = conn.execute("SELECT figure_id FROM figure_alias WHERE alias_key = ? AND chapter_id IS NULL",
                           (name_key(name),)).fetchone()
        if row is None:
            ids = [c["id"] for c in conn.execute("SELECT id, text FROM chapter ORDER BY ordinal")
                   if _mentioned(c["text"], [name])]
            return Focus(name), ids
        figure_id = row[0]
    fig = conn.execute("SELECT name FROM figure WHERE id = ?", (figure_id,)).fetchone()
    if fig is None:
        raise NotFound(f"figure {figure_id}")
    aliases = conn.execute("SELECT alias, chapter_id FROM figure_alias WHERE figure_id = ? ORDER BY id",
                           (figure_id,)).fetchall()
    proper = [a["alias"] for a in aliases if a["chapter_id"] is None]
    names = list(dict.fromkeys([fig["name"], *proper, *(name and [name] or [])]))
    chosen = {a["chapter_id"] for a in aliases if a["chapter_id"] is not None}
    chosen |= {r[0] for r in conn.execute(
        "SELECT e.chapter_id FROM evidence e LEFT JOIN relation r ON r.id = e.relation_id "
        "WHERE e.figure_id = ? OR r.from_id = ? OR r.to_id = ?", (figure_id, figure_id, figure_id))}
    ids = [c["id"] for c in conn.execute("SELECT id, text FROM chapter ORDER BY ordinal")
           if c["id"] in chosen or _mentioned(c["text"], [n for n in names if not is_descriptor(n)])]
    others = tuple(a["alias"] for a in aliases if name_key(a["alias"]) != name_key(fig["name"]))
    return Focus(fig["name"], others), ids


# --- Entscheidungen des Autors ----------------------------------------------------------------

def set_role(conn: sqlite3.Connection, figure_id: int, role: str | None) -> None:
    """Rolle setzen (haupt, neben, sonstige) oder mit None die Einordnung aufheben."""
    if role is not None and role not in ROLES:
        raise ValueError(f"unbekannte Rolle: {role}")
    with _transaction(conn):
        cur = conn.execute("UPDATE figure SET role = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') "
                           "WHERE id = ?", (role, figure_id))
        if not cur.rowcount:
            raise NotFound(f"figure {figure_id}")


def set_status(conn: sqlite3.Connection, table: str, item_id: int, status: str) -> None:
    if table not in ("figure", "relation") or status not in STATUSES:
        raise ValueError(f"unbekannt: {table}/{status}")
    with _transaction(conn):
        cur = conn.execute(f"UPDATE {table} SET status = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') "
                           "WHERE id = ?", (status, item_id))
        if not cur.rowcount:
            raise NotFound(f"{table} {item_id}")


def _move_times(conn: sqlite3.Connection, source: int, target: int) -> None:
    """Festgelegte Zeiten beim Zusammenlegen mitnehmen; hat das Ziel für ein Kapitel schon eine, gilt die des Ziels."""
    conn.execute("UPDATE OR IGNORE relation_time SET relation_id = ? WHERE relation_id = ?", (target, source))


def set_relation_time(conn: sqlite3.Connection, relation_id: int, chapter_id: int, time: str | None) -> None:
    """Zeit einer Beziehung für ein Kapitel festlegen (None: Festlegung aufheben, dann gilt wieder das Modell).
    Festlegen ist eine Entscheidung des Autors: eine vorgeschlagene Beziehung gilt danach als bestätigt."""
    if time is not None and time not in TIMES:
        raise ValueError(f"unbekannte Zeit: {time}")
    with _transaction(conn):
        if not conn.execute("SELECT 1 FROM relation WHERE id = ?", (relation_id,)).fetchone():
            raise NotFound(f"relation {relation_id}")
        if not conn.execute("SELECT 1 FROM chapter WHERE id = ?", (chapter_id,)).fetchone():
            raise NotFound(f"chapter {chapter_id}")
        if time is None:
            conn.execute("DELETE FROM relation_time WHERE relation_id = ? AND chapter_id = ?", (relation_id, chapter_id))
            return
        conn.execute("INSERT INTO relation_time (relation_id, chapter_id, time_aspect) VALUES (?, ?, ?) "
                     "ON CONFLICT (relation_id, chapter_id) DO UPDATE SET time_aspect = excluded.time_aspect, "
                     "set_at = excluded.set_at", (relation_id, chapter_id, time))
        conn.execute("UPDATE relation SET status = 'confirmed', updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') "
                     "WHERE id = ? AND status = 'proposed'", (relation_id,))


def create_relation(conn: sqlite3.Connection, from_id: int, to_id: int, kind: str, *,
                    chapter_id: int | None = None, time: str | None = None) -> int:
    """Beziehung von Hand eintragen. Sie gilt als bestätigt und braucht keinen Beleg. Mit Kapitel wird zugleich die
    Zeit dort festgelegt (ohne Angabe „besteht“). Gibt es die Beziehung schon, wird sie bestätigt statt verdoppelt."""
    kind = (kind or "").strip()
    if not name_key(kind):
        raise ValueError("Die Art der Beziehung fehlt")
    if from_id == to_id:
        raise ValueError("Eine Beziehung braucht zwei verschiedene Figuren")
    if time is not None and time not in TIMES:
        raise ValueError(f"unbekannte Zeit: {time}")
    if time is not None and chapter_id is None:
        raise ValueError("Eine Zeit gilt für ein Kapitel; bitte das Kapitel wählen")
    with _transaction(conn):
        for fid in {from_id, to_id}:
            if not conn.execute("SELECT 1 FROM figure WHERE id = ?", (fid,)).fetchone():
                raise NotFound(f"figure {fid}")
        if chapter_id is not None and not conn.execute("SELECT 1 FROM chapter WHERE id = ?", (chapter_id,)).fetchone():
            raise NotFound(f"chapter {chapter_id}")
        row = conn.execute("SELECT id FROM relation WHERE from_id = ? AND to_id = ? AND kind_key = ?",
                           (from_id, to_id, name_key(kind))).fetchone()
        if row:
            relation_id = row["id"]
            conn.execute("UPDATE relation SET status = 'confirmed', updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') "
                         "WHERE id = ?", (relation_id,))
        else:
            relation_id = conn.execute(
                "INSERT INTO relation (from_id, to_id, kind, kind_key, status, origin) "
                "VALUES (?, ?, ?, ?, 'confirmed', 'autor')", (from_id, to_id, kind, name_key(kind))).lastrowid
        if chapter_id is not None:
            conn.execute("INSERT INTO relation_time (relation_id, chapter_id, time_aspect) VALUES (?, ?, ?) "
                         "ON CONFLICT (relation_id, chapter_id) DO UPDATE SET time_aspect = excluded.time_aspect, "
                         "set_at = excluded.set_at", (relation_id, chapter_id, time or "besteht"))
        return relation_id


def update_relation(conn: sqlite3.Connection, relation_id: int, *, from_id: int | None = None,
                    to_id: int | None = None, kind: str | None = None, status: str | None = None) -> int:
    """Beziehung korrigieren: andere Figur auf einer Seite, andere Art, anderer Status. Eine inhaltliche Änderung ist
    eine Entscheidung des Autors: ohne ausdrücklichen Status gilt die Beziehung danach als bestätigt, damit erneutes
    Lesen sie nicht verwirft. Gibt es die korrigierte Beziehung schon, gehen Belege dorthin. Liefert die Nummer der
    Beziehung, die danach gilt."""
    if status is not None and status not in STATUSES:
        raise ValueError(f"unbekannter Status: {status}")
    with _transaction(conn):
        rel = conn.execute("SELECT * FROM relation WHERE id = ?", (relation_id,)).fetchone()
        if rel is None:
            raise NotFound(f"relation {relation_id}")
        new_from = rel["from_id"] if from_id is None else from_id
        new_to = rel["to_id"] if to_id is None else to_id
        new_kind = rel["kind"] if kind is None else kind.strip()
        if not name_key(new_kind):
            raise ValueError("Die Art der Beziehung fehlt")
        if new_from == new_to:
            raise ValueError("Eine Beziehung braucht zwei verschiedene Figuren")
        for fid in {new_from, new_to}:
            if not conn.execute("SELECT 1 FROM figure WHERE id = ?", (fid,)).fetchone():
                raise NotFound(f"figure {fid}")
        edited = (new_from, new_to, new_kind) != (rel["from_id"], rel["to_id"], rel["kind"])
        new_status = status if status is not None else ("confirmed" if edited else rel["status"])
        twin = conn.execute("SELECT id FROM relation WHERE from_id = ? AND to_id = ? AND kind_key = ? AND id <> ?",
                            (new_from, new_to, name_key(new_kind), relation_id)).fetchone()
        if twin:
            conn.execute("UPDATE evidence SET relation_id = ? WHERE relation_id = ?", (twin["id"], relation_id))
            _move_times(conn, relation_id, twin["id"])
            conn.execute("DELETE FROM relation WHERE id = ?", (relation_id,))
            relation_id = twin["id"]
        conn.execute("UPDATE relation SET from_id = ?, to_id = ?, kind = ?, kind_key = ?, status = ?, "
                     "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
                     (new_from, new_to, new_kind, name_key(new_kind), new_status, relation_id))
        cleanup(conn)  # die alte Figur hing vielleicht nur an dieser Beziehung
        return relation_id


def rename_figure(conn: sqlite3.Connection, figure_id: int, name: str) -> None:
    """Hauptnamen ändern; der neue Name wird auch Alias. Gehört er schon einer anderen Figur: NameTaken."""
    name = name.strip()
    if not _usable(name):
        raise ValueError("Kein brauchbarer Name")
    with _transaction(conn):
        if not conn.execute("SELECT 1 FROM figure WHERE id = ?", (figure_id,)).fetchone():
            raise NotFound(f"figure {figure_id}")
        other = conn.execute("SELECT f.id, f.name FROM figure_alias a JOIN figure f ON f.id = a.figure_id "
                             "WHERE a.alias_key = ? AND a.chapter_id IS NULL AND f.id <> ?",
                             (name_key(name), figure_id)).fetchone()
        if other:
            raise NameTaken(other["id"], other["name"])
        conn.execute("UPDATE figure SET name = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
                     (name, figure_id))
        # vom Autor vergeben: gilt überall, auch wenn er wie eine Bezeichnung aussieht
        conn.execute("INSERT OR IGNORE INTO figure_alias (figure_id, alias, alias_key) VALUES (?, ?, ?)",
                     (figure_id, name, name_key(name)))


def _repoint_relation(conn: sqlite3.Connection, rel: sqlite3.Row, source_id: int, target_id: int) -> None:
    """Beziehung von source auf target umhängen. Würde sie target mit sich selbst verbinden, entfällt sie. Gibt es
    sie bei target schon, werden Belege und festgelegte Zeiten zusammengelegt; bestätigt schlägt vorgeschlagen."""
    new_from = target_id if rel["from_id"] == source_id else rel["from_id"]
    new_to = target_id if rel["to_id"] == source_id else rel["to_id"]
    if new_from == new_to:
        conn.execute("DELETE FROM relation WHERE id = ?", (rel["id"],))
        return
    twin = conn.execute("SELECT id, status FROM relation WHERE from_id = ? AND to_id = ? AND kind_key = ? AND id <> ?",
                        (new_from, new_to, rel["kind_key"], rel["id"])).fetchone()
    if twin is None:
        conn.execute("UPDATE relation SET from_id = ?, to_id = ? WHERE id = ?", (new_from, new_to, rel["id"]))
        return
    conn.execute("UPDATE evidence SET relation_id = ? WHERE relation_id = ?", (twin["id"], rel["id"]))
    _move_times(conn, rel["id"], twin["id"])
    if twin["status"] == "proposed" and rel["status"] != "proposed":
        conn.execute("UPDATE relation SET status = ? WHERE id = ?", (rel["status"], twin["id"]))
    conn.execute("DELETE FROM relation WHERE id = ?", (rel["id"],))


def split_figure(conn: sqlite3.Connection, figure_id: int, *, alias_ids: list[int] = (), chapter_ids: list[int] = (),
                 relation_ids: list[int] = (), name: str | None = None, into: int | None = None) -> int:
    """Falsch Zusammengeführtes lösen: gewählte Namen, die Belege der gewählten Kapitel und gewählte Beziehungen
    wandern in eine neue Figur (name) oder eine bestehende (into). Die neue Figur gilt als bestätigt, weil der Autor
    sie angelegt hat. Weil die Namen mitwandern, ordnet späteres Lesen sie der richtigen Figur zu.
    Der Hauptname bleibt bei der Figur (zum Ändern: umbenennen). Liefert die Nummer der Zielfigur."""
    if not (alias_ids or chapter_ids or relation_ids):
        raise ValueError("Nichts ausgewählt: bitte Namen, Kapitel oder Beziehungen wählen")
    if (into is None) == (not (name or "").strip()):
        raise ValueError("Bitte entweder einen Namen für die neue Figur oder eine bestehende Figur wählen")
    with _transaction(conn):
        source = conn.execute("SELECT * FROM figure WHERE id = ?", (figure_id,)).fetchone()
        if source is None:
            raise NotFound(f"figure {figure_id}")
        if into is not None:
            if into == figure_id:
                raise ValueError("Ziel und Ausgangsfigur sind dieselbe")
            if not conn.execute("SELECT 1 FROM figure WHERE id = ?", (into,)).fetchone():
                raise NotFound(f"figure {into}")
            target = into
        else:
            name = name.strip()
            if not _usable(name):
                raise ValueError("Kein brauchbarer Name")
            target = conn.execute("INSERT INTO figure (name, status) VALUES (?, 'confirmed')", (name,)).lastrowid
        main_key = name_key(source["name"])
        for alias_id in alias_ids:
            conn.execute("UPDATE figure_alias SET figure_id = ? WHERE id = ? AND figure_id = ? AND alias_key <> ?",
                         (target, alias_id, figure_id, main_key))
        if into is None:
            other = conn.execute("SELECT f.name FROM figure_alias a JOIN figure f ON f.id = a.figure_id "
                                 "WHERE a.alias_key = ? AND a.chapter_id IS NULL AND f.id <> ?",
                                 (name_key(name), target)).fetchone()
            if other:
                raise NameTaken(figure_id if other["name"] == source["name"] else 0, other["name"])
            conn.execute("INSERT OR IGNORE INTO figure_alias (figure_id, alias, alias_key) VALUES (?, ?, ?)",
                         (target, name, name_key(name)))
        for chapter_id in chapter_ids:
            conn.execute("UPDATE evidence SET figure_id = ? WHERE figure_id = ? AND chapter_id = ?",
                         (target, figure_id, chapter_id))
        if chapter_ids:
            from app.bible import world_store
            world_store.move_figure_data(conn, figure_id, target, list(chapter_ids))
        for relation_id in relation_ids:
            rel = conn.execute("SELECT * FROM relation WHERE id = ? AND (from_id = ? OR to_id = ?)",
                               (relation_id, figure_id, figure_id)).fetchone()
            if rel is not None:
                _repoint_relation(conn, rel, figure_id, target)
        for fid in (figure_id, target):
            conn.execute("UPDATE figure SET updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?", (fid,))
        return target


def merge_figures(conn: sqlite3.Connection, source_id: int, target_id: int) -> None:
    """source in target aufgehen lassen: Namen, Belege und Beziehungen wandern mit, source verschwindet.
    Gibt es eine Beziehung danach doppelt, werden ihre Belege zusammengelegt; bestätigt schlägt vorgeschlagen."""
    if source_id == target_id:
        raise ValueError("Eine Figur kann nicht mit sich selbst zusammengeführt werden")
    with _transaction(conn):
        rows = {r["id"]: r for r in conn.execute("SELECT * FROM figure WHERE id IN (?, ?)", (source_id, target_id))}
        if len(rows) < 2:
            raise NotFound("Figur nicht gefunden")
        conn.execute("UPDATE figure_alias SET figure_id = ? WHERE figure_id = ?", (target_id, source_id))
        conn.execute("UPDATE evidence SET figure_id = ? WHERE figure_id = ?", (target_id, source_id))
        from app.bible import world_store
        world_store.move_figure_data(conn, source_id, target_id)
        if not rows[target_id]["description"] and rows[source_id]["description"]:
            conn.execute("UPDATE figure SET description = ? WHERE id = ?", (rows[source_id]["description"], target_id))
        if rows[target_id]["role"] is None and rows[source_id]["role"] is not None:
            conn.execute("UPDATE figure SET role = ? WHERE id = ?", (rows[source_id]["role"], target_id))
        for rel in conn.execute("SELECT * FROM relation WHERE from_id = ? OR to_id = ?",
                                (source_id, source_id)).fetchall():
            _repoint_relation(conn, rel, source_id, target_id)
        conn.execute("DELETE FROM figure WHERE id = ?", (source_id,))
        conn.execute("UPDATE figure SET updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?", (target_id,))


# --- Abfragen für die Oberfläche --------------------------------------------------------------

def figure_list(conn: sqlite3.Connection, status: str = "open", chapter_id: int | None = None,
                role: str | None = None, sort: str = "frequency") -> list[dict[str, Any]]:
    """status: open (vorgeschlagen und bestätigt), all oder ein einzelner Status.
    chapter_id: nur Figuren, die in diesem Kapitel vorkommen: mit eigenem Beleg, über eine dort belegte Beziehung
    oder über eine dort festgelegte Zeit einer Beziehung.
    role: nur Figuren mit dieser Rolle (haupt, neben, sonstige) oder „keine“ für nicht eingeordnete.
    sort: frequency (häufige zuerst), role (Haupt-, Neben-, sonstige, nicht eingeordnete; darin häufige zuerst), name."""
    if sort not in FIGURE_SORTS:
        raise ValueError(f"unbekannte Sortierung: {sort}")
    where, args = {"open": ("f.status <> 'rejected'", ()), "all": ("1", ())}.get(status, ("f.status = ?", (status,)))
    if role == "keine":
        where += " AND f.role IS NULL"
    elif role is not None:
        if role not in ROLES:
            raise ValueError(f"unbekannte Rolle: {role}")
        where += " AND f.role = ?"
        args = (*args, role)
    if chapter_id is not None:
        where += (" AND (EXISTS (SELECT 1 FROM evidence e WHERE e.figure_id = f.id AND e.chapter_id = ?)"
                  " OR EXISTS (SELECT 1 FROM evidence e JOIN relation r ON r.id = e.relation_id"
                  "            WHERE e.chapter_id = ? AND (r.from_id = f.id OR r.to_id = f.id))"
                  " OR EXISTS (SELECT 1 FROM relation_time t JOIN relation r ON r.id = t.relation_id"
                  "            WHERE t.chapter_id = ? AND (r.from_id = f.id OR r.to_id = f.id)))")
        args = (*args, chapter_id, chapter_id, chapter_id)
    rows = conn.execute(
        "SELECT f.id, f.name, f.status, f.role, f.description, "
        "(SELECT count(*) FROM evidence e WHERE e.figure_id = f.id) AS evidence, "
        "(SELECT count(DISTINCT e.chapter_id) FROM evidence e WHERE e.figure_id = f.id) AS chapters, "
        "(SELECT min(c.ordinal) FROM evidence e JOIN chapter c ON c.id = e.chapter_id WHERE e.figure_id = f.id) "
        "AS first_chapter, "
        "(SELECT count(*) FROM relation r WHERE (r.from_id = f.id OR r.to_id = f.id) AND r.status <> 'rejected') "
        f"AS relations FROM figure f WHERE {where} ORDER BY {_FIGURE_ORDER[sort]}", args).fetchall()
    aliases = _aliases(conn)
    return [{**dict(r), "aliases": aliases.get(r["id"], [])} for r in rows]


_FREQUENT = "chapters DESC, evidence DESC, f.name COLLATE NOCASE"
_FIGURE_ORDER = {
    "frequency": _FREQUENT,
    "role": "CASE f.role WHEN 'haupt' THEN 0 WHEN 'neben' THEN 1 WHEN 'sonstige' THEN 2 ELSE 3 END, " + _FREQUENT,
    "name": "f.name COLLATE NOCASE, chapters DESC",
}


def _aliases(conn: sqlite3.Connection, figure_id: int | None = None) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    rows = conn.execute("SELECT a.figure_id, a.alias, a.alias_key, f.name FROM figure_alias a "
                        "JOIN figure f ON f.id = a.figure_id WHERE ? IS NULL OR a.figure_id = ? ORDER BY a.id",
                        (figure_id, figure_id))
    for r in rows:
        if r["alias_key"] != name_key(r["name"]):
            out.setdefault(r["figure_id"], []).append(r["alias"])
    return out


def _evidence_rows(conn: sqlite3.Connection, column: str, item_id: int) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(
        "SELECT e.id, e.chapter_id, c.ordinal AS chapter_ordinal, c.title AS chapter_title, e.paragraph, e.quote, "
        f"e.note, e.time_aspect AS time FROM evidence e JOIN chapter c ON c.id = e.chapter_id WHERE e.{column} = ? "
        "ORDER BY c.ordinal, e.paragraph", (item_id,))]


def timeline(evidence: list[dict[str, Any]], fixed: list[sqlite3.Row] = ()) -> list[dict[str, Any]]:
    """Verlauf einer Beziehung in Reihenfolge des Buchs: je Kapitel die Zeit, die der Autor festgelegt hat (by
    „autor“), sonst die Zeiten aus den Belegen des Modells (by „modell“)."""
    by_author = {r["chapter_id"]: r for r in fixed}
    entries: dict[tuple[int, str], dict[str, Any]] = {}
    for e in evidence:  # schon nach Kapitel und Absatz sortiert
        if e["chapter_id"] not in by_author:
            key = (e["chapter_ordinal"], e["time"] or "besteht")
            entries.setdefault(key, {"chapter_id": e["chapter_id"], "chapter_ordinal": e["chapter_ordinal"],
                                     "time": key[1], "by": "modell"})
    for r in fixed:
        entries[(r["ordinal"], r["time_aspect"])] = {"chapter_id": r["chapter_id"], "chapter_ordinal": r["ordinal"],
                                                     "time": r["time_aspect"], "by": "autor"}
    return sorted(entries.values(), key=lambda t: t["chapter_ordinal"])


def figure_detail(conn: sqlite3.Connection, figure_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT id, name, status, role, description FROM figure WHERE id = ?", (figure_id,)).fetchone()
    if row is None:
        raise NotFound(f"figure {figure_id}")
    relations = []
    for r in conn.execute(
            "SELECT r.id, r.kind, r.status, r.origin, r.from_id, r.to_id, o.id AS other_id, o.name AS other_name, "
            "o.status AS other_status FROM relation r "
            "JOIN figure o ON o.id = CASE WHEN r.from_id = ? THEN r.to_id ELSE r.from_id END "
            "WHERE r.from_id = ? OR r.to_id = ? ORDER BY o.name, r.kind", (figure_id, figure_id, figure_id)):
        relations.append({
            "id": r["id"], "kind": r["kind"], "status": r["status"], "origin": r["origin"],
            "direction": "out" if r["from_id"] == figure_id else "in",
            "other": {"id": r["other_id"], "name": r["other_name"], "status": r["other_status"]},
            "evidence": (evidence := _evidence_rows(conn, "relation_id", r["id"])),
            "timeline": timeline(evidence, conn.execute(
                "SELECT t.chapter_id, c.ordinal, t.time_aspect FROM relation_time t "
                "JOIN chapter c ON c.id = t.chapter_id WHERE t.relation_id = ?", (r["id"],)).fetchall()),
        })
    names = [{"id": a["id"], "alias": a["alias"], "chapter_ordinal": a["ordinal"]} for a in conn.execute(
        "SELECT a.id, a.alias, a.alias_key, c.ordinal FROM figure_alias a LEFT JOIN chapter c ON c.id = a.chapter_id "
        "WHERE a.figure_id = ? ORDER BY a.id", (figure_id,)) if a["alias_key"] != name_key(row["name"])]
    from app.bible import world_store
    return {**dict(row), "aliases": _aliases(conn, figure_id).get(figure_id, []), "names": names,
            "evidence": _evidence_rows(conn, "figure_id", figure_id), "relations": relations,
            **world_store.figure_world(conn, figure_id)}
