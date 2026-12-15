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
* **Signed.** Every request carries an HMAC-SHA256 over its id, kind, summary, creation
  time and payload, made with a per-install key kept OUTSIDE the queue folder
  (``<data_dir>/keys/approval.key``). A request whose file was edited after it was
  filed cannot be approved or run: it is refused and the owner is alerted.
* **No duplicates.** The same kind of request with the same payload gets the existing
  pending request back (the match is on the payload hash, never on the summary text).
* **Execution state lives outside the file.** "running" / "executed" / "result" are kept
  in ``<data_dir>/approval_state/``, so editing a request file cannot make an action run twice.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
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
    signature: str = ""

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


# ---------------------------------------------------------------- signing
_EXEC_KEYS = ("running", "executed", "result")  # legacy: execution state used to live in the payload
_KEY_LOCK = threading.Lock()


def _key_path() -> Path:
    return config.load().data_dir / "keys" / "approval.key"


def _signing_key() -> bytes:
    """The per-install HMAC key. Created (mode 0600 where the OS honours it) on first use."""
    path = _key_path()
    if _root().resolve() in path.resolve().parents:
        raise RuntimeError("the approval signing key must live outside the approvals folder "
                           "(check paths.data)")
    with _KEY_LOCK:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass  # another process won the race; read its key below
            else:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(secrets.token_hex(32) + "\n")
        raw = path.read_text(encoding="utf-8").strip()
    if len(raw) < 32:
        raise RuntimeError(f"{path} is empty or damaged; restore it from a backup (do not delete it "
                           "while requests are pending)")
    return raw.encode("utf-8")


def canonical(obj: Any) -> str:
    """Stable JSON: what is signed and hashed. Round-trips through the request file unchanged."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=True)


def _signed_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in (payload or {}).items() if k not in _EXEC_KEYS}


def payload_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(canonical(_signed_payload(payload)).encode("utf-8")).hexdigest()


def _mac(rec: ApprovalRecord) -> str:
    body = canonical({"queue_id": rec.queue_id, "action_kind": rec.action_kind, "summary": rec.summary,
                      "requested_by": rec.requested_by, "created_at": int(rec.created_at),
                      "payload": _signed_payload(rec.payload)})
    return hmac.new(_signing_key(), body.encode("utf-8"), hashlib.sha256).hexdigest()


def integrity_problem(rec: ApprovalRecord) -> Optional[str]:
    """Why this request must not be approved or run, or None when it is as it was filed."""
    if not rec.signature:
        # A request that can run something must be signed. (Recommendations, which run nothing,
        # may be unsigned records from an older version.)
        return "it has no signature (filed before signing existed, or the signature was removed); ask again" \
            if rec.payload.get("gate") else None
    if not hmac.compare_digest(rec.signature, _mac(rec)):
        return "its file was changed after it was filed"
    return None


def alert(text: str) -> None:
    try:
        from .. import notify

        notify.notify(text, level="error")
    except Exception:  # noqa: BLE001 - an alert must never break the gate
        pass


def _state_dir() -> Path:
    p = config.load().data_dir / "approval_state"
    p.mkdir(parents=True, exist_ok=True)
    return p


def exec_state(queue_id: str, rec: Optional[ApprovalRecord] = None) -> dict[str, Any]:
    """running / executed / result for a request. Read it and change it only under :func:`_flock`."""
    p = _state_dir() / f"{queue_id}.json"
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {"running": True}  # unreadable: treat as unknown, so it is not run blindly
    if rec is not None:  # records written before state moved out of the file
        return {k: rec.payload[k] for k in _EXEC_KEYS if k in rec.payload}
    return {}


def save_exec_state(queue_id: str, state: dict[str, Any]) -> None:
    p = _state_dir() / f"{queue_id}.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, default=str), encoding="utf-8", newline="\n")
    tmp.replace(p)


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


def _dedup_key(action_kind: str, summary: str, payload: dict[str, Any]) -> str:
    body = _signed_payload(payload)
    # An empty payload says nothing about what is being asked, so only then does the summary count.
    return f"{action_kind}:{payload_hash(payload)}" + ("" if body else f":{_norm(summary)}")


def enqueue(*, action_kind: str, summary: str, requested_by: str,
            payload: Optional[dict[str, Any]] = None,
            evidence: Optional[list[dict[str, Any]]] = None) -> ApprovalRecord:
    """Create a signed pending request (or return the identical one already pending)."""
    payload = json.loads(canonical(payload or {}))  # exactly what the file will hold, so the MAC survives it
    key = _dedup_key(action_kind, summary, payload)
    with _flock():
        for rec in list_pending():
            if _dedup_key(rec.action_kind, rec.summary, rec.payload) == key:
                return rec
        rec = ApprovalRecord(
            queue_id=f"apv-{int(time.time())}-{uuid.uuid4().hex[:8]}",
            action_kind=action_kind, summary=summary.strip(), requested_by=requested_by,
            payload=payload, evidence=evidence or [],
        )
        rec.signature = _mac(rec)
        _write(rec)
    for cb in list(_listeners):
        try:
            cb(rec)
        except Exception:
            pass
    return rec


def _transition(queue_id: str, status: str, *, by: str, via: str, reason: str = "") -> ApprovalRecord:
    problem: Optional[str] = None
    expired = False
    with _flock():
        p = _find(queue_id)
        if not p:
            raise KeyError(f"no approval request {queue_id}")
        rec = _parse(p.read_text(encoding="utf-8"))
        if rec.is_terminal:
            raise ValueError(f"{queue_id} is already {rec.status}")
        if status == APPROVED:
            # Rejecting and cancelling are always allowed; only approving has to be safe.
            if time.time() - rec.created_at > ttl_days(rec.action_kind) * 86400:
                rec.status, rec.decided_by, rec.decided_via = CANCELLED, "nymrax.ttl", "system"
                rec.reason = "expired"
                rec.decided_at = rec.updated_at = time.time()
                _write(rec, p)
                expired = True
            else:
                problem = integrity_problem(rec)
        if not expired and problem is None:
            rec.status, rec.decided_by, rec.decided_via = status, by, via
            rec.reason = reason or None
            rec.decided_at = rec.updated_at = time.time()
            _write(rec, p)
            return rec
    if expired:
        raise ValueError(f"{queue_id} has expired and was cancelled; ask again")
    alert(f"Approval {queue_id} was NOT approved: {problem}. Nothing ran. Reject it and ask again.")
    raise ValueError(f"{queue_id} was not approved: {problem}")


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
            unfinished = (rec.status == APPROVED and rec.payload.get("gate")
                          and not exec_state(rec.queue_id, rec).get("executed"))
            if unfinished:
                continue  # approved but not done (failed or interrupted): keep it in sight for a retry
            if rec.is_terminal and rec.decided_at and now - rec.decided_at > keep * 86400:
                month = datetime.fromtimestamp(rec.decided_at, timezone.utc).strftime("%Y-%m")
                dest = _decided_root() / month
                dest.mkdir(parents=True, exist_ok=True)
                (_root() / f"{rec.queue_id}.md").replace(dest / f"{rec.queue_id}.md")
                archived += 1
    return {"expired": expired, "archived": archived}
