"""The work queue: scheduled and one-off jobs for the departments.

A small SQLite table. Each item names a department, a goal, a tier and a
trigger (``scheduled`` | ``event`` | ``manual``). Scheduled items carry a
``schedule`` spec and are put back to ``pending`` after each run:

* ``every:<seconds>``        e.g. ``every:3600``
* ``daily@HH:MM``            in the ``timezone`` from config.yaml (this computer's zone if it is
                             empty or unknown), e.g. ``daily@08:30``
* ``weekly@<dow>@HH:MM``     same zone, e.g. ``weekly@mon@05:00``

This module only stores items. :mod:`nymrax.work.dispatcher` runs them.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from datetime import datetime, timedelta, tzinfo
from typing import Any, Optional

from .. import config

TRIGGERS = ("scheduled", "event", "manual")
STATUSES = ("pending", "running", "done", "failed", "disabled")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS work_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dept TEXT NOT NULL,
    title TEXT NOT NULL,
    goal TEXT NOT NULL,
    tier TEXT NOT NULL,
    trigger_kind TEXT NOT NULL,
    schedule TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    enabled INTEGER NOT NULL DEFAULT 1,
    requested_by TEXT NOT NULL DEFAULT 'owner',
    created_at REAL NOT NULL,
    due_at REAL,
    started_at REAL,
    finished_at REAL,
    run_count INTEGER NOT NULL DEFAULT 0,
    result TEXT,
    error TEXT,
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ix_work_due ON work_items (enabled, status, due_at);
"""


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(config.load().data_dir / "work_queue.db"), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(_SCHEMA)
    return conn


def _row(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    d["meta"] = json.loads(d.get("meta") or "{}")
    return d


log = logging.getLogger("nymrax.work")


def _zone() -> Optional[tzinfo]:
    """The owner's ``timezone`` (IANA name), or None for this computer's own zone."""
    name = str(config.load().get("timezone") or "").strip()
    if not name:
        return None
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - unknown name, or no tz database installed (pip install tzdata)
        log.warning("timezone %r is not usable here; schedules use this computer's zone", name)
        return None


def next_due(spec: Optional[str], *, now: Optional[float] = None) -> Optional[float]:
    if not spec:
        return None
    now = time.time() if now is None else now
    spec = spec.strip().lower()
    base = datetime.fromtimestamp(now, _zone())
    try:
        if spec.startswith("every:"):
            return now + max(60.0, float(spec.split(":", 1)[1]))
        if spec.startswith("daily@"):
            hh, mm = spec.split("@", 1)[1].split(":")
            target = base.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
            return (target if target.timestamp() > now else target + timedelta(days=1)).timestamp()
        if spec.startswith("weekly@"):
            _, dow, hhmm = spec.split("@")
            want = ("mon", "tue", "wed", "thu", "fri", "sat", "sun").index(dow[:3])
            hh, mm = hhmm.split(":")
            target = base.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
            target += timedelta(days=(want - base.weekday()) % 7)
            if target.timestamp() <= now:
                target += timedelta(days=7)
            return target.timestamp()
    except (ValueError, IndexError):
        return None
    return None


def enqueue(*, dept: str, goal: str, title: str = "", tier: str = "readonly",
            trigger_kind: str = "manual", schedule: Optional[str] = None,
            requested_by: str = "owner", meta: Optional[dict[str, Any]] = None,
            due_at: Optional[float] = None) -> int:
    if trigger_kind not in TRIGGERS:
        raise ValueError(f"trigger_kind must be one of {TRIGGERS}")
    if trigger_kind == "scheduled" and next_due(schedule) is None:
        raise ValueError(f"bad schedule {schedule!r}; use every:<s>, daily@HH:MM or weekly@mon@HH:MM")
    now = time.time()
    if due_at is None:
        due_at = next_due(schedule, now=now) if trigger_kind == "scheduled" else now
    with _db() as conn:
        cur = conn.execute(
            "INSERT INTO work_items (dept,title,goal,tier,trigger_kind,schedule,requested_by,created_at,due_at,meta)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (dept, title or goal[:60], goal, tier, trigger_kind, schedule, requested_by, now, due_at,
             json.dumps(meta or {})),
        )
        return int(cur.lastrowid)


def claim_due(now: Optional[float] = None, limit: int = 5) -> list[dict[str, Any]]:
    now = time.time() if now is None else now
    with _db() as conn:
        rows = conn.execute(
            "SELECT * FROM work_items WHERE enabled=1 AND status='pending' AND due_at<=? ORDER BY due_at LIMIT ?",
            (now, limit)).fetchall()
        claimed = []
        for r in rows:
            cur = conn.execute("UPDATE work_items SET status='running', started_at=? WHERE id=? AND status='pending'",
                               (now, r["id"]))
            if cur.rowcount:
                claimed.append(_row(r))
        return claimed


def requeue_stale(max_age_s: float = 6 * 3600) -> int:
    with _db() as conn:
        cur = conn.execute("UPDATE work_items SET status='pending' WHERE status='running' AND started_at<?",
                           (time.time() - max_age_s,))
        return cur.rowcount


def finish(item_id: int, *, result: str = "", error: str = "") -> None:
    now = time.time()
    with _db() as conn:
        item = conn.execute("SELECT * FROM work_items WHERE id=?", (item_id,)).fetchone()
        if item is None:
            return
        status = "failed" if error else "done"
        due = next_due(item["schedule"], now=now) if item["trigger_kind"] == "scheduled" else None
        if due is not None:
            status = "pending"
        conn.execute(
            "UPDATE work_items SET status=?, finished_at=?, run_count=run_count+1, result=?, error=?, due_at=COALESCE(?, due_at)"
            " WHERE id=?", (status, now, result[:20000], error[:2000] or None, due, item_id))


def get(item_id: int) -> Optional[dict[str, Any]]:
    with _db() as conn:
        r = conn.execute("SELECT * FROM work_items WHERE id=?", (item_id,)).fetchone()
    return _row(r) if r else None


def list_items(status: Optional[str] = None, dept: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
    q, args = "SELECT * FROM work_items WHERE 1=1", []
    if status:
        q, args = q + " AND status=?", args + [status]
    if dept:
        q, args = q + " AND dept=?", args + [dept]
    with _db() as conn:
        return [_row(r) for r in conn.execute(q + " ORDER BY id DESC LIMIT ?", (*args, limit)).fetchall()]


def set_enabled(item_id: int, enabled: bool) -> None:
    with _db() as conn:
        conn.execute("UPDATE work_items SET enabled=? WHERE id=?", (1 if enabled else 0, item_id))


def delete(item_id: int) -> bool:
    with _db() as conn:
        return conn.execute("DELETE FROM work_items WHERE id=?", (item_id,)).rowcount > 0
