"""The front door: every surface (CLI, Slack, voice, avatar, phone, HTTP) calls
:func:`handle`.

Order of routing, most deterministic first:

1. Approval commands: ``approve apv-...`` / ``reject apv-... because ...``
2. Delegation: ``ask claude to ...``, ``have codex ...``
3. Department jobs: ``marketing: write three hooks about ...`` or ``/dept sales ...``
4. Tool triggers: weather, email, calendar, cameras ... (regex, no guessing)
5. The model, with the tool list, recent conversation and vault notes. It may
   ask for ONE tool call by replying with a JSON line; Nymrax runs it and the
   model then answers with the real result. It can never fake a tool result,
   because the tool output is inserted by code, not written by the model.
"""
from __future__ import annotations

import json
import re
import time
from collections import defaultdict, deque
from typing import Any

from .. import agents, config, models, tools
from ..approvals import gate, queue
from ..departments import all_departments, run_department
from ..integrations import base as integrations
from ..memory import vault

_HISTORY: dict[str, deque[dict[str, str]]] = defaultdict(lambda: deque(maxlen=12))
_APPROVE = re.compile(r"^\s*(approve|reject)\s+(apv-[\w-]+)(?:\s+(?:because\s+)?(.*))?$", re.I)
_DELEGATE = re.compile(r"^\s*(?:ask|have|tell|get)\s+(claude(?: code)?|codex|gemini|agy|antigravity|cursor|ollama)"
                       r"\s+(?:to\s+)?(.+)$", re.I | re.S)
_DEPT = re.compile(r"^\s*(?:/dept\s+)?([a-z_]+)\s*[:,]\s*(.+)$|^\s*/dept\s+([a-z_]+)\s+(.+)$", re.I | re.S)
_TOOL_CALL = re.compile(r"\{\s*\"tool\"\s*:\s*\"([\w.-]+)\"\s*,\s*\"args\"\s*:\s*(\{.*?\})\s*\}", re.S)

# Surfaces where the owner is the one typing. Others (mcp, n8n, ...) can ask questions,
# file requests and run departments, but can't approve, start coding agents or billed sessions.
TRUSTED_SURFACES = {"cli", "dashboard", "slack", "voice", "avatar", "phone", "api"}
_loaded = False


def _ensure_loaded() -> None:
    global _loaded
    if not _loaded:
        integrations.load_enabled()  # importing registers the tools
        _loaded = True


def _model_tools() -> list[tools.Tool]:
    return [t for t in _enabled_tools() if t.model_callable]


def _enabled_tools() -> list[tools.Tool]:
    s = config.load()
    return [t for t in tools.all_tools()
            if t.integration in {"core"} or s.demo or s.integration_enabled(t.integration)]


def _fmt(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, dict) and result.get("status") == "pending_approval":
        return (f"I've filed that for your approval ({result['queue_id']}): {result.get('summary', '')}. "
                f"Say `approve {result['queue_id']}` to go ahead.")
    if isinstance(result, dict) and result.get("status") == "held":
        return f"The reviewer held this and it was not queued: {result.get('review', {}).get('notes', '')}"
    return json.dumps(result, indent=2, default=str)[:4000]


def _system() -> str:
    s = config.load()
    profile = vault.profile_text() or "(The owner has not written their profile yet.)"
    return (
        f"You are {s.get('assistant_name', 'Nymrax')}, the owner's personal AI. Be direct, warm and brief.\n"
        "Never invent facts or tool results. If a tool can answer, ask for it with ONE line of JSON exactly like\n"
        '{"tool": "<name>", "args": {...}} and nothing else. Otherwise answer normally.\n'
        "Outward actions (posting, sending, spending, deleting) only ever create an approval request.\n\n"
        f"Tools:\n{tools.describe(_model_tools())}\n\n"
        f"Departments you can hand bigger jobs to (the owner types 'dept: goal'): "
        f"{', '.join(all_departments())}\n\n## The owner and house rules\n{profile}"
    )


def handle(text: str, *, surface: str = "cli", user: str = "owner", session: str = "") -> dict[str, Any]:
    """Answer one request. Returns {answer, route, ...}."""
    _ensure_loaded()
    started = time.time()
    text = (text or "").strip()
    if not text:
        return {"answer": "", "route": "empty"}
    key = session or f"{surface}:{user}"
    out = _route(text, surface=surface, user=user, key=key)
    out["seconds"] = round(time.time() - started, 2)
    _HISTORY[key].append({"role": "user", "content": text})
    _HISTORY[key].append({"role": "assistant", "content": out.get("answer", "")})
    return out


