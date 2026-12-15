"""The due-slot publisher. It never posts by itself; it files posts for the owner's approval.

``publish_due()`` runs every few minutes (job kind ``publish_due``). Each run:

1. ``reconcile()``: looks at the approvals filed earlier. Approved and executed -> published;
   rejected or cancelled -> closed, and the owner's decision becomes a learning signal.
2. tops up the slot book (``slot_book.ensure_planned``), then walks the due slots.
3. for each due slot it CLAIMS the slot first (one atomic update, so two runs cannot both take it),
   takes the next ready post from the queue and calls the platform's GATED tool. The gate files an
   approval request; nothing is published until the owner approves it in Slack, the dashboard or
   the CLI. The slot then waits as ``filed``.

Two modes, chosen by the owner in ``config.yaml``:

``social.pre_approve: false`` (default)
    Each due post becomes an approval request when its slot arrives.

``social.pre_approve: true``
    The owner approves queued posts AHEAD of time. For every booked slot within
    ``social.pre_approve_lead_hours`` (default 48) the publisher files the real gated request with
    ``not_before=<slot time>``: you read the actual post (text and media) and approve it. The gate keeps
    an approved request waiting and refuses to run it before ``not_before``; at the slot the publisher
    (or ``gate.run_deferred`` on the scheduler tick) runs it, once. This package never approves anything
    and never calls ``approvals.approve``. A request nobody approved by ``late_limit_hours`` after its
    slot is cancelled and the post goes back in the queue.

The gate keeps its own checks either way (secret scan, second-model review of the text, run at most
once). ``repost()`` keeps a per-step state table so a multi-platform post is never double-posted.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

from .. import notify, tools
from ..approvals import gate
from ..approvals import queue as approvals
from . import _db, post_queue, slot_book, voice_learning

log = logging.getLogger(__name__)

OWNER = "social.publisher"


# ---------------------------------------------------------------- calling the gated tools

def _load_tool(name: str) -> Any:
    if name not in post_queue.ALLOWED_TOOLS:
        raise ValueError(f"{name} is not a publishing tool the social pipeline may call")
    from ..integrations import base

    base.all_integrations()  # importing the integrations registers their tools
    t = tools.get(name)
    if t is None:
        raise LookupError(f"tool {name} is not installed")
    if not t.outward:
        raise PermissionError(f"tool {name} is not behind the approval gate; refusing to call it")
    return t


def _file(item: dict[str, Any], requested_by: str = OWNER, not_before: Optional[float] = None) -> dict[str, Any]:
    """Call the platform's gated tool for a queue item. Returns the gate's answer
    (``pending_approval`` with a queue_id, or ``held``)."""
    t = _load_tool(item["tool"])
    args = dict(item["media"])
    args[item["text_arg"]] = item["text"]
    if not_before:
        return t.func(**args, requested_by=requested_by, not_before=not_before)
    return t.func(**args, requested_by=requested_by)


def _exec(rec: Any) -> dict[str, Any]:
    """running / executed / result of an approval request (kept outside the request file)."""
    fn = getattr(approvals, "exec_state", None)
    return dict(fn(rec.queue_id, rec)) if fn else dict(rec.payload)


def _late_limit() -> float:
    return float(_db.settings().get("late_limit_hours", 48)) * 3600


def pre_approve_enabled() -> bool:
    return bool(_db.settings().get("pre_approve", False))


# ---------------------------------------------------------------- reconcile

def reconcile(now: Optional[float] = None) -> dict[str, int]:
    """Close the loop on approvals filed earlier and record the owner's decisions as signals."""
    out = {"published": 0, "rejected": 0, "expired": 0, "failed": 0}
    for item in post_queue.list_items(status=post_queue.FILED, limit=500):
        rec = approvals.get(item["approval_id"] or "")
        if rec is None:
            continue
        slot_rows = _db.query("SELECT id FROM slots WHERE queue_id = ? AND status = 'filed'", (item["id"],))
        slot_id = slot_rows[0]["id"] if slot_rows else None
        if rec.status == approvals.APPROVED and _exec(rec).get("executed"):
            post_queue.set_status(item["id"], post_queue.PUBLISHED, expect=post_queue.FILED,
                                  result=_exec(rec).get("result"))
            if slot_id:
                slot_book.finish(slot_id, "published", now=now)
            voice_learning.record("approve", platform=item["platform"], ref=rec.queue_id, text=item["text"])
            voice_learning.record("publish", platform=item["platform"], ref=f"pub:{item['id']}", text=item["text"])
            out["published"] += 1
        elif rec.status == approvals.REJECTED:
            post_queue.set_status(item["id"], "rejected", expect=post_queue.FILED, note=rec.reason or "")
            if slot_id:
                slot_book.finish(slot_id, "released", note="rejected by the owner", now=now)
            voice_learning.record("reject", platform=item["platform"], ref=rec.queue_id, text=item["text"],
                                  meta={"reason": rec.reason or ""})
            out["rejected"] += 1
        elif rec.status == approvals.CANCELLED:
            failed = (rec.reason or "").startswith("failed")
            post_queue.set_status(item["id"], "failed" if failed else "expired", expect=post_queue.FILED,
                                  note=rec.reason or "")
            if slot_id:
                slot_book.finish(slot_id, "failed" if failed else "expired", note=rec.reason or "", now=now)
            out["failed" if failed else "expired"] += 1
    out.update({f"repost_{k}": v for k, v in _reconcile_repost().items()})
    return out


