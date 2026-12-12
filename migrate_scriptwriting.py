#!/usr/bin/env python3
"""Apply pending database migrations.

Schema changes live in app.database.initialize_database(), which is the same
code the application runs at startup. This script only invokes it, so a manual
run and an application restart always produce the same schema.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from app.database import connect, initialize_database  # noqa: E402


def migrate() -> None:
    """Create missing tables, indexes, and columns. Existing rows are not modified."""
    initialize_database()
    with connect() as db:
        tables = [row["name"] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
    print("Schema is up to date. Tables:", ", ".join(tables))
    print("integrity_check:", integrity)


if __name__ == "__main__":
    try:
        migrate()
    except Exception as e:
        print(f"Migration failed: {e}")
        sys.exit(1)