def _route(text: str, *, surface: str, user: str, key: str) -> dict[str, Any]:
    m = _APPROVE.match(text)
    if m:
        if surface not in TRUSTED_SURFACES:
            return {"answer": "Approvals can't be decided from this surface.", "route": "approval"}
        verb, qid, reason = m.group(1).lower(), m.group(2), (m.group(3) or "").strip()
        try:
            if verb == "approve":
                queue.approve(qid, by=user, via=surface, reason=reason)
                res = gate.execute_approved(qid)
                if not res.get("ok"):
                    msg = f"Approved {qid}, but it did not run: {res.get('error')}"
                elif res.get("note") and "recommendation" in res["note"]:
                    msg = f"Approved {qid}. It was a recommendation, so there was nothing to run automatically."
                else:
                    msg = f"Approved {qid}. Done."
            else:
                queue.reject(qid, by=user, via=surface, reason=reason)
                msg = f"Rejected {qid}."
        except (KeyError, ValueError) as exc:
            msg = str(exc)
        return {"answer": msg, "route": "approval"}

    m = _DELEGATE.match(text)
    if m:
        if surface not in TRUSTED_SURFACES:
            return {"answer": "Coding agents can only be started by the owner (terminal, dashboard, Slack, "
                              "phone or voice).", "route": "delegate", "refused": True}
        res = agents.run(m.group(1), m.group(2).strip())
        answer = res.get("output") if res.get("ok") else f"{m.group(1)} could not do it: {res.get('error')}"
        return {"answer": answer, "route": "delegate", "agent": res.get("agent", m.group(1))}

    m = _DEPT.match(text)
    if m:
        dept = (m.group(1) or m.group(3) or "").lower()
        goal = (m.group(2) or m.group(4) or "").strip()
        if dept in all_departments():
            res = run_department(dept, goal, requested_by=user)
            answer = res.get("answer") or res.get("error", "")
            if res.get("saved_to"):
                answer += f"\n\n(Saved to {res['saved_to']})"
            if res.get("queue_id"):
                answer += f"\n\n(Filed for your approval: {res['queue_id']})"
            return {"answer": answer, "route": "department", "dept": dept, "tier": res.get("tier")}

    hit = tools.match(text)
    if hit and hit[0] in _enabled_tools():
        t, args = hit
        if not t.model_callable and surface not in TRUSTED_SURFACES:
            return {"answer": f"{t.name} can only be started by the owner.", "route": "tool", "refused": True}
        try:
            return {"answer": _fmt(t(**args)), "route": "tool", "tool": t.name}
        except Exception as exc:
            return {"answer": f"{t.name} failed: {exc}", "route": "tool", "tool": t.name, "error": True}

    return _ask_model(text, key=key)


def _ask_model(text: str, *, key: str) -> dict[str, Any]:
    notes = vault.context_for(text)
    msgs = list(_HISTORY[key])
    content = text if not notes else f"{text}\n\n(Possibly relevant notes from my vault:\n{notes})"
    msgs.append({"role": "user", "content": content})
    try:
        reply = models.chat(msgs, system=_system(), agent_id="router")
    except models.ModelError as exc:
        return {"answer": f"I couldn't reach the model: {exc}", "route": "model", "error": True}
    call = _TOOL_CALL.search(reply)
    if not call:
        return {"answer": reply, "route": "model"}
    name = call.group(1)
    t = tools.get(name)
    if t is None or t not in _model_tools():
        return {"answer": f"(The model asked for a tool I don't have: {name}.)", "route": "model"}
    try:
        args = json.loads(call.group(2))
        result = _fmt(t(**args))
    except Exception as exc:
        result = f"error: {exc}"
    msgs += [{"role": "assistant", "content": reply},
             {"role": "user", "content": f"Tool {name} returned:\n{result}\n\nNow answer my request using this."}]
    try:
        final = models.chat(msgs, system=_system(), agent_id="router")
    except models.ModelError:
        final = result
    if _TOOL_CALL.search(final):
        final = result  # one tool hop only
    return {"answer": final, "route": "model+tool", "tool": name}
