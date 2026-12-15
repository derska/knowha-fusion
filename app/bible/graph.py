"""Daten für die Graphansicht der Beziehungen: Figuren als Knoten, Beziehungen als Kanten, im Stand bis Kapitel N.

Der Stand einer Beziehung bei Kapitel N folgt aus ihrem Verlauf (app/bible/store.py, timeline): maßgeblich ist der
letzte Eintrag bis einschließlich Kapitel N. besteht und beginnt ergeben „aktiv“, endet und frueher „vergangen“.
Hat eine Beziehung bis Kapitel N noch keinen Eintrag, fehlt sie. Eine Beziehung ganz ohne Verlauf (von Hand ohne
Kapitel eingetragen) gilt immer als aktiv.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Any

from app.bible.store import timeline

ACTIVE = {"besteht", "beginnt"}


def _timelines(conn: sqlite3.Connection) -> dict[int, list[dict[str, Any]]]:
    evidence: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in conn.execute(
            "SELECT e.relation_id, e.chapter_id, c.ordinal AS chapter_ordinal, e.time_aspect AS time "
            "FROM evidence e JOIN chapter c ON c.id = e.chapter_id WHERE e.relation_id IS NOT NULL "
            "ORDER BY c.ordinal, e.paragraph, e.id"):
        evidence[r["relation_id"]].append(dict(r))
    fixed: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in conn.execute("SELECT t.relation_id, t.chapter_id, c.ordinal, t.time_aspect FROM relation_time t "
                          "JOIN chapter c ON c.id = t.chapter_id"):
        fixed[r["relation_id"]].append(dict(r))
    return {rid: timeline(evidence.get(rid, []), fixed.get(rid, [])) for rid in set(evidence) | set(fixed)}


def graph_data(conn: sqlite3.Connection, *, until: int | None = None, include_proposed: bool = False,
               include_isolated: bool = False) -> dict[str, Any]:
    """until: Kapitelnummer (ordinal), None = ganzes Buch. include_proposed: auch Vorschläge (sonst nur Bestätigtes).
    include_isolated: auch Figuren ohne sichtbare Beziehung, sofern sie bis Kapitel N vorkommen."""
    chapters = [dict(r) for r in conn.execute("SELECT id, ordinal, title FROM chapter ORDER BY ordinal")]
    last = chapters[-1]["ordinal"] if chapters else 0
    until = last if until is None else max(0, min(until, last))
    statuses = ("proposed", "confirmed") if include_proposed else ("confirmed",)
    marks = ",".join("?" * len(statuses))

    figures = {r["id"]: dict(r) for r in conn.execute(
        f"SELECT id, name, status FROM figure WHERE status IN ({marks})", statuses)}
    first_seen: dict[int, int] = {}
    chapter_count: dict[int, int] = {}
    for r in conn.execute("SELECT e.figure_id, min(c.ordinal) AS first, count(DISTINCT e.chapter_id) AS n "
                          "FROM evidence e JOIN chapter c ON c.id = e.chapter_id WHERE e.figure_id IS NOT NULL "
                          "GROUP BY e.figure_id"):
        first_seen[r["figure_id"]] = r["first"]
        chapter_count[r["figure_id"]] = r["n"]

    timelines = _timelines(conn)
    edges = []
    for r in conn.execute(f"SELECT id, from_id, to_id, kind, status, origin FROM relation WHERE status IN ({marks})",
                          statuses):
        if r["from_id"] not in figures or r["to_id"] not in figures:
            continue
        course = timelines.get(r["id"], [])
        upto = [t for t in course if t["chapter_ordinal"] <= until]
        if course and not upto:
            continue  # beginnt erst später
        state = "aktiv" if not upto or upto[-1]["time"] in ACTIVE else "vergangen"
        since = course[0]["chapter_ordinal"] if course else None
        edges.append({"id": r["id"], "source": r["from_id"], "target": r["to_id"], "kind": r["kind"],
                      "status": r["status"], "origin": r["origin"], "state": state, "since": since,
                      "last_time": upto[-1]["time"] if upto else None,
                      "last_chapter": upto[-1]["chapter_ordinal"] if upto else None})
        for fid in (r["from_id"], r["to_id"]):
            if since is not None:
                first_seen[fid] = min(first_seen.get(fid, since), since)

    linked = {e["source"] for e in edges} | {e["target"] for e in edges}
    nodes = []
    for fid, f in figures.items():
        seen = first_seen.get(fid)
        visible = fid in linked or (include_isolated and seen is not None and seen <= until)
        if visible:
            nodes.append({"id": fid, "name": f["name"], "status": f["status"], "first_chapter": seen,
                          "chapters": chapter_count.get(fid, 0),
                          "degree": sum(1 for e in edges if fid in (e["source"], e["target"]))})
    nodes.sort(key=lambda n: (-n["degree"], n["name"]))
    return {"until": until, "chapters": chapters, "nodes": nodes, "edges": edges}
