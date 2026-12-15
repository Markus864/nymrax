"""n8n: let your assistant look at, and carefully drive, your own n8n.

n8n is a workflow tool you host yourself (or rent as n8n Cloud). Nymrax talks to
its public REST API with an API key:

* list workflows and read recent executions (read-only, not gated)
* activate / deactivate / re-activate a workflow (gated: kind ``change_code``)
* trigger a workflow through its webhook URL (gated: kind ``other``). Only a webhook you mark
  BOTH ``safe: true`` and ``read_only: true`` in ``config.yaml`` runs without approval; by
  writing both you are saying that workflow reads and returns data and never posts, sends,
  pays, deletes or changes anything anywhere.

n8n 2.x trap: if you edit an ACTIVE workflow through the API (or Nymrax edits
it for you), n8n saves a draft and keeps running the old version. Deactivate and
activate the workflow again for the change to go live. ``n8n_reactivate`` does
exactly that, and is gated like the other state changes.

Example ``config.yaml`` block::

    integrations:
      n8n:
        enabled: true
        base_url: http://localhost:5678
        webhooks:
          ask-nymrax:   {path: ask-nymrax, safe: true, read_only: true}
          nightly-sync: {url: "https://n8n.example.com/webhook/nightly-sync"}
"""
from __future__ import annotations

import re
from typing import Any

import requests

from .. import config
from ..approvals.gate import requires_approval
from ..tools import tool
from .base import Integration, Secret

INTEGRATION = Integration(
    name="n8n",
    label="n8n",
    category="automation",
    description=("See your n8n workflows and recent runs, switch workflows on or off, and trigger "
                 "webhooks. Changes and unsafe triggers wait for your approval."),
    secrets=(
        Secret("N8N_API_KEY", "n8n API key",
               "n8n > Settings > n8n API > Create an API key"),
        Secret("N8N_WEBHOOK_SECRET", "Shared secret sent with webhook triggers (optional)",
               "Any long random string; set the same value in the webhook's Header Auth credential",
               optional=True),
    ),
    software=("n8n (self-hosted with Docker or npm, or n8n Cloud)",),
    settings={
        "enabled": False,
        "base_url": "http://localhost:5678",
        # name -> {path: "my-hook"} or {url: "https://..."}. To skip approval an entry needs BOTH
        # safe: true and read_only: true, and that n8n workflow must really be read-only.
        "webhooks": {},
        "webhook_secret_header": "X-Nymrax-Key",
        "timeout_seconds": 30,
    },
    docs="integrations/n8n.md",
    paid=False,
)

_DEMO_WORKFLOWS = [
    {"id": "demo-1", "name": "Morning news digest", "active": True},
    {"id": "demo-2", "name": "Ask Nymrax (webhook)", "active": True},
    {"id": "demo-3", "name": "Daily text-post drafter", "active": False},
]
_DEMO_EXECUTIONS = [
    {"id": "9001", "workflowId": "demo-1", "status": "success", "startedAt": "2026-01-05T08:00:02Z"},
    {"id": "9000", "workflowId": "demo-2", "status": "success", "startedAt": "2026-01-05T07:41:10Z"},
    {"id": "8999", "workflowId": "demo-3", "status": "error", "startedAt": "2026-01-04T09:00:01Z"},
]


# ---------------------------------------------------------------- helpers
def _cfg() -> dict[str, Any]:
    return config.load().integration("n8n")


def _base() -> str:
    return str(_cfg().get("base_url") or "http://localhost:5678").rstrip("/")


def _timeout() -> float:
    return float(_cfg().get("timeout_seconds") or 30)


def _api(method: str, path: str, **kwargs: Any) -> Any:
    key = config.secret("N8N_API_KEY")
    if not key:
        raise RuntimeError("N8N_API_KEY is not set (add it to your .env)")
    r = requests.request(method, f"{_base()}/api/v1/{path.lstrip('/')}",
                         headers={"X-N8N-API-KEY": key, "Accept": "application/json"},
                         timeout=_timeout(), **kwargs)
    if not r.ok:
        raise RuntimeError(f"n8n {method} {path}: HTTP {r.status_code}")
    return r.json() if r.content else {}


def _rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        return list(payload.get("data") or [])
    return list(payload or [])


def _webhook_entry(name: str) -> dict[str, Any] | None:
    hooks = _cfg().get("webhooks") or {}
    entry = hooks.get(name)
    if entry is None:  # forgiving: case-insensitive, dashes or spaces
        norm = re.sub(r"[\s_]+", "-", name.strip().lower())
        for k, v in hooks.items():
            if re.sub(r"[\s_]+", "-", str(k).lower()) == norm:
                entry = v
                break
    return dict(entry) if isinstance(entry, dict) else None


def _webhook_url(entry: dict[str, Any]) -> str:
    if entry.get("url"):
        return str(entry["url"])
    path = str(entry.get("path", "")).strip("/")
    if not path:
        raise ValueError("webhook needs either 'url' or 'path'")
    return f"{_base()}/webhook/{path}"


def _fire_webhook(entry: dict[str, Any], payload: dict[str, Any]) -> str:
    headers: dict[str, str] = {}
    secret = config.secret("N8N_WEBHOOK_SECRET")
    if secret:
        headers[str(_cfg().get("webhook_secret_header") or "X-Nymrax-Key")] = secret
    r = requests.post(_webhook_url(entry), json=payload or {}, headers=headers, timeout=_timeout())
    if not r.ok:
        raise RuntimeError(f"webhook returned HTTP {r.status_code}")
    return (r.text or "").strip()[:1000] or "triggered (empty reply)"


