"""Slack: two-way chat with your assistant, plus approvals by emoji reaction.

* ``run_listener()`` connects to Slack with Socket Mode (no public URL needed),
  hands every allowed message to the router and replies in the thread.
* Anything that waits for your approval is announced in the approvals channel as a card with Approve and Drop
  buttons (or react with a check mark / X). Only the owner can decide. Kinds in ``confirm_kinds`` (delete_data,
  spend_money, send_message by default) also need the owner to reply ``CONFIRM <id>`` in the card's thread. The
  card is edited to show who decided and what happened. A rejected post is redrafted (see approvals/redraft.py).
* ``post_message`` is Nymrax talking to you in the channels you configured (notify, approvals,
  department channels). The model-facing ``slack_post_message`` tool posts straight away only to
  your notify and approvals channels; any other channel files an approval first.

``slack_bolt`` / ``slack_sdk`` are imported lazily: ``pip install "nymrax[slack]"``.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Optional

from .. import config
from ..approvals.gate import requires_approval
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
        # Channels you have approved for the model's slack_post_message tool to NAME. Posting there
        # still needs your approval each time; only notify_channel and approvals_channel are instant.
        "allowed_channels": [],
        # The one Slack user id that may approve or drop requests (buttons, reactions, CONFIRM). Empty: the
        # same people as allowed_user_ids (default: the workspace primary owner).
        "owner_user_id": "",
        # Kinds that also need an in-thread "CONFIRM <id>" reply from the owner before they can be approved.
        "confirm_kinds": ["delete_data", "spend_money", "send_message"],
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


_CODE = re.compile(r"```.*?```|`[^`\n]+`", re.S)


def to_mrkdwn(text: str) -> str:
    """Turn the Markdown models write into Slack's own format, so `**bold**` and `## Heading` don't show as
    raw symbols. Code spans and blocks are left exactly as they are."""
    if not text:
        return text
    saved: list[str] = []

    def keep(m: "re.Match[str]") -> str:
        saved.append(m.group(0))
        return f"\x00{len(saved) - 1}\x00"

    t = _CODE.sub(keep, text)
    t = re.sub(r"(?m)^[ \t]*#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$", lambda m: "\x01" + m.group(1).strip("*_ ") + "\x02", t)
    t = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", "\x01\\1\x02", t)
    t = re.sub(r"(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)", "\x01\\1\x02", t)
    t = re.sub(r"(?m)^([ \t]*)[*+-][ \t]+", "\\1• ", t)
    t = re.sub(r"(?<![*\w])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![*\w])", r"_\1_", t)
    t = re.sub(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)", r"<\2|\1>", t)
    t = re.sub(r"(?m)^[ \t]*(?:-{3,}|\*{3,}|_{3,})[ \t]*$", "", t)
    t = t.replace("\x01", "*").replace("\x02", "*")
    t = re.sub(r"\x00(\d+)\x00", lambda m: saved[int(m.group(1))], t)
    return re.sub(r"\n{3,}", "\n\n", t)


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
def _instant_channels() -> set[str]:
    """The only channels the model may post to without asking: your own notify and approvals channels."""
    cfg = _cfg()
    names = [cfg.get("notify_channel"), cfg.get("approvals_channel", "approvals")]
    return {_clean_channel(str(n)) for n in names if n}


@requires_approval("send_message",
                   summary=lambda channel, text, **_: f"Slack: post to #{_clean_channel(channel)}: {_short(text, 100)}")
def _post_with_approval(channel: str, text: str, thread_ts: Optional[str] = None) -> dict[str, Any]:
    return post_message(_clean_channel(channel), text, thread_ts)


@tool("slack_post_message",
      "Post a message to Slack. Your own notify and approvals channels post at once; any other channel "
      "files an approval request first. Args: channel, text, thread_ts (optional).",
      integration="slack")
def slack_post_message(channel: str, text: str, thread_ts: Optional[str] = None) -> dict[str, Any]:
    """Model-facing. Posting anywhere but the owner's own notify/approvals channel is outward, so it is gated."""
    name = _clean_channel(channel)
    if name in _instant_channels():
        return post_message(name, text, thread_ts)
    return _post_with_approval(name, text, thread_ts)


