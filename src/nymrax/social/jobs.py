"""Scheduler job kinds for the social pipeline.

Importing this module registers the kinds with ``nymrax.work.dispatcher``:

``post_queue_fill``  top up each stream's queue (crew + second-model review)
``publish_due``      reconcile approvals, plan slots, file due posts for approval
``stats_collect``    daily per-platform stats
``voice_learn``      nightly learned-voice note
``reply_drafts``     reply drafts for new comments, filed for approval

All of them do nothing until ``social.enabled: true`` is set in config.yaml.
``SEED_JOBS`` lists the schedules we recommend; ``install_seeds()`` adds the missing ones.
"""
from __future__ import annotations

from typing import Any

from .. import notify
from ..work.dispatcher import kind
from . import _db

SEED_JOBS: list[dict[str, Any]] = [
    {"dept": "marketing", "title": "Social: top up the post queue", "tier": "execute", "schedule": "every:21600",
     "goal": "Top up the social post queue (pre-written, reviewed posts).", "meta": {"kind": "post_queue_fill"}},
    {"dept": "marketing", "title": "Social: publish due posts", "tier": "execute", "schedule": "every:300",
     "goal": "File due social posts for approval and close the loop on earlier ones.",
     "meta": {"kind": "publish_due"}},
    {"dept": "marketing", "title": "Social: collect stats", "tier": "readonly", "schedule": "daily@05:00",
     "goal": "Collect per-platform post stats.", "meta": {"kind": "stats_collect"}},
    {"dept": "marketing", "title": "Social: learn the voice", "tier": "readonly", "schedule": "daily@04:30",
     "goal": "Rewrite the marketing learned-voice note from recent signals.", "meta": {"kind": "voice_learn"}},
    {"dept": "customer_success", "title": "Social: reply drafts", "tier": "execute", "schedule": "every:14400",
     "goal": "Draft replies to new comments and file them for approval.", "meta": {"kind": "reply_drafts"}},
]


def install_seeds() -> list[int]:
    """Add the recommended social jobs that do not exist yet (matched by title)."""
    from ..work import queue

    existing = {i["title"] for i in queue.list_items(limit=1000)}
    return [queue.enqueue(trigger_kind="scheduled", requested_by="nymrax.social", **job)
            for job in SEED_JOBS if job["title"] not in existing]


def _off() -> dict[str, Any]:
    return {"ok": True, "answer": "social pipeline is off (set social.enabled: true in config.yaml)"}


@kind("post_queue_fill")
def _fill(item: dict[str, Any]) -> dict[str, Any]:
    if not _db.enabled():
        return _off()
    from . import post_queue

    res = post_queue.fill((item.get("meta") or {}).get("platform"))
    admitted = sum(v.get("admitted", 0) for v in res["platforms"].values())
    held = sum(v.get("held", 0) for v in res["platforms"].values())
    errors = {p: v["error"] for p, v in res["platforms"].items() if "error" in v}
    if errors:
        notify.notify("Social post queue: top-up problems (the queue keeps what it has): "
                      + "; ".join(f"{p}: {e}" for p, e in errors.items()), level="error")
    return {"ok": True, "answer": f"queued {admitted}, held {held}, problems {len(errors)}", "notified": bool(errors)}


@kind("publish_due")
def _publish(item: dict[str, Any]) -> dict[str, Any]:
    if not _db.enabled():
        return _off()
    from . import publisher

    res = publisher.publish_due()
    slots = res.get("slots", {})
    summary = ", ".join(f"{k} {v}" for k, v in slots.items()) or "nothing due"
    if slots.get("empty"):
        notify.notify(f"Social: {slots['empty']} slot(s) came up with an empty queue. Top up the queue.")
    filed = slots.get("filed", 0)
    if filed:
        notify.notify(f"Social: {filed} post(s) filed for your approval. Approve them with `nymrax approvals`.")
    return {"ok": True, "answer": f"{res['mode']}: {summary}", "notified": bool(filed or slots.get("empty"))}


@kind("stats_collect")
def _stats(item: dict[str, Any]) -> dict[str, Any]:
    if not _db.enabled():
        return _off()
    from . import stats

    res = stats.collect()
    if res["missing"]:
        notify.notify("Social stats: no data today for " + ", ".join(res["missing"]), level="error")
    return {"ok": True, "answer": f"{len(res['platforms']) - len(res['missing'])} platforms collected, "
                                  f"missing: {', '.join(res['missing']) or 'none'}", "notified": bool(res["missing"])}


@kind("voice_learn")
def _voice(item: dict[str, Any]) -> dict[str, Any]:
    if not _db.enabled():
        return _off()
    from . import voice_learning

    res = voice_learning.synth()
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error", "voice synthesis failed")}
    return {"ok": True, "answer": "voice note rewritten" if res.get("written") else res.get("reason", "unchanged")}


@kind("reply_drafts")
def _replies(item: dict[str, Any]) -> dict[str, Any]:
    if not _db.enabled():
        return _off()
    from . import replies

    res = replies.run_once()
    return {"ok": True, "answer": f"{len(res['filed'])} drafts filed, {res['skipped']} skipped, "
                                  f"{res['gone']} gone, {res['held']} held", "notified": True}
