"""Read-only tools about Nymrax itself: approvals waiting, spend, jobs and agents.

Departments (executive, finance, agent_ops, it_eng) and the planner use these to
answer "what needs my approval?", "what did the models cost today?" and
"did anything fail?". Nothing here changes anything.
"""
from __future__ import annotations

import time

from .tools import tool


@tool("list_approvals", "What is waiting for the owner's approval right now (id, kind, summary, age).",
      triggers=(r"\b(?:what(?:'s| is)? (?:waiting|pending)|pending approvals|needs? my approval)\b",))
def list_approvals() -> str:
    from .approvals import queue
    pending = queue.list_pending()
    if not pending:
        return "Nothing is waiting for approval."
    now = time.time()
    return "\n".join(f"- {r.queue_id} [{r.action_kind}] {r.summary} (from {r.requested_by}, "
                     f"{int((now - r.created_at) / 3600)}h old)" for r in pending[:25])


@tool("cost_report", "Model spend today: total, daily cap, and spend per provider and model.")
def cost_report() -> str:
    from .cost import guard
    st = guard.status()
    lines = [f"Today ({st['day']}): ${st['total_usd']} of ${st['cap_usd'] or 'no'} cap."]
    lines += [f"- {m['provider']}/{m['model']}: {m['calls']} calls, ${m['usd']}" for m in st["by_model"]]
    return "\n".join(lines)


@tool("agent_status", "Scheduled jobs (last run, next run, last error) and which coding agents are installed.")
def agent_status() -> str:
    from .agents import mesh
    from .work import queue
    now = time.time()
    lines = ["Jobs:"]
    for i in queue.list_items(limit=50):
        nxt = f"in {int(((i.get('due_at') or now) - now) / 60)} min" if i.get("due_at") else "-"
        err = f" LAST ERROR: {(i.get('error') or '')[:100]}" if i.get("error") else ""
        lines.append(f"- #{i['id']} {i['title']} [{i['dept']}] {i['status']}, runs {i['run_count']}, next {nxt}{err}")
    avail = mesh.available()
    lines.append("Coding agents installed: " + (", ".join(k for k, v in avail.items() if v) or "none"))
    return "\n".join(lines)