def post_message(channel: str, text: str, thread_ts: Optional[str] = None) -> dict[str, Any]:
    """Internal: Nymrax posting to a channel it was configured to use."""
    channel = _clean_channel(channel)
    if config.load().demo:
        return {"ok": True, "channel": channel, "ts": "1700000000.000100", "demo": True,
                "text": text, "thread_ts": thread_ts}
    kwargs: dict[str, Any] = {"channel": channel, "text": to_mrkdwn(text)}
    if thread_ts:
        kwargs["thread_ts"] = thread_ts
    resp = _client().chat_postMessage(**kwargs)
    return {"ok": bool(resp.get("ok")), "channel": resp.get("channel", channel), "ts": resp.get("ts")}


# ------------------------------------------------------------------ approvals
_PREVIEW_LIMIT = 2800
_TEXT_KEYS = ("text", "caption", "body", "message", "content", "description")
_QID = re.compile(r"^apv-[A-Za-z0-9-]{1,64}$")
APPROVE_ACTION, DROP_ACTION = "nymrax_approve", "nymrax_drop"


def _may_decide(user: Optional[str], client: Any) -> bool:
    """Only the configured owner decides. With ``owner_user_id`` unset, the same people as ``_is_allowed``."""
    if not user:
        return False
    owner = str(_cfg().get("owner_user_id") or "").strip()
    return user == owner if owner else _is_allowed(user, client)


def confirm_kinds() -> set[str]:
    raw = _cfg().get("confirm_kinds")
    return {str(k) for k in (["delete_data", "spend_money", "send_message"] if raw is None else raw)}


def needs_confirm(rec: Any) -> bool:
    return rec.action_kind in confirm_kinds()


def _confirm_re(queue_id: str) -> "re.Pattern[str]":
    return re.compile(r"\s*confirm\s+" + re.escape(queue_id) + r"\s*[.!]?\s*", re.I)


def has_confirm(client: Any, channel: str, ts: str, queue_id: str) -> bool:
    """True when the owner replied exactly ``CONFIRM <id>`` in the card's thread."""
    try:
        msgs = client.conversations_replies(channel=channel, ts=ts, limit=200).get("messages", [])
    except Exception:  # noqa: BLE001 - when in doubt, it is not confirmed
        log.warning("slack: could not read the thread to look for CONFIRM")
        return False
    pat = _confirm_re(queue_id)
    return any(m.get("ts") != ts and not m.get("bot_id") and pat.fullmatch(str(m.get("text") or ""))
               and _may_decide(m.get("user"), client) for m in msgs)


def _approval_text(rec: Any) -> str:
    return (f":inbox_tray: *Approval needed* `{rec.queue_id}`\n"
            f"*{rec.action_kind}* requested by {rec.requested_by}\n"
            f">{_short(rec.summary, 500)}\n"
            f"{_full_text(rec)}"
            "Press Approve or Drop, or react :white_check_mark: / :x:."
            + (f" This kind needs a reply `CONFIRM {rec.queue_id}` in this thread first." if needs_confirm(rec) else ""))


def _media_text(rec: Any) -> str:
    media = (rec.payload or {}).get("media") or {}
    return "".join(f"*File {k}:* `{v.get('path')}` sha256 `{str(v.get('sha256'))[:12]}` (locked: it must still match when it runs)\n"
                   for k, v in media.items())


def _full_text(rec: Any) -> str:
    """The exact text that will go out, so you approve what you have actually read."""
    args = (rec.payload or {}).get("args") or {}
    for key in _TEXT_KEYS:
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            quoted = "\n".join("> " + line for line in val[:_PREVIEW_LIMIT].splitlines())
            cut = "_(cut for Slack: too long to approve here, use the dashboard or terminal)_\n" if len(val) > _PREVIEW_LIMIT else ""
            return f"*Full {key}:*\n{quoted}\n{cut}{_media_text(rec)}"
    return _media_text(rec)


def _cut_in_preview(rec: Any) -> bool:
    """True when part of the text that would go out was not shown in the Slack message."""
    args = (rec.payload or {}).get("args") or {}
    return any(isinstance(args.get(k), str) and len(args[k]) > _PREVIEW_LIMIT for k in _TEXT_KEYS)


