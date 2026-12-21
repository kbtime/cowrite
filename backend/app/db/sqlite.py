"""SQLite WAL connection and forward-only SQL migration runner."""

from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path

from app.clock import Clock

MIGRATIONS_DIR = Path(os.environ.get("COWRITE_MIGRATIONS_DIR") or Path(__file__).resolve().parents[2] / "migrations")
_NAME_RE = re.compile(r"^(\d{4})_[\w-]+\.sql$")


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def list_migrations() -> list[tuple[int, Path]]:
    out: list[tuple[int, Path]] = []
    for p in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if p.name.startswith("._"):
            continue
        match = _NAME_RE.match(p.name)
        if not match:
            raise RuntimeError(f"Bad migration filename: {p.name}")
        out.append((int(match.group(1)), p))
    versions = [v for v, _ in out]
    if len(set(versions)) != len(versions):
        raise RuntimeError("Duplicate migration version")
    return out


def init(path: Path, clock: Clock | None = None) -> list[int]:
    clock = clock or Clock()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT)")
        row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
        done = int(row[0] or 0)
        applied: list[int] = []
        for version, sql_path in list_migrations():
            if version <= done:
                continue
            sql = sql_path.read_text(encoding="utf-8")
            conn.executescript(
                "BEGIN;\n"
                + sql
                + f"\nINSERT INTO schema_version(version, applied_at) VALUES ({version}, '{clock.now_iso()}');"
                + "\nCOMMIT;"
            )
            applied.append(version)
        return applied
    finally:
        conn.close()
