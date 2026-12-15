"""Run a department's team on a goal.

A team is a short, fixed pipeline (for example Strategist -> Writer -> Editor).
Each role sees the goal, the owner's profile and rules, relevant vault notes
and the previous role's work, and hands its result on. Fixed pipelines are
slower than one prompt but far more reliable than letting agents decide
among themselves who talks next.

What happens to the result depends on the department's tier:

* execute  -> saved to the vault under ``20-Output/<dept>/`` (a draft, never published)
* propose  -> filed as an approval request for the owner
* readonly -> returned as a report
"""
from __future__ import annotations

import time
from typing import Any

from .. import models
from ..approvals import queue
from ..memory import vault
from . import registry

TIER_RULES = {
    "execute": "You may produce finished drafts. You cannot publish, send, buy or delete anything: "
               "those always wait for the owner's approval.",
    "propose": "You only analyse and recommend. End with a clear RECOMMENDATION the owner can approve or reject.",
    "readonly": "You only read and report. Do not suggest that you took any action.",
}


def _system(dept: registry.Department, role: registry.Role, tier: str) -> str:
    profile = vault.profile_text() or "The owner has not filled in their profile yet."
    return (
        f"You are the {role.title} in the {dept.label} department of the owner's personal AI company.\n"
        f"Department mission: {dept.mission}\nYour job: {role.job}\n"
        f"Permission: {TIER_RULES[tier]}\n"
        "Never invent facts, numbers, tool results or sources. If you do not know, say so.\n\n"
        f"## About the owner and the house rules\n{profile}"
    )


def run_department(dept_key: str, goal: str, *, tier: str | None = None, title: str | None = None,
                   requested_by: str = "owner") -> dict[str, Any]:
    dept = registry.get(dept_key)
    if dept is None:
        return {"ok": False, "error": f"unknown or disabled department '{dept_key}'"}
    tier = registry.effective_tier(dept_key, tier or dept.tier)
    title = title or goal[:60]
    notes = vault.context_for(goal)
    started = time.time()
    work = ""
    steps = []
    for i, role in enumerate(dept.team):
        prompt = f"Goal: {goal}\n"
        if notes:
            prompt += f"\nRelevant notes from the vault:\n{notes}\n"
        if work:
            prompt += f"\nWork so far (from the previous teammate):\n{work}\n"
        prompt += ("\nDo your part and return only your result." if i < len(dept.team) - 1
                   else "\nYou are last: return the final result for the owner.")
        work = models.chat(prompt, system=_system(dept, role, tier), purpose="crew",
                           agent_id=f"{dept_key}.{role.title.lower().replace(' ', '_')}")
        steps.append({"role": role.title, "chars": len(work)})
    result: dict[str, Any] = {"ok": True, "dept": dept_key, "tier": tier, "answer": work,
                              "steps": steps, "seconds": round(time.time() - started, 1)}
    if tier == "execute":
        path = vault.save_output(dept_key, title, work)
        result["saved_to"] = str(path)
    elif tier == "propose":
        rec = queue.enqueue(action_kind="autonomous_proposal", summary=f"[{dept.label}] {title}",
                            requested_by=f"dept.{dept_key}", payload={"recommendation": work, "goal": goal})
        result["queue_id"] = rec.queue_id
    vault.log(f"{dept.label} ran '{title}' ({tier}, {result['seconds']}s)", source=dept_key)
    return result