def _review_line(rec: Any) -> str:
    bits = []
    for e in rec.evidence or []:
        if e.get("kind") in ("review", "picture_review"):
            label = "Review" if e["kind"] == "review" else "Picture review"
            bits.append(f"{label}: *{e.get('verdict', '?')}*" + (f" {_short(e.get('notes', ''), 160)}" if e.get("notes") else ""))
    return " | ".join(bits)


def _sections(text: str, limit: int = 2900) -> list[str]:
    out, rest = [], text
    while rest:
        cut = min(len(rest), limit)
        if cut < len(rest):
            cut = rest.rfind("\n", 0, cut) + 1 or cut
        out.append(rest[:cut])
        rest = rest[cut:]
    return out or [""]


def approval_blocks(rec: Any, *, decided: str = "") -> list[dict[str, Any]]:
    """Block Kit for the approval card. ``decided`` (a line like "Approved by <@U1>") replaces the buttons."""
    head = (f":inbox_tray: *Approval needed* `{rec.queue_id}`\n*{rec.action_kind}* requested by {rec.requested_by}\n"
            f">{_short(rec.summary, 500)}")
    blocks: list[dict[str, Any]] = [{"type": "section", "text": {"type": "mrkdwn", "text": head[:2900]}}]
    body = _full_text(rec).strip()
    for chunk in _sections(body)[:30] if body else []:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": chunk}})
    notes = _review_line(rec)
    if notes:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": notes[:2900]}]})
    if decided:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": decided[:2900]}]})
        return blocks
    hint = "Or react :white_check_mark: / :x:."
    if needs_confirm(rec):
        hint = f":lock: Reply `CONFIRM {rec.queue_id}` in this thread, then press Approve. " + hint
    if _cut_in_preview(rec):
        hint = "Too long to approve in Slack: open the dashboard or terminal to approve. You can still Drop it."
    blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": hint}]})
    buttons: list[dict[str, Any]] = []
    if not _cut_in_preview(rec):
        buttons.append({"type": "button", "style": "primary", "text": {"type": "plain_text", "text": "Approve"},
                        "action_id": APPROVE_ACTION, "value": rec.queue_id})
    buttons.append({"type": "button", "style": "danger", "text": {"type": "plain_text", "text": "Drop"},
                    "action_id": DROP_ACTION, "value": rec.queue_id})
    blocks.append({"type": "actions", "block_id": f"nymrax_{rec.queue_id}"[:255], "elements": buttons})
    return blocks


def announce_approval(rec: Any) -> dict[str, Any]:
    """Post a pending request to the approvals channel (with Approve / Drop buttons) and remember its ts."""
    channel = _clean_channel(str(_cfg().get("approvals_channel", "approvals")))
    if config.load().demo:
        ts = f"demo.{rec.queue_id}"
        _remember(channel, ts, rec.queue_id)
        return {"ok": True, "channel": channel, "ts": ts, "queue_id": rec.queue_id, "demo": True,
                "blocks": approval_blocks(rec)}
    resp = _client().chat_postMessage(channel=channel, text=_approval_text(rec), blocks=approval_blocks(rec))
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


