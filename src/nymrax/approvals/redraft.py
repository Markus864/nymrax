"""Redraft on reject: a rejected post goes back to the marketing crew with the owner's reason, and the new
draft is filed as a NEW approval request through the same gate (review, secret scan, media check).

``start(rec, reason)`` queues a work item (kind ``redraft_post``); the scheduler runs it. Import this module
where you start the scheduler so the kind is registered::

    from nymrax.approvals import redraft  # noqa: F401

Settings (``approvals.redraft``): ``enabled`` (true), ``kinds`` (["post_content"]), ``department``
("marketing"), ``max_rounds`` (2: a draft that was itself a redraft is redrafted at most this many times).
Nothing is ever posted from here; the new request waits for the owner like any other.
"""
from __future__ import annotations

import re
from typing import Any

from .. import config, notify
from ..work.dispatcher import kind
from . import gate, once, queue

_PROMPT = """The owner rejected this draft. Write one new draft for the same purpose that fixes what they objected to.

REJECTED DRAFT:
{text}

THE OWNER'S REASON:
{reason}

Reply with ONLY the new text, ready to publish: no preface, no quotes, no explanation."""


def settings() -> dict[str, Any]:
    raw = config.load().get("approvals.redraft") or {}
    return {"enabled": raw.get("enabled", True), "kinds": raw.get("kinds") or ["post_content"],
            "department": raw.get("department") or "marketing", "max_rounds": int(raw.get("max_rounds", 2))}


def text_field(args: dict[str, Any]) -> str | None:
    return next((k for k in gate._TEXT_ARGS if isinstance(args.get(k), str) and args[k].strip()), None)


def eligible(rec: queue.ApprovalRecord) -> str:
    """'' when this rejected request may be redrafted, else why not."""
    cfg = settings()
    if not cfg["enabled"]:
        return "redraft is off"
    if rec.action_kind not in cfg["kinds"] or not rec.payload.get("gate"):
        return "not a post"
    if text_field((rec.payload.get("args") or {})) is None:
        return "no text to rewrite"
    if int(rec.payload.get("redraft_round") or 0) >= cfg["max_rounds"]:
        return f"already redrafted {cfg['max_rounds']} times"
    return ""


def start(rec: queue.ApprovalRecord, reason: str = "") -> dict[str, Any]:
    """Queue a redraft of a rejected request (once per request)."""
    why = eligible(rec)
    if why:
        return {"queued": False, "why": why}
    if not once.claim(f"redraft:{rec.queue_id}"):
        return {"queued": False, "why": "already queued"}
    from ..work import queue as work

    item = work.enqueue(dept=settings()["department"], tier="readonly", trigger_kind="manual",
                        title=f"Redraft {rec.queue_id}", requested_by="approvals.redraft",
                        goal=f"Redraft the rejected request {rec.queue_id}.",
                        meta={"kind": "redraft_post", "queue_id": rec.queue_id, "reason": reason[:500]})
    return {"queued": True, "work_item": item}


def _clean(answer: str) -> str:
    t = (answer or "").strip()
    t = re.sub(r"^```[a-z]*\n|\n```$", "", t).strip()
    return t.strip('"').strip() if t.count('"') == 2 and t.startswith('"') else t


def run(queue_id: str, reason: str = "") -> dict[str, Any]:
    rec = queue.get(queue_id)
    if rec is None or rec.status != queue.REJECTED:
        return {"ok": False, "error": f"{queue_id} is not a rejected request"}
    why = eligible(rec)
    if why:
        return {"ok": True, "answer": f"not redrafted: {why}"}
    args = dict(rec.payload.get("args") or {})
    field = text_field(args)
    from ..departments import crew

    out = crew.run_department(settings()["department"], _PROMPT.format(
        text=args[field], reason=reason or "no reason given; try a clearly different angle"),
        tier="readonly", title=f"Redraft of {queue_id}", requested_by="approvals.redraft")
    if not out.get("ok"):
        return {"ok": False, "error": out.get("error", "the crew could not write a draft")}
    new = _clean(str(out.get("answer") or ""))
    if not new or new.strip() == args[field].strip():
        return {"ok": False, "error": "the crew gave no new draft"}
    args[field] = new
    filed = gate.refile(rec.payload["gate"], args, requested_by="approvals.redraft",
                        extra_payload={"redraft_of": queue_id,
                                       "redraft_round": int(rec.payload.get("redraft_round") or 0) + 1})
    if filed.get("status") != "pending_approval":
        notify.notify(f"A redraft of {queue_id} was not filed: {filed.get('summary')}", level="warning")
        return {"ok": True, "answer": f"redraft not filed: {filed.get('summary')}", "notified": True}
    notify.notify(f"Redraft of {queue_id} is waiting for you as {filed['queue_id']}.")
    return {"ok": True, "answer": f"filed {filed['queue_id']}", "queue_id": filed["queue_id"], "notified": True}


@kind("redraft_post")
def _redraft_post(item: dict[str, Any]) -> dict[str, Any]:
    meta = item.get("meta") or {}
    return run(str(meta.get("queue_id", "")), str(meta.get("reason", "")))
