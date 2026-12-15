"""One small SQLite file (``<data_dir>/social.db``) shared by the social modules.

Plain ``sqlite3``, WAL mode, short transactions. Booking and claiming rely on constraints and
single ``UPDATE ... WHERE status = ...`` statements, so two processes (or two scheduler ticks)
cannot both win the same row.
"""
from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Iterator

from .. import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    tool TEXT NOT NULL,
    text_arg TEXT NOT NULL,
    text TEXT NOT NULL,
    media TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'ready',
    review TEXT NOT NULL DEFAULT '{}',
    text_hash TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    approval_id TEXT,
    pre_approval_id TEXT,
    result TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    UNIQUE (platform, text_hash)
);
CREATE INDEX IF NOT EXISTS ix_queue_ready ON queue (platform, status, id);

CREATE TABLE IF NOT EXISTS slots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    minute INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'booked',
    queue_id INTEGER,
    owner TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    claimed_at REAL,
    finished_at REAL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_slot_minute ON slots (minute)
    WHERE status NOT IN ('released', 'empty', 'expired', 'failed');
CREATE INDEX IF NOT EXISTS ix_slot_platform ON slots (platform, minute);

CREATE TABLE IF NOT EXISTS locks (
    name TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    taken_at REAL NOT NULL,
    ttl_minutes REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS seen (
    key TEXT PRIMARY KEY,
    ts REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    platform TEXT NOT NULL DEFAULT '',
    ref TEXT NOT NULL DEFAULT '',
    score REAL NOT NULL DEFAULT 0,
    text TEXT NOT NULL DEFAULT '',
    meta TEXT NOT NULL DEFAULT '{}',
    UNIQUE (kind, ref)
);
CREATE INDEX IF NOT EXISTS ix_signals_ts ON signals (ts);

CREATE TABLE IF NOT EXISTS stats (
    day TEXT NOT NULL,
    platform TEXT NOT NULL,
    post_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    metrics TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'ok',
    error TEXT NOT NULL DEFAULT '',
    collected_at REAL NOT NULL,
    PRIMARY KEY (day, platform, post_id)
);

CREATE TABLE IF NOT EXISTS repost (
    key TEXT NOT NULL,
    platform TEXT NOT NULL,
    tool TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    approval_id TEXT,
    result TEXT,
    note TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL,
    PRIMARY KEY (key, platform)
);

CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(config.load().data_dir / "social.db"), timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


@contextmanager
def tx(immediate: bool = True) -> Iterator[sqlite3.Connection]:
    """A short write transaction. ``BEGIN IMMEDIATE`` takes the write lock up front."""
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()


def query(sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    conn = connect()
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def execute(sql: str, params: tuple[Any, ...] = ()) -> int:
    """Run one statement in its own transaction; returns the number of rows changed."""
    conn = connect()
    try:
        return conn.execute(sql, params).rowcount
    finally:
        conn.close()


def now() -> float:
    return time.time()


def settings() -> dict[str, Any]:
    """The ``social:`` block of config.yaml (empty when the owner has not set it up)."""
    block = config.load().get("social") or {}
    return block if isinstance(block, dict) else {}


def enabled() -> bool:
    return bool(settings().get("enabled", False))


def kv_get(key: str, default: str = "") -> str:
    rows = query("SELECT v FROM kv WHERE k = ?", (key,))
    return rows[0]["v"] if rows else default


def kv_set(key: str, value: str) -> None:
    execute("INSERT INTO kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (key, value))


def seen_has(key: str) -> bool:
    return bool(query("SELECT 1 FROM seen WHERE key = ?", (key,)))


def seen_add(key: str, ts: float | None = None) -> None:
    execute("INSERT OR IGNORE INTO seen (key, ts) VALUES (?, ?)", (key, ts or time.time()))