def decide(queue_id: str, decision: str, user: str, *, channel: str, ts: str, via: str,
           allowed: Optional[Callable[[str], bool]] = None,
           confirmed: Optional[Callable[[str, str, str], bool]] = None,
           say: Optional[Callable[[str], None]] = None, reason: str = "") -> dict[str, Any]:
    """The one path every Slack decision takes (button, reaction). It ends in ``queue.approve`` +
    ``gate.execute_approved``, so there is no second way to run an action.

    Checks, in order: the person is the owner; the request is still pending; approving never covers text
    cut from the preview; kinds that need it have an owner ``CONFIRM <id>`` in the thread. Only then is the
    decision claimed (so a double click decides once) and applied. ``allowed`` and ``confirmed`` default to
    refusing: a caller that does not supply them cannot approve."""
    from ..approvals import gate, once, queue

    def tell(text: str) -> None:
        if say:
            try:
                say(text)
            except Exception:  # noqa: BLE001
                log.exception("slack: thread reply failed")

    if allowed is None or not allowed(user):
        return {"handled": False, "why": "user not allowed", "queue_id": queue_id}
    rec = queue.get(queue_id)
    if rec is None:
        return {"handled": False, "why": "no such request", "queue_id": queue_id}
    if rec.status != queue.PENDING:
        return {"handled": False, "why": f"already {rec.status}", "queue_id": queue_id, "status": rec.status}
    if decision == "approve":
        if _cut_in_preview(rec):
            # An emoji or button must never approve text the owner could not read in full.
            tell(f":no_entry: `{queue_id}` is longer than Slack shows. Read all of it in the dashboard or terminal, "
                 "then approve there.")
            return {"handled": False, "why": "preview was cut", "queue_id": queue_id}
        if needs_confirm(rec) and not (confirmed and confirmed(channel, ts, queue_id)):
            tell(f":lock: `{queue_id}` is a {rec.action_kind} request. Reply `CONFIRM {queue_id}` in this thread, "
                 "then approve it.")
            return {"handled": False, "why": "needs CONFIRM", "queue_id": queue_id}
    if not once.claim(f"decide:{queue_id}"):
        return {"handled": False, "why": "already being decided", "queue_id": queue_id}
    try:
        if decision == "reject":
            queue.reject(queue_id, by=user, via=via, reason=reason or f"rejected in Slack ({via})")
        else:
            queue.approve(queue_id, by=user, via=via)
    except (ValueError, KeyError) as exc:
        tell(f"Could not change `{queue_id}`: {_short(exc, 200)}")
        return {"handled": False, "why": str(exc), "queue_id": queue_id, "outcome": f"could not change: {_short(exc, 120)}"}
    if decision == "reject":
        tell(f":x: Rejected `{queue_id}`. Nothing was done.")
        out: dict[str, Any] = {"handled": True, "decision": "reject", "queue_id": queue_id, "outcome": "dropped, nothing ran"}
        try:
            from ..approvals import redraft

            rd = redraft.start(queue.get(queue_id) or rec, reason)
            out["redraft"] = rd
            if rd.get("queued"):
                tell("Sent back to the crew for a new draft; it will come here as a new request.")
                out["outcome"] += "; a new draft was requested"
        except Exception:  # noqa: BLE001 - a redraft problem never undoes the rejection
            log.exception("slack: redraft failed to start")
        return out
    result = gate.execute_approved(queue_id)
    if result.get("deferred"):
        note = f"approved; {result.get('note', 'runs at its scheduled time')}"
        tell(f":white_check_mark: Approved `{queue_id}`; it {result.get('note', 'runs at its scheduled time')}.")
    elif result.get("ok"):
        note = f"approved and done: {_short(result.get('result'), 160)}"
        tell(f":white_check_mark: Approved and done `{queue_id}`.\n{_short(result.get('result'), 400)}")
    else:
        note = f"approved, but it did not run: {_short(result.get('error'), 160)}"
        tell(f":warning: Approved `{queue_id}` but it did not run: {_short(result.get('error'), 300)}")
    return {"handled": True, "decision": "approve", "queue_id": queue_id, "result": result, "outcome": note}


def handle_reaction(event: dict[str, Any], reply: Optional[Callable[[str, str, str], None]] = None,
                    allowed: Optional[Callable[[str], bool]] = None,
                    bot_id: Optional[str] = None,
                    confirmed: Optional[Callable[[str, str, str], bool]] = None) -> dict[str, Any]:
    """Apply a reaction_added event to the approval queue.

    ``allowed(user)`` decides whether a person may decide; ``reply(channel, ts, text)`` posts a thread
    note; ``confirmed(channel, ts, queue_id)`` says whether the owner replied CONFIRM. All three are passed
    in by the listener so this stays testable."""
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
    out = decide(queue_id, decision, user, channel=channel, ts=ts, via="slack", allowed=allowed,
                 confirmed=confirmed, say=(lambda t: reply(channel, ts, t)) if reply else None)
    out.pop("outcome", None)
    return out


