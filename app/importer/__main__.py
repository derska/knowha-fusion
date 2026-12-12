"""Textexport importieren: uv run python -m app.importer <datei.txt>

Liest die Datei nur. Datenbank aus DATA_DIR (.env).
"""

import argparse
import sys
from pathlib import Path

from app import db
from app.config import get_settings
from app.importer.sync import NoChaptersError, format_summary, import_file


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.importer", description="Textexport aus Papyrus importieren")
    parser.add_argument("datei", type=Path, help="Textexport (.txt)")
    parser.add_argument("--probe", action="store_true", help="nur zeigen, was sich ändern würde")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):  # Windows-Konsole und Pipes: Umlaute sonst verstümmelt
        sys.stdout.reconfigure(encoding="utf-8")
    if not args.datei.is_file():
        print(f"Datei nicht gefunden: {args.datei}", file=sys.stderr)
        return 1

    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    conn = db.connect(settings.db_path)
    try:
        db.migrate(conn)
        summary = import_file(conn, args.datei, dry_run=args.probe)
    except NoChaptersError as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        conn.close()
    print(format_summary(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
