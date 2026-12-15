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
import inspect
import re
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
    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        key = name or f"{func.__module__}.{func.__qualname__}"
        _REGISTRY[key] = func
        sig = inspect.signature(func)

        @functools.wraps(func)
        def wrapper(*args: Any, requested_by: str = "nymrax", **kwargs: Any) -> dict[str, Any]:
            bound = sig.bind(*args, **kwargs)
            bound.apply_defaults()
            arguments = dict(bound.arguments)
            evidence: list[dict[str, Any]] = []
            if any(_SECRET_SHAPES.search(v) for v in _strings(arguments)):
                return {"status": "held", "review": {"verdict": "HOLD", "notes": "it contains what looks like a "
                        "password or key; take it out and try again"},
                        "summary": "Not queued: it looks like it contains a secret."}
            if action_kind == "post_content":
                verdict = _review(arguments)
                if verdict is not None:
                    if verdict["verdict"] == "HOLD":
                        return {"status": "held", "review": verdict,
                                "summary": "The reviewer held this post; it was not queued."}
                    evidence.append({"kind": "review", **verdict})
            text = summary(**arguments) if summary else f"{key}({', '.join(map(str, arguments.values()))[:120]})"
            rec = queue.enqueue(action_kind=action_kind, summary=text, requested_by=requested_by,
                                payload={"gate": key, "args": arguments}, evidence=evidence)
            return {"status": "pending_approval", "queue_id": rec.queue_id, "summary": rec.summary}

        wrapper.__nymrax_gate__ = {"key": key, "action_kind": action_kind}  # type: ignore[attr-defined]
        wrapper.run_unguarded_for_tests = func  # type: ignore[attr-defined]
        return wrapper

    return decorator


_TEXT_ARGS = ("text", "caption", "body", "message", "content", "description")


def _review(arguments: dict[str, Any]) -> Optional[dict[str, str]]:
    """Run the second-model review on the post text. FIXED text replaces the original."""
    from ..review import tech_review

    if not tech_review.enabled():
        return None
    field_name = next((k for k in _TEXT_ARGS if isinstance(arguments.get(k), str) and arguments[k].strip()), None)
    if field_name is None:
        return None
    try:
        result = tech_review.review(arguments[field_name])
    except Exception as exc:  # reviewer down: hold rather than post unchecked
        return {"verdict": "HOLD", "notes": f"reviewer unavailable: {exc.__class__.__name__}", "text": ""}
    if result.verdict == "FIXED":
        arguments[field_name] = result.text
    return result.to_dict()


def is_gated(func: Callable[..., Any]) -> bool:
    return hasattr(func, "__nymrax_gate__")


def execute_approved(queue_id: str, *, force: bool = False) -> dict[str, Any]:
    """Run the real action behind an APPROVED request, at most once. Anything else is refused.

    The request is marked "running" under the queue lock before the action starts, so two
    callers can't both run it. If the action fails, the mark is cleared and the owner can
    retry (``nymrax approvals retry <id>``). If Nymrax stops in the middle of an action, the
    request stays "running": check whether it happened, then ``retry --force`` if it didn't.
    """
    with queue._flock():
        rec = queue.get(queue_id)
        if rec is None:
            return {"ok": False, "error": f"no request {queue_id}"}
        if rec.status != queue.APPROVED:
            return {"ok": False, "error": f"{queue_id} is {rec.status}, not approved"}
        if rec.payload.get("executed"):
            return {"ok": True, "result": rec.payload.get("result"), "note": "already executed"}
        key = rec.payload.get("gate", "")
        if not key:
            # A department recommendation: approving records the decision; there is nothing to run.
            return {"ok": True, "result": None, "note": "recommendation approved; no automatic action"}
        if rec.payload.get("running") and not force:
            return {"ok": False, "error": f"{queue_id} is already running (or Nymrax stopped while it ran). "
                                          "Check whether it happened, then retry with --force."}
        rec.payload["running"] = True
        queue._write(rec, queue._find(queue_id))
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
            rec.payload.pop("running", None)
            rec.attempts += 1
            if rec.attempts >= int(queue.config.load().get("approvals.max_post_retries") or 3):
                # Give up cleanly; never leave a half-approved action looping.
                rec.status = queue.CANCELLED
                rec.reason = f"failed {rec.attempts} times: {error}"
            queue._write(rec, queue._find(queue_id))
        return {"ok": False, "error": error}
    with queue._flock():
        rec = queue.get(queue_id)
        if rec is None:
            return {"ok": True, "result": result, "note": "done, but the request file was moved or deleted"}
        rec.payload.pop("running", None)
        rec.payload["executed"] = True
        rec.payload["result"] = result
        queue._write(rec, queue._find(queue_id))
    return {"ok": True, "result": result}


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
        rec = queue.get(queue_id)
        if rec is not None:
            rec.payload.pop("running", None)
            queue._write(rec, queue._find(queue_id))


def _scrub(text: str) -> str:
    return _SECRET_SHAPES.sub("[hidden]", text)[:500]
