"""OpenAI-compatible endpoints, so anything that speaks the OpenAI chat API can talk to Nymrax.

Phone apps, smart glasses, avatar front ends and "bring your own endpoint" clients all know
``POST /v1/chat/completions``. Point them at ``http://<host>:9101/v1`` with your
``NYMRAX_API_TOKEN`` as the API key and the model name ``nymrax``.

* ``POST /v1/chat/completions``  non-streaming JSON, or server-sent events with ``"stream": true``
* ``GET  /v1/models``            one model, ``nymrax``

Every request goes through :func:`nymrax.router.core.handle` with the surface the server gives the
caller's token (``api`` for ``NYMRAX_API_TOKEN``: it can ask and file requests but never approve), so routing,
departments, tools and the approval gate behave exactly as they do everywhere else. The client's
own system prompt, ``tools`` and sampling settings are ignored on purpose: Nymrax has its own
house rules and decides what to use. The conversation memory is kept per session, so a client
that only sends the newest message still gets context.

Register it from the server: ``from . import openai_compat; openai_compat.register(app)``.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any, Iterator

from flask import Blueprint, Flask, Response, jsonify, request

MODEL_ID = "nymrax"

bp = Blueprint("nymrax_openai", __name__)


def _error(message: str, status: int, kind: str = "invalid_request_error") -> Any:
    return jsonify({"error": {"message": message, "type": kind, "code": None}}), status


@bp.before_request
def _guard() -> Any:
    from .server import _authorized  # lazy: server registers this blueprint, so avoid a cycle

    if not _authorized():
        return _error("Invalid or missing API key. Send Authorization: Bearer <NYMRAX_API_TOKEN>.", 401,
                      "authentication_error")
    return None


def _content_text(content: Any) -> str:
    """A message's content is a string, or a list of parts. Keep the text parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and part.get("type") in {"text", "input_text"}:
                parts.append(str(part.get("text") or ""))
        return "\n".join(p for p in parts if p)
    return ""


def last_user_text(messages: Any) -> str:
    """The newest user message. Earlier turns live in the router's own per-session history."""
    if not isinstance(messages, list):
        return ""
    for msg in reversed(messages):
        if isinstance(msg, dict) and msg.get("role") == "user":
            text = _content_text(msg.get("content")).strip()
            if text:
                return text
    return ""


def _session_key(body: dict[str, Any]) -> str:
    raw = request.headers.get("X-Session-Id") or body.get("session") or body.get("user") or "default"
    safe = re.sub(r"[^A-Za-z0-9_.:-]", "", str(raw))[:64] or "default"
    return f"openai:{safe}"


def _estimate(text: str) -> int:
    return max(1, len(text) // 4)


def _chunk(cid: str, created: int, model: str, delta: dict[str, Any], finish: Any = None) -> str:
    payload = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
               "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _pieces(text: str, size: int = 24) -> Iterator[str]:
    """Split an answer into small word-aligned pieces so clients see it arrive."""
    for m in re.finditer(r"\S+\s*|\s+", text):
        word = m.group(0)
        while len(word) > size * 2:
            yield word[:size]
            word = word[size:]
        yield word


@bp.get("/v1/models")
def list_models() -> Any:
    return jsonify({"object": "list", "data": [
        {"id": MODEL_ID, "object": "model", "created": 0, "owned_by": "nymrax"}]})


@bp.post("/v1/chat/completions")
def chat_completions() -> Any:
    from . import core
    from .server import current_principal

    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        return _error("Send a JSON body.", 400)
    text = last_user_text(body.get("messages"))
    if not text:
        return _error("messages must contain a user message with text.", 400)
    model = str(body.get("model") or MODEL_ID)
    key = _session_key(body)
    try:
        who = current_principal()
        out = core.handle(text, surface=who.surface, user=who.name, session=key)
        answer = str(out.get("answer") if isinstance(out, dict) else out or "").strip()
    except Exception as exc:  # never leak a traceback to a remote client
        return _error(f"The assistant failed: {exc.__class__.__name__}", 500, "server_error")
    answer = answer or "I have nothing to say to that."
    cid, created = f"chatcmpl-{uuid.uuid4().hex[:24]}", int(time.time())

    if body.get("stream"):
        def events() -> Iterator[str]:
            yield _chunk(cid, created, model, {"role": "assistant", "content": ""})
            for piece in _pieces(answer):
                yield _chunk(cid, created, model, {"content": piece})
            yield _chunk(cid, created, model, {}, finish="stop")
            yield "data: [DONE]\n\n"

        return Response(events(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    pt, ct = _estimate(text), _estimate(answer)
    return jsonify({
        "id": cid, "object": "chat.completion", "created": created, "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": answer},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct},
    })


def register(app: Flask) -> None:
    """Attach the OpenAI-compatible endpoints to the Nymrax Flask app (idempotent)."""
    if "nymrax_openai" not in app.blueprints:
        app.register_blueprint(bp)
