"""Slack: two-way chat with your assistant, plus approvals by emoji reaction.

* ``run_listener()`` connects to Slack with Socket Mode (no public URL needed),
  hands every allowed message to the router and replies in the thread.
* Anything that waits for your approval is announced in the approvals channel.
  React with a check mark or thumbs up to approve, an X or thumbs down to reject.
* ``post_message`` lets the assistant talk to you. It is not gated, because it
  only posts inside your own workspace.

``slack_bolt`` / ``slack_sdk`` are imported lazily: ``pip install "nymrax[slack]"``.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Optional

from .. import config
from ..tools import tool
from .base import Integration, Secret

log = logging.getLogger(__name__)

INTEGRATION = Integration(
    name="slack",
    label="Slack",
    category="chat",
    description=("Talk to your assistant from Slack (DMs and @mentions) and approve or reject "
                 "its requests with an emoji reaction."),
    secrets=(
        Secret("SLACK_BOT_TOKEN", "Bot token (starts with xoxb-)",
               "api.slack.com/apps > your app > OAuth & Permissions > Bot User OAuth Token"),
        Secret("SLACK_APP_TOKEN", "App-level token (starts with xapp-)",
               "api.slack.com/apps > your app > Basic Information > App-Level Tokens "
               "(scope connections:write)"),
    ),
    pip_extra="slack",
    settings={
        "enabled": False,
        "approvals_channel": "approvals",
        "department_channel_prefix": "dept-",
        # Empty list means owner-only: the workspace's primary owner is the only person
        # the assistant answers and the only one whose reactions count.
        "allowed_user_ids": [],
        # Public/private channels (names) where every message from an allowed user is a
        # command. Everywhere else the assistant answers DMs and @mentions only.
        "command_channels": [],
        "bot_handles": [],   # extra words that address the bot in plain text, e.g. ["nymrax"]
        # Where the model may post with the slack_post_message tool, besides notify_channel,
        # approvals_channel, command_channels and dept-* channels. Nothing else.
        "allowed_channels": [],
    },
    docs="integrations/slack.md",
    paid=False,
)

APPROVE_EMOJI = {"white_check_mark", "heavy_check_mark", "+1", "thumbsup"}
REJECT_EMOJI = {"x", "negative_squared_cross_mark", "no_entry", "no_entry_sign", "-1", "thumbsdown"}

_SEEN: "OrderedDict[str, None]" = OrderedDict()
_SEEN_MAX = 512
_SEEN_LOCK = threading.Lock()
_MAP_LOCK = threading.Lock()
_OWNER_CACHE: dict[str, str] = {}


# ------------------------------------------------------------------ helpers
def _cfg() -> dict[str, Any]:
    return config.load().integration("slack")


def _client(token: str = "") -> Any:
    from slack_sdk import WebClient  # lazy: needs the "slack" extra
    tok = token or config.secret("SLACK_BOT_TOKEN")
    if not tok:
        raise RuntimeError("SLACK_BOT_TOKEN is not set")
    return WebClient(token=tok)


def department_channel(department: str) -> str:
    """Channel name for a department, e.g. ``dept-research``."""
    prefix = str(_cfg().get("department_channel_prefix", "dept-"))
    slug = re.sub(r"[^a-z0-9_-]+", "-", department.strip().lower()).strip("-")
    return f"{prefix}{slug}"


def _clean_channel(channel: str) -> str:
    return channel.strip().lstrip("#")


def _map_path() -> Path:
    p = config.load().data_dir / "slack_approvals.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _load_map() -> dict[str, str]:
    p = _map_path()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _remember(channel: str, ts: str, queue_id: str) -> None:
    with _MAP_LOCK:
        m = _load_map()
        m[f"{channel}:{ts}"] = queue_id
        p = _map_path()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(m, indent=2), encoding="utf-8", newline="\n")
        tmp.replace(p)


def _lookup(channel: str, ts: str) -> Optional[str]:
    return _load_map().get(f"{channel}:{ts}")


def _seen(ts: Optional[str]) -> bool:
    """True when this event was already handled (records it when new)."""
    if not ts:
        return False
    with _SEEN_LOCK:
        if ts in _SEEN:
            return True
        _SEEN[ts] = None
        while len(_SEEN) > _SEEN_MAX:
            _SEEN.popitem(last=False)
    return False


def _short(text: Any, limit: int = 600) -> str:
    s = str(text).replace("\r", " ").strip()
    return s if len(s) <= limit else s[: limit - 3].rstrip() + "..."


def _strip_mention(text: str, bot_id: Optional[str]) -> str:
    if bot_id:
        text = re.sub(rf"<@{re.escape(bot_id)}>", "", text or "")
    return (text or "").strip()


def _owner_ids(client: Any) -> set[str]:
    """Allowed user ids: the configured list, or the workspace primary owner."""
    configured = {str(u) for u in (_cfg().get("allowed_user_ids") or []) if u}
    if configured:
        return configured
    if "owner" in _OWNER_CACHE:
        return {_OWNER_CACHE["owner"]}
    cursor = None
    while True:
        resp = client.users_list(limit=200, **({"cursor": cursor} if cursor else {}))
        for member in resp.get("members", []):
            if member.get("is_primary_owner") and not member.get("is_bot"):
                _OWNER_CACHE["owner"] = member["id"]
                return {member["id"]}
        cursor = (resp.get("response_metadata") or {}).get("next_cursor")
        if not cursor:
            return set()


def _is_allowed(user: Optional[str], client: Any) -> bool:
    if not user:
        return False
    try:
        return user in _owner_ids(client)
    except Exception as exc:
        log.warning("slack: could not resolve the owner (%s); refusing", exc)
        return False


# ------------------------------------------------------------------ tool
def _model_channels() -> set[str]:
    cfg = _cfg()
    names = [cfg.get("notify_channel"), cfg.get("approvals_channel", "approvals"),
             *(cfg.get("command_channels") or []), *(cfg.get("allowed_channels") or [])]
    return {_clean_channel(str(n)) for n in names if n}


@tool("slack_post_message",
      "Post a message to one of your own Nymrax Slack channels (notify, approvals, command or dept- "
      "channels). Args: channel, text, thread_ts (optional).",
      integration="slack")
def slack_post_message(channel: str, text: str, thread_ts: Optional[str] = None) -> dict[str, Any]:
    """Model-facing: only the channels you set up for Nymrax, never other people's channels or DMs."""
    name = _clean_channel(channel)
    from ..departments import all_departments

    dept_channels = {department_channel(d) for d in all_departments()}
    if name not in _model_channels() and name not in dept_channels:
        return {"ok": False, "error": f"#{name} is not one of your Nymrax channels. Add it to "
                                       "integrations.slack.allowed_channels to allow it."}
    return post_message(name, text, thread_ts)


