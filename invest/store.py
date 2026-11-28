"""The one door to the database. Every write records its actor in `changes`.

Readers use `connect()` and plain SQL. Writers use `insert`, `update`, `delete` (one audit row each)
or `bulk` for machine loads such as a sync, which records one summary row instead of one per line.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("INVEST_DATA", ROOT / "data"))
MIGRATIONS = Path(__file__).resolve().parent / "migrations"
ACTOR_RE = re.compile(r"^(owner|system|agent:[A-Za-z0-9._-]{1,40})$")


def db_path() -> Path:
    return Path(os.environ.get("INVEST_DB", DATA / "invest.db"))


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def check_actor(actor: str) -> str:
    if not ACTOR_RE.match(actor or ""):
        raise ValueError(f"actor must be 'owner', 'system' or 'agent:<name>', got {actor!r}")
    return actor


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=15000")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    done = {r[0] for r in conn.execute("SELECT version FROM schema_version")}
    for sql_file in sorted(MIGRATIONS.glob("*.sql")):
        version = int(sql_file.name.split("_", 1)[0])
        if version in done:
            continue
        with tx(conn):
            for statement in _split_sql(sql_file.read_text(encoding="utf-8")):
                conn.execute(statement)
            conn.execute("INSERT INTO schema_version VALUES (?, ?)", (version, now_iso()))


def _split_sql(text: str) -> list[str]:
    lines = [ln.split("--", 1)[0] for ln in text.splitlines()]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


@contextmanager
def tx(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """A write transaction. Nested use joins the outer one."""
    if conn.in_transaction:
        yield conn
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _row_dict(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row is not None else None


def _log(conn, actor, tbl, key, action, before, after, summary=None) -> None:
    conn.execute(
        "INSERT INTO changes (at, actor, tbl, row_key, action, before, after, summary) VALUES (?,?,?,?,?,?,?,?)",
        (
            now_iso(), check_actor(actor), tbl, None if key is None else str(key), action,
            json.dumps(before, default=str) if before is not None else None,
            json.dumps(after, default=str) if after is not None else None,
            summary,
        ),
    )


def _pk(conn, tbl: str) -> list[str]:
    cols = conn.execute(f"PRAGMA table_info({tbl})").fetchall()
    keys = sorted((c["pk"], c["name"]) for c in cols if c["pk"])
    return [name for _, name in keys]


def _where(keys: dict) -> tuple[str, list]:
    return " AND ".join(f"{k} = ?" for k in keys), list(keys.values())


def insert(conn, actor: str, tbl: str, values: dict, summary: str | None = None) -> int:
    check_actor(actor)
    cols = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    with tx(conn):
        cur = conn.execute(f"INSERT INTO {tbl} ({cols}) VALUES ({marks})", list(values.values()))
        rowid = cur.lastrowid
        pk = _pk(conn, tbl)
        key = values.get(pk[0]) if len(pk) == 1 and pk[0] in values else rowid
        if len(pk) > 1:
            key = "|".join(str(values.get(k)) for k in pk)
        _log(conn, actor, tbl, key, "insert", None, values, summary)
    return rowid


def update(conn, actor: str, tbl: str, keys: dict, values: dict, summary: str | None = None) -> bool:
    check_actor(actor)
    where, params = _where(keys)
    with tx(conn):
        before = _row_dict(conn.execute(f"SELECT * FROM {tbl} WHERE {where}", params).fetchone())
        if before is None:
            return False
        changed = {k: v for k, v in values.items() if before.get(k) != v}
        if not changed:
            return True
        sets = ", ".join(f"{k} = ?" for k in changed)
        conn.execute(f"UPDATE {tbl} SET {sets} WHERE {where}", [*changed.values(), *params])
        _log(conn, actor, tbl, "|".join(map(str, keys.values())), "update",
             {k: before[k] for k in changed}, changed, summary)
    return True


def delete(conn, actor: str, tbl: str, keys: dict, summary: str | None = None) -> bool:
    check_actor(actor)
    where, params = _where(keys)
    with tx(conn):
        before = _row_dict(conn.execute(f"SELECT * FROM {tbl} WHERE {where}", params).fetchone())
        if before is None:
            return False
        conn.execute(f"DELETE FROM {tbl} WHERE {where}", params)
        _log(conn, actor, tbl, "|".join(map(str, keys.values())), "delete", before, None, summary)
    return True


def upsert(conn, actor: str, tbl: str, keys: dict, values: dict, summary: str | None = None) -> None:
    """Update the row at `keys`, or insert it."""
    with tx(conn):
        where, params = _where(keys)
        if conn.execute(f"SELECT 1 FROM {tbl} WHERE {where}", params).fetchone():
            update(conn, actor, tbl, keys, values, summary)
        else:
            insert(conn, actor, tbl, {**keys, **values}, summary)


def bulk(conn, actor: str, tbl: str, rows: Iterable[dict], summary: str, replace: bool = False) -> int:
    """Insert many machine rows (sync output, prices) with one summary audit row."""
    check_actor(actor)
    rows = list(rows)
    if not rows:
        return 0
    cols = list(rows[0])
    verb = "INSERT OR REPLACE" if replace else "INSERT"
    with tx(conn):
        conn.executemany(
            f"{verb} INTO {tbl} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
            [[r.get(c) for c in cols] for r in rows],
        )
        _log(conn, actor, tbl, None, "insert", None, {"rows": len(rows)}, summary)
    return len(rows)


def setting(conn, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn, actor: str, key: str, value: str, summary: str | None = None) -> None:
    upsert(conn, actor, "settings", {"key": key}, {"value": value}, summary or f"Setting {key}")


def get_rule(conn, key: str, default: float) -> float:
    row = conn.execute("SELECT value FROM rules WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def rows(conn, sql: str, params: Any = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def one(conn, sql: str, params: Any = ()) -> dict | None:
    return _row_dict(conn.execute(sql, params).fetchone())


def connect_readonly(path: Path | None = None) -> sqlite3.Connection:
    path = path or db_path()
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn
