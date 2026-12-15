"""The trust gate: wrap any outward action so it waits for the owner.

    from nymrax.approvals.gate import requires_approval

    @requires_approval("post_content", summary=lambda text, **_: f"Post: {text[:80]}")
    def post_to_threads(text: str) -> dict: ...

Calling ``post_to_threads("hi")`` does NOT post. It files an approval request
and returns ``{"status": "pending_approval", "queue_id": ...}``. When the owner
approves, :func:`execute_approved` runs the real function with the saved
arguments. Rejected, cancelled or expired requests never run.

The gate also removes the temptation for a model to "just do it": gated
functions are registered by name, and the only path to the real body is an
approved queue record.
"""
from __future__ import annotations

import functools
import time
import hashlib
import inspect
import json
import re
from pathlib import Path
from typing import Any, Callable, Optional

from . import queue

_REGISTRY: dict[str, Callable[..., Any]] = {}

# Requests are stored as plain files in the vault, so never queue anything that carries a key.
_SECRET_SHAPES = re.compile(
    r"(api[_-]?key|secret|token|password)\s*[:=]\s*\S{8,}"
    r"|sk-[A-Za-z0-9_-]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|ghp_[A-Za-z0-9]{30,}|AKIA[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z_-]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY-----", re.I)


def requires_approval(action_kind: str, *, summary: Optional[Callable[..., str]] = None,
                      name: Optional[str] = None) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    if summary is not None and not callable(summary):
        raise TypeError("requires_approval(summary=...) takes a function, e.g. "
                        "summary=lambda order_id, **_: f'Refund order {order_id}', not a string")

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        key = name or f"{func.__module__}.{func.__qualname__}"
        _REGISTRY[key] = func
        _META[key] = {"action_kind": action_kind, "summary": summary}
        sig = inspect.signature(func)

        @functools.wraps(func)
        def wrapper(*args: Any, requested_by: str = "nymrax", not_before: float | None = None,
                    **kwargs: Any) -> dict[str, Any]:
            bound = sig.bind(*args, **kwargs)
            bound.apply_defaults()
            return _file(key, dict(bound.arguments), requested_by=requested_by, not_before=not_before)

        wrapper.__nymrax_gate__ = {"key": key, "action_kind": action_kind}  # type: ignore[attr-defined]
        wrapper.run_unguarded_for_tests = func  # type: ignore[attr-defined]
        return wrapper

    return decorator


_META: dict[str, dict[str, Any]] = {}
_REVIEW_KINDS = {"post_content": "post", "send_message": "email"}


def _review_kinds() -> dict[str, str]:
    """Action kinds whose text is reviewed before filing, and the rubric each uses (``review.gate_kinds``)."""
    from .. import config

    chosen = config.load().get("review.gate_kinds")
    wanted = ["post_content"] if chosen is None else [str(k) for k in chosen]
    return {k: _REVIEW_KINDS.get(k, "post") for k in wanted}


