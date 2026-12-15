"""The slot book: one place that owns posting times so nothing collides.

* Every outward post gets a booked slot. Two posts never share a minute, and one platform never
  gets two posts closer than its minimum gap.
* Daily windows are configurable per platform and may cover the whole day (around the clock).
* Picks are random inside the windows (that is the jitter), so posts do not land on a rigid grid.
* Booking is one SQLite transaction guarded by a unique index, and claiming a slot is a single
  ``UPDATE ... WHERE status = 'booked'``. Two jobs cannot hold the same slot.
* A named resource lock (``lock_take`` / ``lock_free``) serializes anything else two jobs must not
  do at once (a rendering box, a capture device, one platform's publisher).

Configuration (``config.yaml``)::

    social:
      min_gap_minutes: {default: 30, x: 20}
      windows: {default: [["08:00", "21:30"]], threads: [["00:00", "24:00"]]}
      jitter_minutes: 7
      late_limit_hours: 48
      claim_stale_minutes: 45
      streams: {x: {per_day: 3}, threads: {per_day: 2}}

Slot statuses: booked, claimed, filed (approval filed), published, failed, empty (nothing to
post), expired (too late), released, stale (a claim that never finished: check by hand).
"""
from __future__ import annotations

import math
import random
from datetime import date, datetime, timedelta, timezone
from datetime import time as dtime
from typing import Any, Optional
from zoneinfo import ZoneInfo

from .. import config
from . import _db

# Statuses that occupy their minute and count for the per-platform gap.
OCCUPYING = ("booked", "claimed", "filed", "published", "stale")
_FREE = ("released", "empty", "expired", "failed")
MIN_LEAD_MINUTES = 1


def _tz() -> Any:
    name = str(config.load().get("timezone") or "UTC")
    try:
        return ZoneInfo(name)
    except Exception:  # unknown zone name: fall back rather than crash the scheduler
        return timezone.utc


def _hhmm(text: str) -> int:
    h, m = str(text).strip().split(":")
    return int(h) * 60 + int(m)


def min_gap(platform: str) -> int:
    gap = _db.settings().get("min_gap_minutes", 30)
    if isinstance(gap, dict):
        gap = gap.get(platform, gap.get("default", 30))
    return max(1, int(gap))


def windows(platform: str) -> list[tuple[int, int]]:
    """Daily windows as (start_minute, end_minute) after local midnight; end may pass 24:00."""
    w = _db.settings().get("windows")
    if isinstance(w, dict):
        w = w.get(platform) or w.get("default")
    if not w:
        w = [["08:00", "21:30"]]
    out = []
    for start, end in w:
        s, e = _hhmm(start), _hhmm(end)
        if e <= s:  # overnight window such as 22:00-02:00
            e += 24 * 60
        out.append((s, e))
    return out


def _local_day(now: float) -> date:
    return datetime.fromtimestamp(now, _tz()).date()


