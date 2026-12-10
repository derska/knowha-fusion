"""SQLite: Verbindung und Schema-Migrationen.

Migrationen sind nummerierte SQL-Dateien unter app/migrations/ (0001_name.sql, 0002_…). Der Stand steht in
PRAGMA user_version. Jede Datei läuft in einer eigenen Transaktion; scheitert sie, bleibt der alte Stand.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_NAME = re.compile(r"^(\d{4})_[\w-]+\.sql$")


def connect(path: Path | str) -> sqlite3.Connection:
    """Verbindung mit Fremdschlüsseln und WAL. check_same_thread=False, weil FastAPI Abhängigkeiten und Endpunkt
    in verschiedenen Threads des Pools ausführen kann; jede Anfrage bekommt trotzdem ihre eigene Verbindung."""
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def migrations(directory: Path = MIGRATIONS_DIR) -> list[tuple[int, Path]]:
    found = []
    for f in directory.iterdir():
        m = _NAME.match(f.name)
        if m:
            found.append((int(m.group(1)), f))
    found.sort()
    numbers = [n for n, _ in found]
    if numbers != list(range(1, len(numbers) + 1)):
        raise RuntimeError(f"Migrationen nicht lückenlos nummeriert: {numbers}")
    return found


def schema_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def migrate(conn: sqlite3.Connection, directory: Path = MIGRATIONS_DIR) -> int:
    """Spielt alle noch fehlenden Migrationen ein und liefert den neuen Stand."""
    current = schema_version(conn)
    for number, path in migrations(directory):
        if number <= current:
            continue
        sql = path.read_text(encoding="utf-8")
        try:
            conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")
        except sqlite3.Error:
            if conn.in_transaction:
                conn.rollback()
            raise
        current = number
    return current
