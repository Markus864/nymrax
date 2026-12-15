"""Telegram: chat with your assistant from the Telegram app, and get alerts there.

* ``run_listener()`` long-polls the official Bot API (``getUpdates``). No webhook, no public
  URL, no extra package: it uses plain ``requests`` like the other service modules.
* Only **your** chat may talk to it. Set ``integrations.telegram.owner_chat_id``; a message from
  any other chat gets no answer at all (not even "go away"), so strangers who find the bot learn
  nothing. With no owner chat id set, the bot answers nobody.
* Approvals are off by default (``allow_approvals: false``). Telegram is not a trusted approval
  surface: "approve ap-123" typed there is answered with a note, never run. Turn the setting on
  only if you accept that anyone who gets into your Telegram account can approve actions, and
  add ``"telegram"`` to ``TRUSTED_SURFACES`` in ``router/core.py`` (the router refuses
  approvals from surfaces it does not trust, whatever this setting says).
* ``send(text)`` and ``notify_sink(text, level)`` let the assistant talk to you. Not gated,
  because they can only ever reach your own chat.

Get a bot token from @BotFather, then message your bot once and read your chat id as
described in docs/integrations/telegram.md. Only private chats count: a group that happens to
have the owner's id is ignored, so other group members can never talk to the assistant.
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Optional

from .. import config
from ..tools import tool
from . import _social_common as sc
from .base import Integration, Secret

log = logging.getLogger(__name__)

INTEGRATION = Integration(
    name="telegram",
    label="Telegram",
    category="chat",
    description=("Talk to your assistant from Telegram (your own chat only) and receive its alerts "
                 "there. Official Bot API, long polling, no webhook needed."),
    secrets=(
        Secret("TELEGRAM_BOT_TOKEN", "Bot token from @BotFather (looks like 123456:ABC...)",
               "Telegram app > @BotFather > /newbot"),
    ),
    pip_extra="",
    settings={
        "enabled": False,
        # The one chat allowed to talk to the bot. Empty means: answer nobody.
        "owner_chat_id": "",
        # Never approve or reject requests from Telegram unless you turn this on.
        "allow_approvals": False,
        # Send alerts from notify.notify() to the owner chat too (needs notify_sink hooked up).
        "notify": True,
        # Seconds the poll waits for news (Telegram holds the call open up to this long).
        "poll_timeout": 30,
    },
    docs="integrations/telegram.md",
    paid=False,
)

API = "https://api.telegram.org"
MAX_LEN = 4000  # Telegram's hard limit is 4096 characters per message

_APPROVAL_WORDS = re.compile(r"^\s*/?(approve|reject)\b", re.I)


# ------------------------------------------------------------------ helpers
def _cfg() -> dict[str, Any]:
    return config.load().integration("telegram")


def _token() -> str:
    tok = config.secret("TELEGRAM_BOT_TOKEN")
    if not tok:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")
    return tok


def _owner() -> str:
    return str(_cfg().get("owner_chat_id") or "").strip()


def _api(method: str, **params: Any) -> Any:
    """Call one Bot API method and return its ``result``. The token never appears in errors."""
    token = _token()
    timeout = float(params.pop("_timeout", 30))
    data = sc.request_json("POST", f"{API}/bot{token}/{method}", json=params, hide=[token],
                           retries=2, timeout=timeout)
    if not data.get("ok", False):
        raise sc.SocialError(sc.scrub(f"telegram {method} failed: {data.get('description', 'unknown error')}",
                                      token))
    return data.get("result")


def _state_path() -> Path:
    p = config.load().data_dir / "telegram_state.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _load_state() -> dict[str, Any]:
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(state: dict[str, Any]) -> None:
    p = _state_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8", newline="\n")
    tmp.replace(p)


def split_text(text: str, limit: int = MAX_LEN) -> list[str]:
    """Cut a long reply into Telegram-sized parts, preferring paragraph then line breaks."""
    text = (text or "").strip()
    parts: list[str] = []
    while len(text) > limit:
        cut = max(text.rfind("\n\n", 0, limit), text.rfind("\n", 0, limit), text.rfind(" ", 0, limit))
        if cut < limit // 2:
            cut = limit
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        parts.append(text)
    return parts


# ------------------------------------------------------------------ sending
def _send_one(chat_id: str, text: str, reply_to: Optional[int] = None) -> dict[str, Any]:
    params: dict[str, Any] = {"chat_id": chat_id, "text": text, "parse_mode": "Markdown",
                              "disable_web_page_preview": True}
    if reply_to:
        params["reply_to_message_id"] = reply_to
        params["allow_sending_without_reply"] = True
    try:
        return _api("sendMessage", **params) or {}
    except sc.SocialError as exc:
        if exc.status != 400 and "parse" not in str(exc).lower():
            raise
        params.pop("parse_mode")  # the text had Markdown Telegram could not parse: send it as plain text
        return _api("sendMessage", **params) or {}


def send(text: str, chat_id: str = "", reply_to: Optional[int] = None) -> dict[str, Any]:
    """Message the owner (or ``chat_id``, only when it is the owner chat). Markdown formatted."""
    owner = _owner()
    target = str(chat_id or owner).strip()
    if not owner or target != owner:
        return {"ok": False, "error": "owner_chat_id is not set, or the target is not the owner chat"}
    parts = split_text(text) or ["(empty)"]
    if config.load().demo:
        return {"ok": True, "demo": True, "chat_id": target, "parts": len(parts), "text": text}
    ids = []
    for part in parts:
        ids.append(_send_one(target, part, reply_to).get("message_id"))
        reply_to = None
    return {"ok": True, "chat_id": target, "message_ids": ids}


def notify_sink(text: str, level: str = "info") -> None:
    """For ``notify.SINKS``: forward alerts to the owner chat when Telegram is enabled."""
    s = config.load()
    cfg = s.integration("telegram")
    if s.demo or not cfg.get("enabled") or not cfg.get("notify", True) or not _owner():
        return
    prefix = "Error: " if level == "error" else ""
    send(prefix + text)


@tool("telegram_send_message",
      "Send a message to your own Telegram chat (the owner chat only). Args: text.",
      integration="telegram")
def telegram_send_message(text: str) -> dict[str, Any]:
    """Model-facing. It can only reach the owner chat, so it is not gated."""
    return send(text)


# ------------------------------------------------------------------ receiving
def _chat_text(update: dict[str, Any]) -> tuple[str, str, Optional[int], str]:
    msg = update.get("message") or {}
    chat = msg.get("chat") or {}
    chat_id = str(chat.get("id", "")) if chat.get("type", "private") == "private" else ""
    sender = str((msg.get("from") or {}).get("id", "") or "")
    return chat_id, str(msg.get("text") or "").strip(), msg.get("message_id"), sender


def handle_update(update: dict[str, Any]) -> dict[str, Any]:
    """Process one Telegram update. Pure of network except the reply it sends."""
    chat_id, text, msg_id, _sender = _chat_text(update)
    owner = _owner()
    if not owner or chat_id != owner or not text:
        return {"handled": False, "why": "not the owner chat or no text"}  # silent: no reply to strangers
    cfg = _cfg()
    if _APPROVAL_WORDS.match(text) and not cfg.get("allow_approvals", False):
        reply = ("Approvals are turned off on Telegram. Approve or reject in the terminal, the "
                 "dashboard or Slack.")
        send(reply, owner, msg_id)
        return {"handled": True, "route": "approval_blocked", "answer": reply}
    if text.lower() in {"/start", "/help"}:
        reply = "Hi. Send me a message and I will answer it, same as the terminal."
        send(reply, owner, msg_id)
        return {"handled": True, "route": "help", "answer": reply}
    try:
        from ..router import core  # lazy: the router imports tools, not the other way round

        out = core.handle(text, surface="telegram", user="owner", session=f"telegram:{owner}")
        answer = str(out.get("answer") if isinstance(out, dict) else out or "").strip()
    except Exception as exc:
        log.exception("telegram: router failed")
        answer = f"Something went wrong handling that: {exc.__class__.__name__}"
    answer = answer or "I have nothing to say to that."
    send(answer, owner, msg_id)
    return {"handled": True, "route": "router", "answer": answer}


def poll_once(timeout: Optional[int] = None) -> int:
    """One getUpdates round. Returns how many updates were processed."""
    state = _load_state()
    offset = int(state.get("offset", 0))
    wait = int(_cfg().get("poll_timeout", 30) if timeout is None else timeout)
    updates = _api("getUpdates", offset=offset, timeout=wait, allowed_updates=["message"],
                   _timeout=wait + 15) or []
    for upd in updates:
        offset = max(offset, int(upd.get("update_id", 0)) + 1)
        try:
            handle_update(upd)
        except Exception:
            log.exception("telegram: update %s failed", upd.get("update_id"))
        state["offset"] = offset
        _save_state(state)  # save after each so a crash never replays a handled message
    return len(updates)


def run_listener() -> None:
    """Blocking. Long-poll Telegram and answer the owner chat."""
    _token()
    if not _owner():
        raise RuntimeError("Set integrations.telegram.owner_chat_id in config.yaml first "
                           "(see docs/integrations/telegram.md)")
    try:
        _api("deleteWebhook", drop_pending_updates=False)  # long polling needs no webhook set
    except sc.SocialError as exc:
        log.warning("telegram: could not clear webhook: %s", exc)
    log.info("telegram: polling")
    delay = 1.0
    while True:
        try:
            poll_once()
            delay = 1.0
        except Exception as exc:
            log.warning("telegram: poll failed (%s); retrying in %.0fs", exc, delay)
            time.sleep(delay)
            delay = min(delay * 2, 60.0)


def health() -> tuple[bool, str]:
    me = _api("getMe") or {}
    note = "" if _owner() else " (owner_chat_id not set: it will answer nobody)"
    return True, f"bot @{me.get('username', '?')}{note}"