# ---------------------------------------------------------------- default mode: file at the slot

def _handle_filed_result(item: dict[str, Any], slot: dict[str, Any], res: dict[str, Any], now: float) -> str:
    if res.get("status") == "pending_approval":
        post_queue.set_status(item["id"], post_queue.FILED, approval_id=res["queue_id"], note="waiting for approval")
        slot_book.finish(slot["id"], "filed", note=res["queue_id"], queue_id=item["id"], now=now)
        return "filed"
    post_queue.set_status(item["id"], "held", note=str((res.get("review") or {}).get("notes", "held by the gate")))
    slot_book.finish(slot["id"], "failed", note="held by the gate", queue_id=item["id"], now=now)
    return "held"


def _publish_slot(slot: dict[str, Any], now: float) -> str:
    """Claim a due slot, take the next post, file it. Returns what happened."""
    if now - slot["when"] > _late_limit():
        slot_book.finish(slot["id"], "expired", note="too late to post", now=now)
        return "expired"
    if not slot_book.claim(slot["id"], OWNER, now):
        return "lost"  # another run claimed it first
    item = post_queue.get(slot["queue_id"]) if slot["queue_id"] else post_queue.take(slot["platform"])
    if item is None:
        slot_book.finish(slot["id"], "empty", note="queue empty", now=now)
        return "empty"
    try:
        res = _file(item)
    except Exception as exc:  # nothing was filed (or the gate refused): the post goes back, slot is spent
        attempts = item["attempts"] + 1
        post_queue.set_status(item["id"], "failed" if attempts >= 3 else post_queue.READY,
                              note=f"{exc.__class__.__name__}: {exc}"[:200], bump_attempts=True)
        slot_book.finish(slot["id"], "failed", note=exc.__class__.__name__, queue_id=item["id"], now=now)
        return "error"
    return _handle_filed_result(item, slot, res, now)


# ---------------------------------------------------------------- pre-approve mode

