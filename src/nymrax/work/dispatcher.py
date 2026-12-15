"""Runs due work items, one tick at a time, and keeps the house tidy.

``tick()`` claims due items, runs each department crew with its tier
enforced, records the result, and (hourly) expires stale approvals. The
server calls ``tick()`` every minute in a background thread; you can also
run it by hand with ``nymrax work tick``.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable

from .. import notify
from ..approvals import queue as approvals
from ..departments import crew
from . import queue

DEFAULT_JOBS = [
    {"dept": "executive", "title": "Morning briefing", "tier": "readonly", "schedule": "daily@08:00",
     "goal": "Morning briefing to Slack (calendar, email, tasks, weather, news, approvals, failures).",
     "meta": {"kind": "morning_brief"}},
    {"dept": "executive", "title": "Daily digest", "tier": "readonly", "schedule": "daily@18:00",
     "goal": "Fact-only digest: approvals waiting, failed jobs, model spend.", "meta": {"kind": "morning_digest"}},
    {"dept": "agent_ops", "title": "Stuck approvals check", "tier": "readonly", "schedule": "every:3600",
     "goal": "Alert about approved actions that never ran.", "meta": {"kind": "stuck_actions"}},
    {"dept": "agent_ops", "title": "Nightly memory upkeep", "tier": "readonly", "schedule": "daily@03:00",
     "goal": "Re-index the vault for search and distill yesterday's conversations into the learned profile.",
     "meta": {"kind": "memory_upkeep"}},
    {"dept": "agent_ops", "title": "Weekly agent review", "tier": "readonly", "schedule": "weekly@mon@07:00",
     "goal": "Review last week's jobs, failures and model spend. What should change?"},
]


def seed_defaults() -> list[int]:
    """Add the starter schedule once (skips jobs that already exist by title).

    The social pipeline jobs are added too; they do nothing until ``social.enabled: true``."""
    existing = {i["title"] for i in queue.list_items(limit=1000)}
    ids = []
    for job in DEFAULT_JOBS:
        if job["title"] not in existing:
            ids.append(queue.enqueue(trigger_kind="scheduled", requested_by="nymrax.seed", **job))
    from ..social import jobs as social_jobs
    ids += social_jobs.install_seeds()
    from ..review import jobs as review_jobs
    ids += review_jobs.install_seeds()
    return ids


# meta.kind -> handler. A job without a kind runs its department crew on the goal.
KINDS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {}


def kind(name: str) -> Callable[[Callable[[dict[str, Any]], dict[str, Any]]], Callable[[dict[str, Any]], dict[str, Any]]]:
    """Register a job kind: ``@kind("my_job")`` on a function taking the work item."""
    def deco(fn: Callable[[dict[str, Any]], dict[str, Any]]) -> Callable[[dict[str, Any]], dict[str, Any]]:
        KINDS[name] = fn
        return fn
    return deco


@kind("morning_brief")
def _morning_brief(item: dict[str, Any]) -> dict[str, Any]:
    from . import briefing
    return {**briefing.morning_brief(), "notified": True}


@kind("morning_digest")
def _morning_digest(item: dict[str, Any]) -> dict[str, Any]:
    from . import briefing
    return {**briefing.morning_digest(), "notified": True}


@kind("stuck_actions")
def _stuck_actions(item: dict[str, Any]) -> dict[str, Any]:
    """Approved actions that never finished running (a crash between approve and execute)."""
    stuck = [r for r in approvals.list_recent(200)
             if r.status == "approved" and r.payload.get("gate")
             and not approvals.exec_state(r.queue_id, r).get("executed")
             and time.time() - r.updated_at > 900]
    if stuck:
        notify.notify("Approved but never ran:\n" + "\n".join(f"- {r.queue_id}: {r.summary}" for r in stuck),
                      level="error")
    return {"ok": True, "answer": f"{len(stuck)} stuck", "notified": True}


@kind("memory_upkeep")
def _memory_upkeep(item: dict[str, Any]) -> dict[str, Any]:
    from .. import models
    from ..memory import conversation, neural, preferences
    stats = neural.build_index()
    profile = conversation.distill_profile(
        days=1, narrator=lambda system, user: models.chat(user, system=system, purpose="crew",
                                                         agent_id="agent_ops.memory"))
    purged = preferences.purge_older_than(int(item.get("meta", {}).get("purge_days", 365)))
    return {"ok": True, "answer": f"index: {stats}; profile: {'updated' if profile else 'no change'}; "
                                  f"purged {purged} old preferences"}


@kind("youtube_comment_sweep")
def _yt_sweep(item: dict[str, Any]) -> dict[str, Any]:
    from ..integrations import youtube_comments
    res = youtube_comments.run_once()
    return {"ok": True, "answer": str(res)[:2000], "notified": True}


@kind("tool")
def _tool(item: dict[str, Any]) -> dict[str, Any]:
    """Run one READ-ONLY registry tool on a schedule: meta = {"kind": "tool", "tool": name, "args": {...}}."""
    from .. import tools
    meta = item.get("meta") or {}
    t = tools.get(meta.get("tool", ""))
    if t is None or not tools.is_read_only(t):
        return {"ok": False, "error": f"scheduled tool must be an installed read-only tool: {meta.get('tool')}"}
    return {"ok": True, "answer": tools.render(tools.call(t.name, meta.get("args") or {}))}


def run_item(item: dict[str, Any]) -> dict[str, Any]:
    handler = KINDS.get((item.get("meta") or {}).get("kind", ""))
    try:
        if handler:
            out = handler(item)
        else:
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
    if not out.get("notified") and (item["dept"] == "executive" or item.get("meta", {}).get("notify")):
        notify.notify(f"{item['title']}\n\n{out.get('answer', '')}")
    return out


_last_housekeep = 0.0


def tick(limit: int = 3) -> list[dict[str, Any]]:
    global _last_housekeep
    queue.requeue_stale()
    from ..approvals import gate
    for done in gate.run_deferred():  # approved in advance, due now
        if not done.get("ok"):
            notify.notify(f"Approved request {done['queue_id']} did not run: {done.get('error')}", level="error")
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


# Job kinds from other packages register themselves on import (kept last: they import ``kind`` from here).
from ..social import jobs as _social_jobs  # noqa: E402,F401
from ..review import jobs as _review_jobs  # noqa: E402,F401
from ..approvals import redraft as _redraft  # noqa: E402,F401
