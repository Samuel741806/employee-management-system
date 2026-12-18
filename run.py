"""Run the PeopleDesk development server.

Usage:
    python run.py            start the app
    python run.py --reset    rebuild the database with fresh demo data, then start
"""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

from ems import create_app
from ems.db import init_db
from ems.seed import seed_database

app = create_app()


def reset_database() -> None:
    """Delete the demo database and rebuild it from scratch."""
    db_path = Path(app.config["DATABASE"])
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(f"{db_path}{suffix}")
        if candidate.exists():
            candidate.unlink()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init_db(conn)
    seed_database(conn, demo=app.config.get("DEMO", True))
    conn.close()
    print(f"Demo database reset at {db_path}")


if __name__ == "__main__":
    if "--reset" in sys.argv:
        reset_database()
    host = os.environ.get("PEOPLEDESK_HOST", "127.0.0.1")
    port = int(os.environ.get("PEOPLEDESK_PORT", "5050"))
    debug = os.environ.get("PEOPLEDESK_DEBUG") == "1"
    app.run(host=host, port=port, debug=debug)