def request_pre_approvals(now: Optional[float] = None) -> dict[str, int]:
    """File the REAL gated request for each booked slot within the lead window, with
    ``not_before=<slot time>``. You read and approve the actual post (text and media); the gate
    keeps it approved but does not run it until the slot time."""
    now = _db.now() if now is None else now
    lead = float(_db.settings().get("pre_approve_lead_hours", 48))
    filed = 0
    for slot in slot_book.upcoming(now, hours=lead):
        if slot["queue_id"]:
            continue
        item = post_queue.take(slot["platform"])
        if item is None:
            continue
        try:
            res = _file(item, not_before=slot["when"])
        except Exception as exc:
            post_queue.set_status(item["id"], post_queue.READY, note=f"{exc.__class__.__name__}: {exc}"[:200],
                                  bump_attempts=True)
            continue
        if res.get("status") == "pending_approval":
            post_queue.set_status(item["id"], post_queue.FILED, approval_id=res["queue_id"],
                                  pre_approval_id=res["queue_id"], note=f"approve ahead for slot {slot['id']}")
            _db.execute("UPDATE slots SET queue_id = ?, status = 'filed', note = ? WHERE id = ? AND status = 'booked'",
                        (item["id"], res["queue_id"], slot["id"]))
            filed += 1
        else:
            post_queue.set_status(item["id"], "held", note=str((res.get("review") or {}).get("notes", "held")))
    return {"filed": filed}


def _run_pre_approved(now: float) -> dict[str, int]:
    """At slot time: run what the owner approved (the gate refuses before ``not_before``), and cancel
    requests nobody approved in time. Never approves anything."""
    out: dict[str, int] = {}

    def tick(what: str) -> None:
        out[what] = out.get(what, 0) + 1

    for item in post_queue.list_items(status=post_queue.FILED, limit=500):
        qid = item["pre_approval_id"]
        if not qid:
            continue
        rec = approvals.get(qid)
        rows = _db.query("SELECT * FROM slots WHERE queue_id = ? AND status = 'filed'", (item["id"],))
        if rec is None or not rows:
            continue
        slot = rows[0]
        if slot["minute"] * 60 > now:
            continue
        late = now - slot["minute"] * 60 > _late_limit()
        if rec.status == approvals.PENDING:
            if late:
                try:
                    approvals.cancel(qid, by="social.publisher", reason="slot passed without approval")
                except (ValueError, KeyError):
                    continue
                post_queue.set_status(item["id"], post_queue.READY, note="slot passed before approval")
                slot_book.finish(slot["id"], "expired", note="not approved in time", now=now)
                tick("expired")
            else:
                tick("waiting")
        elif rec.status == approvals.APPROVED and not _exec(rec).get("executed"):
            res = gate.execute_approved(qid)
            tick("published" if res.get("ok") and not res.get("deferred") else "approved_not_run")
    if out.get("published"):
        reconcile(now)
    return out


# ---------------------------------------------------------------- the entry point

def publish_due(now: Optional[float] = None, limit: int = 10) -> dict[str, Any]:
    now = _db.now() if now is None else now
    result: dict[str, Any] = {"ok": True, "mode": "pre_approve" if pre_approve_enabled() else "approve_at_slot"}
    stale = slot_book.sweep_stale(now)
    if stale:
        notify.notify("Social: claimed slots that never finished (check whether they posted, then release them): "
                      + ", ".join(f"#{s['id']} {s['platform']}" for s in stale), level="error")
    result["reconciled"] = reconcile(now)
    result["planned"] = slot_book.ensure_planned(now)
    report = slot_book.day_report(now=now)
    if not report["ok"]:
        notify.notify("Social: the slot book has collisions today: " + "; ".join(report["collisions"][:5]),
                      level="error")
    if pre_approve_enabled():
        result["pre_approvals"] = request_pre_approvals(now)
    outcomes: dict[str, int] = {}
    if pre_approve_enabled():
        outcomes.update(_run_pre_approved(now))
        for slot in slot_book.due(now, limit=500):  # booked slots no post was filed for
            if now - slot["when"] > _late_limit():
                slot_book.finish(slot["id"], "expired", note="no post filed for this slot", now=now)
                outcomes["expired"] = outcomes.get("expired", 0) + 1
    else:
        for slot in slot_book.due(now, limit=limit):
            what = _publish_slot(slot, now)
            outcomes[what] = outcomes.get(what, 0) + 1
    result["slots"] = outcomes
    result["swept_stale_posts"] = post_queue.sweep(now)
    return result