def post_message(channel: str, text: str, thread_ts: Optional[str] = None) -> dict[str, Any]:
    """Internal: Nymrax posting to a channel it was configured to use."""
    channel = _clean_channel(channel)
    if config.load().demo:
        return {"ok": True, "channel": channel, "ts": "1700000000.000100", "demo": True,
                "text": text, "thread_ts": thread_ts}
    kwargs: dict[str, Any] = {"channel": channel, "text": text}
    if thread_ts:
        kwargs["thread_ts"] = thread_ts
    resp = _client().chat_postMessage(**kwargs)
    return {"ok": bool(resp.get("ok")), "channel": resp.get("channel", channel), "ts": resp.get("ts")}


# ------------------------------------------------------------------ approvals
def _approval_text(rec: Any) -> str:
    return (f":inbox_tray: *Approval needed* `{rec.queue_id}`\n"
            f"*{rec.action_kind}* requested by {rec.requested_by}\n"
            f">{_short(rec.summary, 500)}\n"
            f"{_full_text(rec)}"
            "React :white_check_mark: or :+1: to approve, :x: or :-1: to reject.")


def _full_text(rec: Any) -> str:
    """The exact text that will go out, so you approve what you have actually read."""
    args = (rec.payload or {}).get("args") or {}
    for key in ("text", "caption", "body", "message", "content", "description"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            quoted = "\n".join("> " + line for line in val[:2800].splitlines())
            return f"*Full {key}:*\n{quoted}\n" + ("_(cut for Slack; see the dashboard)_\n" if len(val) > 2800 else "")
    return ""


def announce_approval(rec: Any) -> dict[str, Any]:
    """Post a pending request to the approvals channel and remember its message ts."""
    channel = _clean_channel(str(_cfg().get("approvals_channel", "approvals")))
    if config.load().demo:
        ts = f"demo.{rec.queue_id}"
        _remember(channel, ts, rec.queue_id)
        return {"ok": True, "channel": channel, "ts": ts, "queue_id": rec.queue_id, "demo": True}
    resp = _client().chat_postMessage(channel=channel, text=_approval_text(rec))
    ch, ts = resp.get("channel", channel), resp.get("ts")
    if ts:
        _remember(ch, ts, rec.queue_id)
    return {"ok": bool(resp.get("ok")), "channel": ch, "ts": ts, "queue_id": rec.queue_id}


def decision_for(reaction: str) -> Optional[str]:
    if reaction in APPROVE_EMOJI:
        return "approve"
    if reaction in REJECT_EMOJI:
        return "reject"
    return None


def handle_reaction(event: dict[str, Any], reply: Optional[Callable[[str, str, str], None]] = None,
                    allowed: Optional[Callable[[str], bool]] = None,
                    bot_id: Optional[str] = None) -> dict[str, Any]:
    """Apply a reaction_added event to the approval queue.

    ``allowed(user)`` decides whether a person may decide; ``reply(channel, ts, text)``
    posts a thread note. Both are passed in by the listener so this stays testable.
    """
    from ..approvals import gate, queue

    user = event.get("user")
    item = event.get("item") or {}
    if not user or user == bot_id or item.get("type") != "message":
        return {"handled": False, "why": "not a person reacting to a message"}
    decision = decision_for(str(event.get("reaction", "")))
    if decision is None:
        return {"handled": False, "why": "not an approval emoji"}
    channel, ts = item.get("channel", ""), item.get("ts", "")
    queue_id = _lookup(channel, ts)
    if not queue_id:
        return {"handled": False, "why": "message is not an approval request"}
    if allowed is not None and not allowed(user):
        return {"handled": False, "why": "user not allowed", "queue_id": queue_id}

    def say(text: str) -> None:
        if reply:
            try:
                reply(channel, ts, text)
            except Exception:
                log.exception("slack: thread reply failed")

    try:
        if decision == "reject":
            queue.reject(queue_id, by=user, via="slack", reason="rejected by reaction")
            say(f":x: Rejected `{queue_id}`. Nothing was done.")
            return {"handled": True, "decision": "reject", "queue_id": queue_id}
        queue.approve(queue_id, by=user, via="slack")
    except (ValueError, KeyError) as exc:
        say(f"Could not change `{queue_id}`: {_short(exc, 200)}")
        return {"handled": False, "why": str(exc), "queue_id": queue_id}
    result = gate.execute_approved(queue_id)
    if result.get("ok"):
        say(f":white_check_mark: Approved and done `{queue_id}`.\n{_short(result.get('result'), 400)}")
    else:
        say(f":warning: Approved `{queue_id}` but it did not run: {_short(result.get('error'), 300)}")
    return {"handled": True, "decision": "approve", "queue_id": queue_id, "result": result}


# ------------------------------------------------------------------ chat
def should_answer(event: dict[str, Any], bot_id: Optional[str], channel_name: str = "",
                  handles_re: Optional["re.Pattern[str]"] = None) -> bool:
    """Pure filter: is this message one the assistant should answer?"""
    if event.get("bot_id") or (bot_id and event.get("user") == bot_id):
        return False
    if event.get("subtype") and event.get("subtype") != "file_share":
        return False
    text = str(event.get("text") or "").strip()
    if not text:
        return False
    ctype = event.get("channel_type")
    if ctype == "im":
        return True
    approvals = _clean_channel(str(_cfg().get("approvals_channel", "approvals")))
    if channel_name == approvals:
        return False
    if bot_id and f"<@{bot_id}>" in text:
        return True
    if channel_name and channel_name in [_clean_channel(str(c)) for c in _cfg().get("command_channels") or []]:
        return True
    return bool(handles_re and handles_re.search(text))


def answer_text(text: str, user: str) -> str:
    """Send text to the router and return the answer to post."""
    from ..router import core  # lazy: the router imports tools, not the other way round
    out = core.handle(text, surface="slack", user=user)
    answer = out.get("answer") if isinstance(out, dict) else out
    return str(answer or "").strip() or "I have nothing to say to that."


def _handle_message(event: dict[str, Any], client: Any, bot_id: Optional[str],
                    channel_names: dict[str, str], handles_re: Optional["re.Pattern[str]"]) -> None:
    ch = event.get("channel", "")
    name = channel_names.get(ch) or ""
    if not name and event.get("channel_type") != "im":
        try:
            info = client.conversations_info(channel=ch).get("channel") or {}
            name = info.get("name", "")
            channel_names[ch] = name
        except Exception:
            name = ""
    if not should_answer(event, bot_id, name, handles_re) or _seen(event.get("ts")):
        return
    user = event.get("user")
    if not _is_allowed(user, client):
        return
    thread_ts = event.get("thread_ts") or event.get("ts")
    try:
        client.reactions_add(channel=ch, timestamp=event["ts"], name="eyes")
    except Exception:
        pass
    text = _strip_mention(str(event.get("text") or ""), bot_id)
    try:
        reply = answer_text(text, str(user))
    except Exception as exc:
        log.exception("slack: router failed")
        reply = f"Something went wrong handling that: {_short(exc, 200)}"
    client.chat_postMessage(channel=ch, text=reply, thread_ts=thread_ts)


def run_listener() -> None:
    """Blocking. Connect with Socket Mode and serve chat plus approval reactions."""
    from slack_bolt import App  # lazy imports: the "slack" extra
    from slack_bolt.adapter.socket_mode import SocketModeHandler

    from ..approvals import queue

    bot_token, app_token = config.secret("SLACK_BOT_TOKEN"), config.secret("SLACK_APP_TOKEN")
    if not bot_token or not app_token:
        raise RuntimeError("Set SLACK_BOT_TOKEN and SLACK_APP_TOKEN in your .env first")
    app = App(token=bot_token)
    auth = app.client.auth_test()
    bot_id = auth.get("user_id")
    handles = [h for h in (_cfg().get("bot_handles") or []) if h]
    handles_re = (re.compile(r"(?:^\s*|@)(?:%s)\b" % "|".join(re.escape(h) for h in handles), re.I)
                  if handles else None)
    channel_names: dict[str, str] = {}

    def spawn(target: Callable[..., None], *args: Any) -> None:
        threading.Thread(target=target, args=args, daemon=True).start()

    @app.event("app_mention")
    def _on_mention(event: dict[str, Any], client: Any) -> None:
        spawn(_handle_message, event, client, bot_id, channel_names, handles_re)

    @app.event("message")
    def _on_message(event: dict[str, Any], client: Any) -> None:
        spawn(_handle_message, event, client, bot_id, channel_names, handles_re)

    @app.event("reaction_added")
    def _on_reaction(event: dict[str, Any], client: Any) -> None:
        def reply(channel: str, ts: str, text: str) -> None:
            client.chat_postMessage(channel=channel, text=text, thread_ts=ts)

        spawn(lambda: handle_reaction(event, reply=reply, bot_id=bot_id,
                                      allowed=lambda u: _is_allowed(u, client)))

    def _announce(rec: Any) -> None:
        try:
            announce_approval(rec)
        except Exception:
            log.exception("slack: could not announce %s", getattr(rec, "queue_id", "?"))

    queue.on_enqueue(_announce)
    for rec in queue.list_pending():  # announce anything already waiting
        if rec.queue_id not in _load_map().values():
            _announce(rec)
    log.info("slack: connecting via Socket Mode")
    SocketModeHandler(app, app_token).start()


def health() -> tuple[bool, str]:
    resp = _client().auth_test()
    return bool(resp.get("ok")), f"bot {resp.get('user', '?')} in {resp.get('team', '?')}"