def day_minutes(platform: str, day: date) -> list[int]:
    """Every bookable minute (epoch minutes) of ``day`` for a platform, from its windows."""
    tz = _tz()
    midnight = datetime.combine(day, dtime(0, 0), tz)
    seen: set[int] = set()
    for s, e in windows(platform):
        for off in range(s, e):
            seen.add(int((midnight + timedelta(minutes=off)).timestamp() // 60))
    return sorted(seen)


def _slot_dict(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["when"] = d["minute"] * 60
    return d


def _occupied(conn: Any, platform: str, lo: int, hi: int) -> tuple[set[int], list[int]]:
    marks = ",".join("?" * len(OCCUPYING))
    allrows = conn.execute(
        f"SELECT minute, platform FROM slots WHERE minute BETWEEN ? AND ? AND status IN ({marks})",
        (lo, hi, *OCCUPYING)).fetchall()
    return {r["minute"] for r in allrows}, [r["minute"] for r in allrows if r["platform"] == platform]


def _feasible(minute: int, gap: int, taken: set[int], mine: list[int]) -> bool:
    return minute not in taken and all(abs(minute - m) >= gap for m in mine)


def _insert(conn: Any, platform: str, minute: int, owner: str, queue_id: Optional[int], now: float) -> dict[str, Any]:
    cur = conn.execute("INSERT INTO slots (platform, minute, owner, queue_id, created_at) VALUES (?,?,?,?,?)",
                       (platform, minute, owner, queue_id, now))
    return _slot_dict(conn.execute("SELECT * FROM slots WHERE id = ?", (cur.lastrowid,)).fetchone())


def pick(platform: str, n: int = 1, *, day: Optional[date] = None, now: Optional[float] = None,
         owner: str = "", queue_id: Optional[int] = None, rng: Optional[random.Random] = None,
         spread: bool = True) -> list[dict[str, Any]]:
    """Book up to ``n`` free slots for ``platform`` on ``day`` (default: today, from now on).

    Returns the booked slots (fewer than ``n`` if the day has no more room).
    """
    rng = rng or random.Random()
    now = _db.now() if now is None else now
    day = day or _local_day(now)
    gap = min_gap(platform)
    earliest = int(now // 60) + MIN_LEAD_MINUTES
    cands = [m for m in day_minutes(platform, day) if m >= earliest]
    if not cands:
        return []
    booked: list[dict[str, Any]] = []
    with _db.tx() as conn:
        taken, mine = _occupied(conn, platform, cands[0] - gap, cands[-1] + gap)
        for i in range(n):
            feas = [m for m in cands if _feasible(m, gap, taken, mine)]
            if not feas:
                break
            remaining = n - i
            segment = feas[: math.ceil(len(feas) / remaining)] if (spread and remaining > 1) else feas
            minute = rng.choice(segment)
            booked.append(_insert(conn, platform, minute, owner, queue_id, now))
            taken.add(minute)
            mine.append(minute)
    return booked


def book_near(platform: str, when: float, *, jitter_minutes: Optional[int] = None, now: Optional[float] = None,
              owner: str = "", queue_id: Optional[int] = None,
              rng: Optional[random.Random] = None) -> Optional[dict[str, Any]]:
    """Book the free minute nearest to ``when`` (epoch seconds) plus or minus random jitter.

    Windows are not enforced here: use it for a time the owner chose. Never books in the past.
    """
    rng = rng or random.Random()
    now = _db.now() if now is None else now
    jit = int(_db.settings().get("jitter_minutes", 7)) if jitter_minutes is None else int(jitter_minutes)
    gap = min_gap(platform)
    target = int(when // 60) + (rng.randint(-jit, jit) if jit > 0 else 0)
    earliest = int(now // 60) + MIN_LEAD_MINUTES
    target = max(target, earliest)
    with _db.tx() as conn:
        taken, mine = _occupied(conn, platform, target - gap - 1440, target + gap + 1440)
        for off in range(0, 1440):
            for minute in ((target + off, target - off) if off else (target,)):
                if minute >= earliest and _feasible(minute, gap, taken, mine):
                    return _insert(conn, platform, minute, owner, queue_id, now)
    return None


def ensure_planned(now: Optional[float] = None, days: int = 2, rng: Optional[random.Random] = None) -> dict[str, int]:
    """Top up booked slots to ``social.streams.<platform>.per_day`` for today and the next days."""
    now = _db.now() if now is None else now
    streams = _db.settings().get("streams") or {}
    added: dict[str, int] = {}
    tz = _tz()
    for platform, cfg in streams.items():
        want = int((cfg or {}).get("per_day", 0) or 0)
        if want <= 0:
            continue
        for d in range(days):
            day = _local_day(now) + timedelta(days=d)
            lo = int(datetime.combine(day, dtime(0, 0), tz).timestamp() // 60)
            hi = int(datetime.combine(day + timedelta(days=1), dtime(0, 0), tz).timestamp() // 60) - 1
            marks = ",".join("?" * len(OCCUPYING))
            have = _db.query(f"SELECT COUNT(*) c FROM slots WHERE platform = ? AND minute BETWEEN ? AND ? "
                             f"AND status IN ({marks})", (platform, lo, hi, *OCCUPYING))[0]["c"]
            if have < want:
                got = pick(platform, want - have, day=day, now=now, owner="planner", rng=rng)
                added[platform] = added.get(platform, 0) + len(got)
    return added


# ---------------------------------------------------------------- claim and finish

def claim(slot_id: int, owner: str, now: Optional[float] = None) -> bool:
    """Atomically take a booked slot. Exactly one caller gets True."""
    now = _db.now() if now is None else now
    return _db.execute("UPDATE slots SET status = 'claimed', owner = ?, claimed_at = ? "
                       "WHERE id = ? AND status = 'booked'", (owner, now, slot_id)) == 1


def finish(slot_id: int, status: str, *, note: str = "", queue_id: Optional[int] = None,
           now: Optional[float] = None) -> None:
    now = _db.now() if now is None else now
    _db.execute("UPDATE slots SET status = ?, note = ?, finished_at = ?, queue_id = COALESCE(?, queue_id) "
                "WHERE id = ?", (status, note[:300], now, queue_id, slot_id))


def release(slot_id: int, note: str = "") -> None:
    """Give a booked or stale slot back (frees its minute)."""
    _db.execute("UPDATE slots SET status = 'released', note = ?, finished_at = ? "
                "WHERE id = ? AND status IN ('booked', 'stale')", (note[:300], _db.now(), slot_id))


def get(slot_id: int) -> Optional[dict[str, Any]]:
    rows = _db.query("SELECT * FROM slots WHERE id = ?", (slot_id,))
    return _slot_dict(rows[0]) if rows else None


def due(now: Optional[float] = None, platform: Optional[str] = None, limit: int = 50) -> list[dict[str, Any]]:
    now = _db.now() if now is None else now
    sql = "SELECT * FROM slots WHERE status = 'booked' AND minute <= ?"
    params: list[Any] = [int(now // 60)]
    if platform:
        sql += " AND platform = ?"
        params.append(platform)
    rows = _db.query(sql + " ORDER BY minute LIMIT ?", (*params, limit))
    return [_slot_dict(r) for r in rows]


def upcoming(now: Optional[float] = None, hours: float = 48, platform: Optional[str] = None) -> list[dict[str, Any]]:
    now = _db.now() if now is None else now
    sql = "SELECT * FROM slots WHERE status = 'booked' AND minute > ? AND minute <= ?"
    params: list[Any] = [int(now // 60), int((now + hours * 3600) // 60)]
    if platform:
        sql += " AND platform = ?"
        params.append(platform)
    return [_slot_dict(r) for r in _db.query(sql + " ORDER BY minute", tuple(params))]


def sweep_stale(now: Optional[float] = None) -> list[dict[str, Any]]:
    """Claims that never finished become ``stale``. They are never retried automatically: the post
    may or may not have happened, so the owner checks and then releases or ignores the slot."""
    now = _db.now() if now is None else now
    stale_min = float(_db.settings().get("claim_stale_minutes", 45))
    rows = _db.query("SELECT * FROM slots WHERE status = 'claimed' AND claimed_at < ?", (now - stale_min * 60,))
    out = []
    for r in rows:
        if _db.execute("UPDATE slots SET status = 'stale', note = 'claim never finished; check whether it posted' "
                       "WHERE id = ? AND status = 'claimed'", (r["id"],)) == 1:
            out.append(_slot_dict(r))
    return out


def day_report(day: Optional[date] = None, now: Optional[float] = None) -> dict[str, Any]:
    """The day's timeline plus every collision (shared minute, or a gap that is too small)."""
    now = _db.now() if now is None else now
    day = day or _local_day(now)
    tz = _tz()
    lo = int(datetime.combine(day, dtime(0, 0), tz).timestamp() // 60)
    hi = int(datetime.combine(day + timedelta(days=1), dtime(0, 0), tz).timestamp() // 60) - 1
    rows = [_slot_dict(r) for r in _db.query("SELECT * FROM slots WHERE minute BETWEEN ? AND ? ORDER BY minute",
                                             (lo, hi))]
    live = [r for r in rows if r["status"] in OCCUPYING]
    problems: list[str] = []
    for i, a in enumerate(live):
        for b in live[i + 1:]:
            if a["minute"] == b["minute"]:
                problems.append(f"minute shared: slots {a['id']} and {b['id']}")
            elif a["platform"] == b["platform"] and abs(a["minute"] - b["minute"]) < min_gap(a["platform"]):
                gap = min_gap(a["platform"])
                problems.append(f"{a['platform']} slots {a['id']} and {b['id']} are closer than {gap} min")
    timeline = [{"id": r["id"], "platform": r["platform"], "status": r["status"],
                 "time": datetime.fromtimestamp(r["when"], tz).strftime("%H:%M")} for r in rows]
    return {"day": day.isoformat(), "slots": timeline, "collisions": problems, "ok": not problems}


# ---------------------------------------------------------------- resource lock

def lock_take(name: str, owner: str, ttl_minutes: float = 45, now: Optional[float] = None) -> bool:
    """Take a named lock. A lock older than its ttl is taken over. Same owner may re-take."""
    now = _db.now() if now is None else now
    with _db.tx() as conn:
        row = conn.execute("SELECT * FROM locks WHERE name = ?", (name,)).fetchone()
        if row and row["owner"] != owner and now - row["taken_at"] < row["ttl_minutes"] * 60:
            return False
        conn.execute("INSERT INTO locks (name, owner, taken_at, ttl_minutes) VALUES (?,?,?,?) "
                     "ON CONFLICT(name) DO UPDATE SET owner = excluded.owner, taken_at = excluded.taken_at, "
                     "ttl_minutes = excluded.ttl_minutes", (name, owner, now, ttl_minutes))
    return True


def lock_free(name: str, owner: str) -> bool:
    return _db.execute("DELETE FROM locks WHERE name = ? AND owner = ?", (name, owner)) == 1


def lock_status(name: str, now: Optional[float] = None) -> dict[str, Any]:
    now = _db.now() if now is None else now
    rows = _db.query("SELECT * FROM locks WHERE name = ?", (name,))
    if not rows or now - rows[0]["taken_at"] >= rows[0]["ttl_minutes"] * 60:
        return {"held": False}
    r = rows[0]
    return {"held": True, "owner": r["owner"], "minutes": round((now - r["taken_at"]) / 60, 1)}