# ---------------------------------------------------------------- repost: never double-post

def repost(key: str, steps: list[dict[str, Any]], *, requested_by: str = "social.repost") -> dict[str, Any]:
    """File the same post on several platforms, one step each, in order.

    ``steps`` = [{"platform": "x", "tool": "x_post", "args": {...}}, ...]. ``key`` names the post
    (for example a hash of the source video). A step already filed or done is skipped, so calling
    this again after a crash or a retry never files a second copy. A step that failed to file is
    retried; one the gate held is left alone until ``repost_reset``.
    """
    state: dict[str, str] = {}
    for step in steps:
        platform = str(step["platform"])
        tool_name = str(step["tool"])
        now = _db.now()
        claimed = _db.execute("INSERT OR IGNORE INTO repost (key, platform, tool, status, updated_at) "
                              "VALUES (?,?,?,?,?)", (key, platform, tool_name, "filing", now)) == 1
        if not claimed:
            claimed = _db.execute("UPDATE repost SET status = 'filing', updated_at = ? "
                                  "WHERE key = ? AND platform = ? AND status = 'failed'", (now, key, platform)) == 1
        if not claimed:
            state[platform] = _repost_status(key, platform)
            continue
        try:
            t = _load_tool(tool_name)
            res = t.func(**dict(step.get("args") or {}), requested_by=requested_by)
        except Exception as exc:
            _db.execute("UPDATE repost SET status = 'failed', note = ?, updated_at = ? WHERE key = ? AND platform = ?",
                        (f"{exc.__class__.__name__}: {exc}"[:200], _db.now(), key, platform))
            state[platform] = "failed"
            continue
        if res.get("status") == "pending_approval":
            _db.execute("UPDATE repost SET status = 'filed', approval_id = ?, updated_at = ? "
                        "WHERE key = ? AND platform = ?", (res["queue_id"], _db.now(), key, platform))
            state[platform] = "filed"
        else:
            _db.execute("UPDATE repost SET status = 'held', note = ?, updated_at = ? WHERE key = ? AND platform = ?",
                        (str((res.get("review") or {}).get("notes", ""))[:200], _db.now(), key, platform))
            state[platform] = "held"
    return {"ok": True, "key": key, "steps": state}


def _repost_status(key: str, platform: str) -> str:
    rows = _db.query("SELECT status FROM repost WHERE key = ? AND platform = ?", (key, platform))
    return rows[0]["status"] if rows else "none"


def repost_state(key: str) -> dict[str, dict[str, Any]]:
    return {r["platform"]: {"status": r["status"], "approval_id": r["approval_id"], "note": r["note"]}
            for r in _db.query("SELECT * FROM repost WHERE key = ?", (key,))}


def repost_reset(key: str, platform: str) -> bool:
    """Forget a held or failed step so it can be filed again. Never resets a filed or done step."""
    return _db.execute("DELETE FROM repost WHERE key = ? AND platform = ? AND status IN ('held', 'failed')",
                       (key, platform)) == 1


def _reconcile_repost() -> dict[str, int]:
    out = {"done": 0, "rejected": 0}
    for r in _db.query("SELECT key, platform, approval_id FROM repost WHERE status = 'filed'"):
        rec = approvals.get(r["approval_id"] or "")
        if rec is None:
            continue
        if rec.status == approvals.APPROVED and _exec(rec).get("executed"):
            _db.execute("UPDATE repost SET status = 'done', result = ?, updated_at = ? WHERE key = ? AND platform = ?",
                        (json.dumps(_exec(rec).get("result"), default=str), _db.now(), r["key"], r["platform"]))
            out["done"] += 1
        elif rec.status in (approvals.REJECTED, approvals.CANCELLED):
            _db.execute("UPDATE repost SET status = 'rejected', note = ?, updated_at = ? "
                        "WHERE key = ? AND platform = ?",
                        (rec.reason or rec.status, _db.now(), r["key"], r["platform"]))
            out["rejected"] += 1
    return out
