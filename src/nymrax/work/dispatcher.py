"""Runs due work items, one tick at a time, and keeps the house tidy.

``tick()`` claims due items, runs each department crew with its tier
enforced, records the result, and (hourly) expires stale approvals. The
server calls ``tick()`` every minute in a background thread; you can also
run it by hand with ``nymrax work tick``.
"""
from __future__ import annotations

import threading
import time
from typing import Any

from .. import notify
from ..approvals import queue as approvals
from ..departments import crew
from . import queue

DEFAULT_JOBS = [
    {"dept": "executive", "title": "Morning briefing", "tier": "readonly", "schedule": "daily@08:00",
     "goal": "Write my morning briefing: today's calendar, important unread email, pending approvals, "
             "weather, and the three things that matter most today. Keep it short."},
    {"dept": "agent_ops", "title": "Weekly agent review", "tier": "readonly", "schedule": "weekly@mon@07:00",
     "goal": "Review last week's jobs, failures and model spend. What should change?"},
]


def seed_defaults() -> list[int]:
    """Add the starter schedule once (skips jobs that already exist by title)."""
    existing = {i["title"] for i in queue.list_items(limit=1000)}
    ids = []
    for job in DEFAULT_JOBS:
        if job["title"] not in existing:
            ids.append(queue.enqueue(trigger_kind="scheduled", requested_by="nymrax.seed", **job))
    return ids


def run_item(item: dict[str, Any]) -> dict[str, Any]:
    try:
        out = crew.run_department(item["dept"], item["goal"], tier=item["tier"], title=item["title"],
                                  requested_by=item.get("requested_by", "owner"))
    except Exception as exc:
        queue.finish(item["id"], error=f"{exc.__class__.__name__}: {exc}")
        notify.notify(f"Job failed: {item['title']} ({exc.__class__.__name__})")
        return {"ok": False, "error": str(exc)}
    if not out.get("ok"):
        queue.finish(item["id"], error=out.get("error", "unknown error"))
        return out
    queue.finish(item["id"], result=out.get("answer", ""))
    if item["dept"] == "executive" or item.get("meta", {}).get("notify"):
        notify.notify(f"{item['title']}\n\n{out.get('answer', '')}")
    return out


_last_housekeep = 0.0


def tick(limit: int = 3) -> list[dict[str, Any]]:
    global _last_housekeep
    queue.requeue_stale()
    results = [run_item(item) for item in queue.claim_due(limit=limit)]
    if time.time() - _last_housekeep > 3600:
        approvals.housekeep()
        _last_housekeep = time.time()
    return results


def start_background(interval: int = 60) -> threading.Thread:
    def loop() -> None:
        while True:
            try:
                tick()
            except Exception as exc:  # never let the scheduler thread die
                notify.notify(f"Scheduler error: {exc.__class__.__name__}: {exc}", level="error")
            time.sleep(interval)

    t = threading.Thread(target=loop, name="nymrax-dispatcher", daemon=True)
    t.start()
    return t
