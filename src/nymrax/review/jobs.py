"""Scheduler job for review health. Import this module once at start-up so the kind is registered::

    from nymrax.review import jobs  # noqa: F401

``install_seeds()`` adds the recommended schedule (every 15 minutes) if it is not there yet.
"""
from __future__ import annotations

import json
import time
from typing import Any

from .. import config, notify
from ..work.dispatcher import kind
from . import health, reviewers, tech_review

SEED_JOBS: list[dict[str, Any]] = [
    {"dept": "agent_ops", "title": "Review health", "tier": "readonly", "schedule": "every:900",
     "goal": "Re-probe reviewers that hit a usage limit and alert when none is available.",
     "meta": {"kind": "review_health"}},
]


def install_seeds() -> list[int]:
    from ..work import queue

    existing = {i["title"] for i in queue.list_items(limit=1000)}
    return [queue.enqueue(trigger_kind="scheduled", requested_by="nymrax.review", **job)
            for job in SEED_JOBS if job["title"] not in existing]


def _alert_state():
    return config.load().data_dir / "review_alerted.json"


def health_tick() -> dict[str, Any]:
    """Probe reviewers whose limit time is up; alert (at most hourly) when no reviewer is available."""
    out: dict[str, Any] = {"probed": {}}
    for key in health.due_for_probe():
        out["probed"][key] = tech_review.probe(key)
    for chain_kind in ("text", "picture"):
        chain = reviewers.build_chain(chain_kind)
        out[f"{chain_kind}_available"] = [r.key for r in chain if not health.is_down(r.key)]
        if chain and not out[f"{chain_kind}_available"]:
            last = 0.0
            try:
                last = float(json.loads(_alert_state().read_text(encoding="utf-8")).get(chain_kind, 0))
            except (OSError, ValueError):
                pass
            if time.time() - last > 3600:
                why = "; ".join(f"{k}: {v.get('why', '')}" for k, v in health.entries().items() if v.get("down_until"))
                notify.notify(f"No {chain_kind} reviewer is available, so content that needs review is held "
                              f"(never posted unreviewed). {why}", level="warning")
                try:
                    st = json.loads(_alert_state().read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    st = {}
                st[chain_kind] = time.time()
                _alert_state().write_text(json.dumps(st), encoding="utf-8", newline="\n")
    return out


@kind("review_health")
def _review_health(item: dict[str, Any]) -> dict[str, Any]:
    res = health_tick()
    return {"ok": True, "answer": json.dumps(res, default=str)[:1500], "notified": True}