def _file(key: str, arguments: dict[str, Any], *, requested_by: str = "nymrax", not_before: float | None = None,
          extra_payload: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Everything the gate does between a call and a filed request: secret scan, review (words, then
    pictures), media binding, enqueue. Used by the decorator and by :func:`refile`."""
    meta = _META[key]
    action_kind: str = meta["action_kind"]
    summary = meta["summary"]
    evidence: list[dict[str, Any]] = []
    if _looks_secret(arguments):
        return _held_secret()
    try:
        media = _bind_media(arguments)  # hashed first: the pictures reviewed are the files that will be sent
    except ValueError as exc:
        return {"status": "held", "review": {"verdict": "HOLD", "notes": str(exc)},
                "summary": f"Not queued: {exc}"}
    rubric_kind = _review_kinds().get(action_kind)
    if rubric_kind is not None:
        verdict = _review(arguments, rubric_kind)
        if verdict is not None:
            if verdict["verdict"] not in ("PASS", "FIXED"):  # HOLD, an unreviewed HOLD, or anything unknown
                return {"status": "held", "review": verdict,
                        "summary": "The reviewer held this; it was not queued."}
            evidence.append({"kind": "review", **verdict})
            # The reviewer may have rewritten the text (FIXED): scan what will really be filed.
            if _looks_secret(arguments) or _looks_secret(evidence):
                return _held_secret()
        pics = _review_pictures(arguments, media)
        if pics:
            held = [e for e in pics if e.get("verdict") not in ("PASS", "SKIPPED")]
            if held:
                return {"status": "held", "review": held[0],
                        "summary": "The picture reviewer held this; it was not queued."}
            evidence += pics
        problem = media_problem({"media": media})
        if problem:
            return {"status": "held", "review": {"verdict": "HOLD", "notes": problem},
                    "summary": f"Not queued: {problem}"}
    text = summary(**arguments) if summary else f"{key}({', '.join(map(str, arguments.values()))[:120]})"
    payload: dict[str, Any] = {"gate": key, "args": arguments}
    if extra_payload:
        payload.update(extra_payload)
    if not_before:
        # Signed with the payload: approving early never makes it run before this time.
        payload["not_before"] = float(not_before)
        text += time.strftime(" (runs no earlier than %Y-%m-%d %H:%M)", time.localtime(float(not_before)))
    if media:
        payload["media"] = media
    rec = queue.enqueue(action_kind=action_kind, summary=text, requested_by=requested_by,
                        payload=payload, evidence=evidence)
    return {"status": "pending_approval", "queue_id": rec.queue_id, "summary": rec.summary}


def refile(key: str, arguments: dict[str, Any], *, requested_by: str = "nymrax",
           extra_payload: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """File a NEW request for a gated action with new arguments (a redraft). It goes through the same
    checks as a first call: secret scan, review, media binding. Unknown actions are refused."""
    if key not in _META:
        try:
            __import__(key.rsplit(".", 1)[0])
        except Exception:  # noqa: BLE001
            pass
    if key not in _META:
        return {"status": "held", "review": {"verdict": "HOLD", "notes": f"no gated action {key}"},
                "summary": f"Not queued: no gated action {key}"}
    return _file(key, dict(arguments), requested_by=requested_by, extra_payload=extra_payload)


_TEXT_ARGS = ("text", "caption", "body", "message", "content", "description")
_MEDIA_ARG = re.compile(r"(^|_)(path|paths|file|files|image|images|video|videos|media|attachment|attachments)$", re.I)


def _looks_secret(value: Any) -> bool:
    return any(_SECRET_SHAPES.search(v) for v in _strings(value))


def _held_secret() -> dict[str, Any]:
    return {"status": "held", "review": {"verdict": "HOLD", "notes": "it contains what looks like a "
            "password or key; take it out and try again"},
            "summary": "Not queued: it looks like it contains a secret."}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _media_args(arguments: dict[str, Any]) -> list[tuple[str, str]]:
    """(label, path) for every argument that names a local file to upload (``image_path``, ``path`` ...)."""
    found: list[tuple[str, str]] = []
    for name, value in arguments.items():
        if not _MEDIA_ARG.search(name):
            continue
        items = value if isinstance(value, (list, tuple)) else [value]
        for i, item in enumerate(items):
            if isinstance(item, str) and item.strip() and not re.match(r"^[a-z][a-z0-9+.-]*://", item.strip(), re.I):
                found.append((name if not isinstance(value, (list, tuple)) else f"{name}[{i}]", item.strip()))
    return found


def _bind_media(arguments: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Hash every local media file now, so what the owner approved is what gets uploaded."""
    bound: dict[str, dict[str, Any]] = {}
    for label, raw in _media_args(arguments):
        path = Path(raw).expanduser()
        if not path.is_file():
            continue  # the action itself reports a missing file; nothing exists to bind
        bound[label] = {"path": str(path.resolve()), "sha256": _sha256_file(path), "bytes": path.stat().st_size}
    return bound


def media_problem(payload: dict[str, Any]) -> Optional[str]:
    """Why an approved request's media must not be sent (changed, replaced or removed since approval)."""
    for label, info in (payload.get("media") or {}).items():
        path = Path(str(info.get("path", "")))
        if not path.is_file():
            return f"the file for '{label}' is gone"
        if path.stat().st_size != info.get("bytes") or _sha256_file(path) != info.get("sha256"):
            return f"the file for '{label}' changed after it was filed"
    return None


def _review(arguments: dict[str, Any], kind: str = "post") -> Optional[dict[str, Any]]:
    """Run the independent review on the text. FIXED text replaces the original. A reviewer that cannot
    run gives a HOLD, never a pass."""
    from ..review import tech_review

    if not tech_review.enabled():
        return None
    field_name = next((k for k in _TEXT_ARGS if isinstance(arguments.get(k), str) and arguments[k].strip()), None)
    if field_name is None:
        return None
    try:
        result = tech_review.review(arguments[field_name], kind=kind) if kind != "post" \
            else tech_review.review(arguments[field_name])
    except Exception as exc:  # reviewer down: hold rather than post unchecked
        return {"verdict": "HOLD", "notes": f"reviewer unavailable: {exc.__class__.__name__}", "text": "",
                "unreviewed": True}
    if result.verdict == "FIXED":
        arguments[field_name] = result.text
    return result.to_dict()


_REMOTE_MEDIA_ARG = re.compile(r"(^|_)(image|images|video|videos|media|photo|photos|thumbnail)(_?urls?)?$", re.I)


def _remote_media(arguments: dict[str, Any]) -> list[str]:
    found = []
    for name, value in arguments.items():
        if not _REMOTE_MEDIA_ARG.search(name):
            continue
        for item in value if isinstance(value, (list, tuple)) else [value]:
            if isinstance(item, str) and re.match(r"^https?://", item.strip(), re.I):
                found.append(item.strip())
    return found


def _review_pictures(arguments: dict[str, Any], media: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Picture review of the post's local files. A HOLD (including 'could not be reviewed') blocks the post.
    Remote URLs cannot be opened by the gate; they are noted as SKIPPED (``review.pictures.remote: hold`` holds them)."""
    from .. import config
    from ..review import pictures

    out: list[dict[str, Any]] = []
    if not pictures.enabled():
        return out
    remote = _remote_media(arguments)
    if remote:
        if str(config.load().get("review.pictures.remote") or "allow").lower() == "hold":
            return [{"kind": "picture_review", "verdict": "HOLD", "unreviewed": True,
                     "notes": "remote picture or video links cannot be reviewed; attach the file instead"}]
        out.append({"kind": "picture_review", "verdict": "SKIPPED",
                    "notes": f"{len(remote)} remote media link(s) were not picture-reviewed"})
    if media:
        text = next((arguments[k] for k in _TEXT_ARGS if isinstance(arguments.get(k), str)), "")
        try:
            res = pictures.review_media([m["path"] for m in media.values()], text)
        except Exception as exc:  # noqa: BLE001
            return [{"kind": "picture_review", "verdict": "HOLD", "unreviewed": True,
                     "notes": f"picture review failed: {exc.__class__.__name__}"}]
        if res is not None:
            out.append({"kind": "picture_review", **res.to_dict(), "text": ""})
    return out


def is_gated(func: Callable[..., Any]) -> bool:
    return hasattr(func, "__nymrax_gate__")


def run_deferred(limit: int = 10) -> list[dict[str, Any]]:
    """Run approved requests whose ``not_before`` time has come (the scheduler calls this every tick)."""
    now, out = time.time(), []
    for rec in queue.list_recent(500):
        nb = float((rec.payload or {}).get("not_before") or 0)
        if rec.status == queue.APPROVED and nb and nb <= now and rec.payload.get("gate") \
                and not queue.exec_state(rec.queue_id, rec).get("executed") \
                and not queue.exec_state(rec.queue_id, rec).get("running"):
            out.append({"queue_id": rec.queue_id, **execute_approved(rec.queue_id)})
            if len(out) >= limit:
                break
    return out


def execute_approved(queue_id: str, *, force: bool = False) -> dict[str, Any]:
    """Run the real action behind an APPROVED request, at most once. Anything else is refused.

    The request is marked "running" under the queue lock before the action starts, so two
    callers can't both run it. If the action fails, the mark is cleared and the owner can
    retry (``nymrax approvals retry <id>``). If Nymrax stops in the middle of an action, the
    request stays "running": check whether it happened, then ``retry --force`` if it didn't.
    The running / executed marks are kept outside the request file (see ``queue.exec_state``),
    and the request's signature and any media hashes are checked before anything runs.
    """
    problem = ""
    with queue._flock():
        rec = queue.get(queue_id)
        if rec is None:
            return {"ok": False, "error": f"no request {queue_id}"}
        if rec.status != queue.APPROVED:
            return {"ok": False, "error": f"{queue_id} is {rec.status}, not approved"}
        state = queue.exec_state(queue_id, rec)
        if state.get("executed"):
            return {"ok": True, "result": state.get("result"), "note": "already executed"}
        key = rec.payload.get("gate", "")
        if not key:
            # A department recommendation: approving records the decision; there is nothing to run.
            return {"ok": True, "result": None, "note": "recommendation approved; no automatic action"}
        problem = queue.integrity_problem(rec) or gate_media_problem(rec)
        not_before = float(rec.payload.get("not_before") or 0)
        if not problem and time.time() < not_before:
            return {"ok": True, "deferred": True, "not_before": not_before,
                    "note": time.strftime("approved; runs at %Y-%m-%d %H:%M", time.localtime(not_before))}
        if not problem:
            if state.get("running") and not force:
                return {"ok": False, "error": f"{queue_id} is already running (or Nymrax stopped while it ran). "
                                              "Check whether it happened, then retry with --force."}
            state["running"] = True
            queue.save_exec_state(queue_id, state)
    if problem:
        queue.alert(f"Approved request {queue_id} was NOT run: {problem}. Reject it and ask again.")
        return {"ok": False, "error": f"refused: {problem}"}
    func = _REGISTRY.get(key)
    if func is None:
        # Gated modules register on import; import lazily by module path.
        module = key.rsplit(".", 1)[0]
        try:
            __import__(module)
        except Exception:
            pass
        func = _REGISTRY.get(key)
    if func is None:
        _clear_running(queue_id)
        return {"ok": False, "error": f"no executor registered for {key}"}
    try:
        result = func(**rec.payload.get("args", {}))
    except Exception as exc:  # clear the mark so the owner can retry
        error = _scrub(str(exc))
        with queue._flock():
            rec = queue.get(queue_id)
            if rec is None:
                return {"ok": False, "error": error}
            state = queue.exec_state(queue_id, rec)
            state.pop("running", None)
            queue.save_exec_state(queue_id, state)
            rec.attempts += 1
            if rec.attempts >= int(queue.config.load().get("approvals.max_post_retries") or 3):
                # Give up cleanly; never leave a half-approved action looping.
                rec.status = queue.CANCELLED
                rec.reason = f"failed {rec.attempts} times: {error}"
            queue._write(rec, queue._find(queue_id))
        return {"ok": False, "error": error}
    with queue._flock():
        state = {"executed": True, "result": json.loads(queue.canonical(result))}
        queue.save_exec_state(queue_id, state)
    return {"ok": True, "result": result}


def gate_media_problem(rec: "queue.ApprovalRecord") -> Optional[str]:
    return media_problem(rec.payload)


def _strings(value: Any) -> list[str]:
    """Every string inside the arguments (keys too), so `"token": "..."` pairs are seen as `token: ...`."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        out = [f"{k}: {v}" for k, v in value.items() if isinstance(v, str)]
        for v in value.values():
            out += _strings(v)
        return out
    if isinstance(value, (list, tuple)):
        return [s for v in value for s in _strings(v)]
    return []


def _clear_running(queue_id: str) -> None:
    with queue._flock():
        state = queue.exec_state(queue_id, queue.get(queue_id))
        state.pop("running", None)
        queue.save_exec_state(queue_id, state)


def _scrub(text: str) -> str:
    return _SECRET_SHAPES.sub("[hidden]", text)[:500]
