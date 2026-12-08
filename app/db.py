from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .config import DB_PATH, ROOT

SCHEMA = ROOT / "migrations" / "schema.sqlite.sql"


def init_db(db_path: Path | None = None) -> None:
    p = Path(db_path or DB_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p)
    try:
        conn.executescript(SCHEMA.read_text(encoding="utf-8"))
        _migrate(conn)
        conn.commit()
    finally:
        conn.close()


def _migrate(conn) -> None:
    """轻量迁移：给老库补列。M0 阶段够用，M1 换 alembic。"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(claims)")}
    if "repo" not in cols:
        conn.execute("ALTER TABLE claims ADD COLUMN repo TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_claim_repo ON claims (repo)")

    scols = {r[1] for r in conn.execute("PRAGMA table_info(sessions)")}
    if "remote" not in scols:
        conn.execute("ALTER TABLE sessions ADD COLUMN remote TEXT")
    if "git_path" not in scols:
        conn.execute("ALTER TABLE sessions ADD COLUMN git_path TEXT")
    for col in ("head_sha", "base_branch", "merged"):
        if col not in scols:
            conn.execute(f"ALTER TABLE sessions ADD COLUMN {col} " +
                         ("INTEGER" if col in ("merged",) else "TEXT"))
    ccols = {r[1] for r in conn.execute("PRAGMA table_info(claims)")}
    if "commit_sha" not in ccols:
        conn.execute("ALTER TABLE claims ADD COLUMN commit_sha TEXT")
    if "bind_type" not in ccols:
        conn.execute("ALTER TABLE claims ADD COLUMN bind_type TEXT NOT NULL DEFAULT 'commit'")


@contextmanager
def connect(db_path: Path | None = None):
    conn = sqlite3.connect(Path(db_path or DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def dumps(v) -> str | None:
    return None if v is None else json.dumps(v, ensure_ascii=False)


def loads(v):
    if not v:
        return None
    try:
        return json.loads(v)
    except Exception:
        return None
