"""SQLite helpers for PeopleDesk."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import click
from flask import current_app, g


def get_db() -> sqlite3.Connection:
    """Return the request-scoped database connection."""
    if "db" not in g:
        g.db = sqlite3.connect(
            current_app.config["DATABASE"],
            detect_types=sqlite3.PARSE_DECLTYPES,
        )
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_exc=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(db: sqlite3.Connection | None = None) -> None:
    """Create all tables from schema.sql."""
    if db is None:
        db = get_db()
    schema_path = Path(__file__).with_name("schema.sql")
    db.executescript(schema_path.read_text(encoding="utf-8"))
    db.commit()


def is_database_ready(db_path: str) -> bool:
    """Return True when the database file exists and has the core tables."""
    path = Path(db_path)
    if not path.exists() or path.stat().st_size == 0:
        return False
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='employees'"
        ).fetchone()
        if row is None:
            return False
        count = conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0]
        return count > 0
    except sqlite3.Error:
        return False
    finally:
        conn.close()


@click.command("reset-db")
@click.option("--no-seed", is_flag=True, help="Create an empty database without demo data.")
def reset_db_command(no_seed: bool) -> None:
    """Drop the database and rebuild it (with fresh demo data by default)."""
    from .seed import seed_database

    db_path = current_app.config["DATABASE"]
    close_db()
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(f"{db_path}{suffix}")
        if candidate.exists():
            candidate.unlink()
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init_db(conn)
    if not no_seed:
        seed_database(conn, demo=current_app.config.get("DEMO", True))
    conn.close()
    click.echo(f"Database reset at {db_path}")


def init_app(app) -> None:
    app.teardown_appcontext(close_db)
    app.cli.add_command(reset_db_command)
