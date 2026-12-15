"""Approval queue: the approve-first guarantee.

Anything an agent does that leaves the machine or cannot be undone
(posting, sending a message, spending money, changing code, deleting)
is enqueued here and waits for the owner. Rules baked in:

* **No timeout auto-execute.** Nothing in this module turns ``pending`` into
  ``approved`` except an explicit :func:`approve` call. Expiry *cancels*.
* **Files are the audit trail.** Each request is one markdown file with YAML
  frontmatter in ``<vault>/Approvals/queue/`` so you can browse it in
  Obsidian. Editing the file does NOT approve anything; decisions go through
  the CLI, the dashboard, Slack reactions or the HTTP API.
* **Cross-process safe.** A file lock guards writes; writes are atomic.
* **No duplicates.** The same agent asking for the same thing again gets the
  existing pending request back.
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import yaml
from filelock import FileLock

from .. import config

ACTION_KINDS = (
    "post_content",     # social posts, blog, newsletter
    "send_message",     # email, DM, chat message to a real person
    "spend_money",      # paid API, ads, purchases
    "change_code",      # git push, deploy
    "delete_data",      # anything destructive
    "security_response",
    "autonomous_proposal",
    "other",
)
DRAFT_KINDS = {"post_content", "social_post", "video_draft", "script_draft", "reply_draft"}

PENDING, APPROVED, REJECTED, CANCELLED = "pending", "approved", "rejected", "cancelled"
TERMINAL = {APPROVED, REJECTED, CANCELLED}


@dataclass
class ApprovalRecord:
    queue_id: str
    action_kind: str
    summary: str
    requested_by: str
    status: str = PENDING
    payload: dict[str, Any] = field(default_factory=dict)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    decided_at: Optional[float] = None
    decided_by: Optional[str] = None
    decided_via: Optional[str] = None
    reason: Optional[str] = None
    attempts: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL


# ---------------------------------------------------------------- listeners
_listeners: list[Callable[[ApprovalRecord], None]] = []
_lock = threading.Lock()


def on_enqueue(cb: Callable[[ApprovalRecord], None]) -> None:
    """Register a callback fired for every new request (Slack, webhooks ...)."""
    with _lock:
        _listeners.append(cb)


# ---------------------------------------------------------------- storage
def _root() -> Path:
    p = config.load().approvals_dir / "queue"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _decided_root() -> Path:
    return _root().parent / "decided"


def _flock() -> FileLock:
    return FileLock(str(_root().parent / ".queue.lock"), timeout=15)


def _iso(ts: Optional[float]) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts else ""


def _serialize(rec: ApprovalRecord) -> str:
    front = {k: v for k, v in rec.to_dict().items() if k not in {"payload", "evidence"}}
    body = [
        "---", yaml.safe_dump(front, sort_keys=False).strip(), "---", "",
        f"# {rec.action_kind}: {rec.summary}", "",
        f"Requested by **{rec.requested_by}** at {_iso(rec.created_at)}. Status: **{rec.status}**.", "",
        "> Editing this file does not approve or reject anything. Decide with",
        "> `nymrax approvals approve <id>`, the dashboard, or a Slack reaction.", "",
        "## Payload", "", "```json", json.dumps(rec.payload, indent=2, default=str), "```", "",
    ]
    if rec.evidence:
        body += ["## Evidence", "", "```json", json.dumps(rec.evidence, indent=2, default=str), "```", ""]
    return "\n".join(body)


_BLOCK = re.compile(r"## (Payload|Evidence)\s+```json\n(.*?)\n```", re.S)


def _parse(text: str) -> ApprovalRecord:
    _, front, rest = text.split("---", 2)
    data = yaml.safe_load(front) or {}
    blocks = {name: json.loads(raw) for name, raw in _BLOCK.findall(rest)}
    data["payload"] = blocks.get("Payload", {})
    data["evidence"] = blocks.get("Evidence", [])
    known = set(ApprovalRecord.__dataclass_fields__)
    return ApprovalRecord(**{k: v for k, v in data.items() if k in known})


def _write(rec: ApprovalRecord, path: Optional[Path] = None) -> None:
    path = path or _root() / f"{rec.queue_id}.md"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(_serialize(rec), encoding="utf-8", newline="\n")
    tmp.replace(path)


def _find(queue_id: str) -> Optional[Path]:
    p = _root() / f"{queue_id}.md"
    if p.exists():
        return p
    root = _decided_root()
    return next(iter(root.glob(f"*/{queue_id}.md")), None) if root.exists() else None


# ---------------------------------------------------------------- API
def get(queue_id: str) -> Optional[ApprovalRecord]:
    p = _find(queue_id)
    return _parse(p.read_text(encoding="utf-8")) if p else None


def _all_in_queue() -> list[ApprovalRecord]:
    out = []
    for p in sorted(_root().glob("*.md")):
        try:
            out.append(_parse(p.read_text(encoding="utf-8")))
        except Exception:
            continue
    return out


def list_pending() -> list[ApprovalRecord]:
    return [r for r in _all_in_queue() if r.status == PENDING]


def list_recent(n: int = 20) -> list[ApprovalRecord]:
    return sorted(_all_in_queue(), key=lambda r: r.updated_at, reverse=True)[:n]


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def enqueue(*, action_kind: str, summary: str, requested_by: str,
            payload: Optional[dict[str, Any]] = None,
            evidence: Optional[list[dict[str, Any]]] = None) -> ApprovalRecord:
    """Create a pending request (or return the identical one already pending)."""
    with _flock():
        for rec in list_pending():
            same = rec.requested_by == requested_by and rec.action_kind == action_kind
            if same and (_norm(rec.summary) == _norm(summary) or action_kind == "autonomous_proposal"):
                return rec
        rec = ApprovalRecord(
            queue_id=f"apv-{int(time.time())}-{uuid.uuid4().hex[:8]}",
            action_kind=action_kind, summary=summary.strip(), requested_by=requested_by,
            payload=payload or {}, evidence=evidence or [],
        )
        _write(rec)
    for cb in list(_listeners):
        try:
            cb(rec)
        except Exception:
            pass
    return rec


def _transition(queue_id: str, status: str, *, by: str, via: str, reason: str = "") -> ApprovalRecord:
    with _flock():
        p = _find(queue_id)
        if not p:
            raise KeyError(f"no approval request {queue_id}")
        rec = _parse(p.read_text(encoding="utf-8"))
        if rec.is_terminal:
            raise ValueError(f"{queue_id} is already {rec.status}")
        rec.status, rec.decided_by, rec.decided_via = status, by, via
        rec.reason = reason or None
        rec.decided_at = rec.updated_at = time.time()
        _write(rec, p)
        return rec


def approve(queue_id: str, *, by: str = "owner", via: str = "cli", reason: str = "") -> ApprovalRecord:
    return _transition(queue_id, APPROVED, by=by, via=via, reason=reason)


def reject(queue_id: str, *, by: str = "owner", via: str = "cli", reason: str = "") -> ApprovalRecord:
    return _transition(queue_id, REJECTED, by=by, via=via, reason=reason)


def cancel(queue_id: str, *, by: str = "nymrax", via: str = "system", reason: str = "") -> ApprovalRecord:
    return _transition(queue_id, CANCELLED, by=by, via=via, reason=reason)


def await_decision(queue_id: str, timeout: float = 0, poll: float = 2.0) -> ApprovalRecord:
    """Block until decided or timeout. A still-pending result means: do NOT act."""
    deadline = time.time() + timeout
    while True:
        rec = get(queue_id)
        if rec is None:
            raise KeyError(queue_id)
        if rec.is_terminal or time.time() >= deadline:
            return rec
        time.sleep(poll)


def ttl_days(action_kind: str) -> int:
    ttl = config.load().get("approvals.ttl_days") or {}
    if action_kind in DRAFT_KINDS:
        return int(ttl.get("draft", 14))
    if action_kind == "autonomous_proposal":
        return int(ttl.get("autonomous_proposal", 3))
    if action_kind == "security_response":
        return 1
    return int(ttl.get("default", 30))


def housekeep(now: Optional[float] = None) -> dict[str, int]:
    """Cancel expired pending requests and archive old decided ones."""
    now = now or time.time()
    expired = archived = 0
    keep = float(config.load().get("approvals.archive_after_days") or 7)
    for rec in _all_in_queue():
        if rec.status == PENDING and now - rec.created_at > ttl_days(rec.action_kind) * 86400:
            cancel(rec.queue_id, by="nymrax.ttl", reason="expired")
            expired += 1
    with _flock():
        for rec in _all_in_queue():
            unfinished = rec.status == APPROVED and rec.payload.get("gate") and not rec.payload.get("executed")
            if unfinished:
                continue  # approved but not done (failed or interrupted): keep it in sight for a retry
            if rec.is_terminal and rec.decided_at and now - rec.decided_at > keep * 86400:
                month = datetime.fromtimestamp(rec.decided_at, timezone.utc).strftime("%Y-%m")
                dest = _decided_root() / month
                dest.mkdir(parents=True, exist_ok=True)
                (_root() / f"{rec.queue_id}.md").replace(dest / f"{rec.queue_id}.md")
                archived += 1
    return {"expired": expired, "archived": archived}
