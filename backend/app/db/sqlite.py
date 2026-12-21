"""SQLite WAL connection and forward-only SQL migration runner."""

from __future__ import annotations

import errno
import os
import re
import sqlite3
import tempfile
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


def ensure_data_dir_writable(path: Path) -> None:
    """Fail fast with actionable guidance when DATA_DIR or database file is not writable."""
    parent = path.parent
    uid = os.getuid() if hasattr(os, "getuid") else None
    gid = os.getgid() if hasattr(os, "getgid") else None
    owner_hint = f"{uid}:{gid}" if uid is not None and gid is not None else "10001:10001"
    hint = (
        f"数据目录不可写：{parent}（当前进程 UID:GID={owner_hint}）。"
        "Docker 部署请优先使用命名卷 cowrite_data:/data；"
        "若改用宿主机 bind-mount（./data:/data），请先在宿主机执行 "
        "`mkdir -p data && chown 10001:10001 data` 后重试。"
    )
    try:
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=str(parent), prefix=".cowrite-write-check-", delete=True):
            pass
        if path.exists() and not os.access(path, os.W_OK):
            raise PermissionError(hint)
    except PermissionError as exc:
        raise PermissionError(hint) from exc
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
            raise PermissionError(hint) from exc
        raise


def init(path: Path, clock: Clock | None = None) -> list[int]:
    clock = clock or Clock()
    ensure_data_dir_writable(path)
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