def _fmt_workflows(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "No workflows found."
    lines = [f"- [{'on ' if w.get('active') else 'off'}] {w.get('name')} (id {w.get('id')})" for w in rows]
    return f"{len(rows)} workflow(s):\n" + "\n".join(lines)


# ---------------------------------------------------------------- read-only tools
@tool("n8n_list_workflows", "List your n8n workflows with on/off state and id. Args: active_only (bool, optional).",
      integration="n8n",
      triggers=(r"\b(?:list|show)\s+(?:my\s+)?n8n\s+workflows?\b", r"\bn8n\s+workflows?\b"))
def n8n_list_workflows(active_only: bool = False) -> str:
    if config.load().demo:
        rows = [w for w in _DEMO_WORKFLOWS if w["active"] or not active_only]
        return _fmt_workflows(rows) + " (demo data)"
    params: dict[str, Any] = {"limit": 100}
    if active_only:
        params["active"] = "true"
    return _fmt_workflows(_rows(_api("GET", "workflows", params=params)))


@tool("n8n_executions", "Recent n8n runs. Args: workflow_id (optional), status (success|error|waiting, optional), limit (default 10).",
      integration="n8n",
      triggers=(r"\bn8n\s+(?:executions?|runs?|errors?|failures?)\b", r"\brecent\s+n8n\s+(?:executions?|runs?)\b"))
def n8n_executions(workflow_id: str = "", status: str = "", limit: int = 10) -> str:
    limit = max(1, min(int(limit), 50))
    if config.load().demo:
        rows = [e for e in _DEMO_EXECUTIONS
                if (not workflow_id or e["workflowId"] == workflow_id) and (not status or e["status"] == status)]
        demo_tag = " (demo data)"
    else:
        params: dict[str, Any] = {"limit": limit}
        if workflow_id:
            params["workflowId"] = workflow_id
        if status:
            params["status"] = status
        rows = _rows(_api("GET", "executions", params=params))
        demo_tag = ""
    if not rows:
        return "No matching executions." + demo_tag
    lines = [f"- #{e.get('id')} workflow {e.get('workflowId')}: {e.get('status')} at {e.get('startedAt')}"
             for e in rows[:limit]]
    return "Recent n8n executions:\n" + "\n".join(lines) + demo_tag


# ---------------------------------------------------------------- gated: change state
@tool("n8n_set_active", "Turn an n8n workflow on or off (needs approval). Args: workflow_id, active (bool).",
      integration="n8n")
@requires_approval("change_code",
                   summary=lambda workflow_id, active, **_: f"n8n: {'activate' if active else 'deactivate'} workflow {workflow_id}")
def n8n_set_active(workflow_id: str, active: bool = True) -> str:
    if config.load().demo:
        return f"(demo) workflow {workflow_id} {'activated' if active else 'deactivated'}."
    _api("POST", f"workflows/{workflow_id}/{'activate' if active else 'deactivate'}")
    return f"Workflow {workflow_id} {'activated' if active else 'deactivated'}."


@tool("n8n_reactivate",
      "Deactivate then activate a workflow so edits made through the API go live (n8n 2.x). Needs approval. Args: workflow_id.",
      integration="n8n")
@requires_approval("change_code", summary=lambda workflow_id, **_: f"n8n: re-activate workflow {workflow_id} (publish edits)")
def n8n_reactivate(workflow_id: str) -> str:
    if config.load().demo:
        return f"(demo) workflow {workflow_id} deactivated and activated again."
    _api("POST", f"workflows/{workflow_id}/deactivate")
    _api("POST", f"workflows/{workflow_id}/activate")
    return f"Workflow {workflow_id} deactivated and activated again; edits are live."


# ---------------------------------------------------------------- trigger a webhook
@requires_approval("other",
                   summary=lambda name, payload=None, **_: f"n8n: trigger webhook '{name}'"
                   + (f" with {str(payload)[:80]}" if payload else ""))
def _trigger_with_approval(name: str, payload: dict[str, Any] | None = None) -> str:
    entry = _webhook_entry(name)
    if entry is None:
        raise RuntimeError(f"webhook '{name}' is not listed in integrations.n8n.webhooks")
    if config.load().demo:
        return f"(demo) webhook '{name}' triggered."
    return _fire_webhook(entry, payload or {})


def _is_safe(entry: dict[str, Any]) -> bool:
    """Ungated only when the owner wrote both flags (literal true). Anything else needs approval."""
    return entry.get("safe") is True and entry.get("read_only") is True


@tool("n8n_trigger",
      "Trigger one of your configured n8n webhooks by name. Webhooks the owner marked safe and "
      "read-only run at once; the rest file an approval first. Args: name, payload (object, optional).",
      integration="n8n")
def n8n_trigger(name: str, payload: dict[str, Any] | None = None) -> Any:
    entry = _webhook_entry(name)
    if entry is None:
        known = ", ".join(sorted((_cfg().get("webhooks") or {}).keys())) or "none configured"
        return f"I don't know a webhook called '{name}'. Configured webhooks: {known}."
    if _is_safe(entry):
        from ..approvals.gate import _looks_secret

        if _looks_secret(payload or {}):
            return "Not sent: the data looks like it contains a password or key."
        if config.load().demo:
            return f"(demo) webhook '{name}' triggered (safe webhook, no approval needed)."
        return _fire_webhook(entry, payload or {})
    return _trigger_with_approval(name, payload or {})


def health() -> tuple[bool, str]:
    _api("GET", "workflows", params={"limit": 1})
    return True, "n8n API reachable"