def handle_action(body: dict[str, Any], client: Any = None, *,
                  allowed: Optional[Callable[[str], bool]] = None,
                  confirmed: Optional[Callable[[str, str, str], bool]] = None,
                  reply: Optional[Callable[[str, str, str], None]] = None) -> dict[str, Any]:
    """A Block Kit button press (``block_actions`` payload). Approve and Drop go through :func:`decide`; the
    card is then edited to show who decided and what happened. Defaults use ``client`` for the checks."""
    from ..approvals import queue

    action = (body.get("actions") or [{}])[0]
    aid, queue_id = action.get("action_id"), str(action.get("value") or "")
    user = (body.get("user") or {}).get("id")
    cont = body.get("container") or {}
    channel = (body.get("channel") or {}).get("id") or cont.get("channel_id") or ""
    ts = (body.get("message") or {}).get("ts") or cont.get("message_ts") or ""
    if aid not in (APPROVE_ACTION, DROP_ACTION) or not _QID.match(queue_id) or not user:
        return {"handled": False, "why": "not an approval button"}
    if _lookup(channel, ts) != queue_id:
        return {"handled": False, "why": "this message is not that request's card", "queue_id": queue_id}
    if allowed is None and client is not None:
        allowed = lambda u: _may_decide(u, client)  # noqa: E731
    if confirmed is None and client is not None:
        confirmed = lambda c, t, q: has_confirm(client, c, t, q)  # noqa: E731
    if reply is None and client is not None:
        reply = lambda c, t, x: client.chat_postMessage(channel=c, text=x, thread_ts=t)  # noqa: E731
    decision = "approve" if aid == APPROVE_ACTION else "reject"
    reason = _thread_reason(client, channel, ts, queue_id) if decision == "reject" and client is not None else ""
    out = decide(queue_id, decision, user, channel=channel, ts=ts, via="slack_button", allowed=allowed,
                 confirmed=confirmed, say=(lambda t: reply(channel, ts, t)) if reply else None, reason=reason)
    if out.get("handled") and client is not None:
        rec = queue.get(queue_id)
        if rec is not None:
            verb = "Approved" if decision == "approve" else "Dropped"
            line = f"*{verb}* by <@{user}> at {time.strftime('%Y-%m-%d %H:%M')}. {out.get('outcome', '')}".strip()
            try:
                client.chat_update(channel=channel, ts=ts, text=f"{verb}: {_short(rec.summary, 200)}",
                                   blocks=approval_blocks(rec, decided=line))
            except Exception:  # noqa: BLE001
                log.exception("slack: could not edit the approval card")
    return out


def _thread_reason(client: Any, channel: str, ts: str, queue_id: str) -> str:
    """The owner's last plain reply in the card's thread, used as the reason for a Drop."""
    try:
        msgs = client.conversations_replies(channel=channel, ts=ts, limit=200).get("messages", [])
    except Exception:  # noqa: BLE001
        return ""
    for m in reversed(msgs):
        text = str(m.get("text") or "").strip()
        if m.get("ts") != ts and not m.get("bot_id") and text and not _confirm_re(queue_id).fullmatch(text) \
                and _may_decide(m.get("user"), client):
            return text[:500]
    return ""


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
    client.chat_postMessage(channel=ch, text=to_mrkdwn(reply), thread_ts=thread_ts)


def run_listener() -> None:
    """Blocking. Connect with Socket Mode and serve chat plus approval reactions."""
    from slack_bolt import App  # lazy imports: the "slack" extra
    from slack_bolt.adapter.socket_mode import SocketModeHandler

    from ..approvals import queue
    from ..approvals import redraft  # noqa: F401  (registers the redraft_post job kind)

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
                                      allowed=lambda u: _may_decide(u, client),
                                      confirmed=lambda c, t, q: has_confirm(client, c, t, q)))

    def _on_button(ack: Callable[[], None], body: dict[str, Any], client: Any) -> None:
        ack()  # Slack wants an answer within 3 seconds; the work happens in a thread
        spawn(handle_action, body, client)

    app.action(APPROVE_ACTION)(_on_button)
    app.action(DROP_ACTION)(_on_button)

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
