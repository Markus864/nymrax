"""Tool registry and deterministic routing.

A tool is a plain Python function an agent (or the router) can call. Tools
register with :func:`tool`. Each tool may carry ``triggers``: regular
expressions that let the router answer common requests ("what's the
weather", "check my email") directly, without asking a model to guess. Only
when no trigger matches does the router hand the request to a model.

That ordering matters: letting a small model pick tools freely makes it
invent tool results. Deterministic first, model last.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .approvals.gate import is_gated


@dataclass
class Tool:
    name: str
    description: str
    func: Callable[..., Any]
    integration: str = "core"
    triggers: list[re.Pattern[str]] = field(default_factory=list)
    args_from_text: Optional[Callable[[str, re.Match[str]], dict[str, Any]]] = None
    # False: only the owner can start it by typing the trigger on a trusted surface.
    # The model never sees it and MCP clients can't call it (for billed or risky actions).
    model_callable: bool = True
    # True: changes something (a draft, an event, a row, a spoken line) without being outward.
    # Read-only crews never get these; execute crews do. Outward tools are always gated.
    writes: bool = False

    @property
    def outward(self) -> bool:
        return is_gated(self.func)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self.func(*args, **kwargs)


_TOOLS: dict[str, Tool] = {}

# Built-in tools that change something without being outward (read-only crews never get them).
WRITE_TOOLS = {"calendar_create", "gmail_draft", "sheets_append", "tasks_add", "tasks_complete",
               "n8n_trigger", "n8n_set_active", "n8n_reactivate", "say_out_loud",
               "slack_post_message", "vault_save_draft", "remember",
               "calendar_create_nl", "gmail_draft_reply", "tasks_uncomplete", "drive_write_text", "drive_upload",
               "drive_rename", "files_move_duplicates", "files_archive", "files_rename", "files_revert_last",
               "watch_camera", "stop_watching_camera", "telegram_send_message", "stop_avatar_session"}


def tool(name: str, description: str, *, integration: str = "core",
         triggers: tuple[str, ...] | list[str] = (),
         args_from_text: Optional[Callable[[str, re.Match[str]], dict[str, Any]]] = None,
         model_callable: bool = True,
         writes: bool = False,
         ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register a function as a tool. Put ``@tool`` ABOVE ``@requires_approval``."""
    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        _TOOLS[name] = Tool(
            name=name, description=description, func=func, integration=integration,
            triggers=[re.compile(t, re.I) for t in triggers], args_from_text=args_from_text,
            model_callable=model_callable, writes=writes or name in WRITE_TOOLS,
        )
        return func
    return decorator


def is_read_only(t: Tool) -> bool:
    return not t.writes and not t.outward


def all_tools() -> list[Tool]:
    return list(_TOOLS.values())


def get(name: str) -> Optional[Tool]:
    return _TOOLS.get(name)


def match(text: str) -> Optional[tuple[Tool, dict[str, Any]]]:
    """Return the first tool whose trigger matches, with its parsed arguments."""
    for t in _TOOLS.values():
        for rx in t.triggers:
            m = rx.search(text)
            if m:
                args = t.args_from_text(text, m) if t.args_from_text else {}
                return t, args
    return None


def describe(tools: Optional[list[Tool]] = None) -> str:
    """Compact tool list for a model prompt."""
    tools = tools if tools is not None else all_tools()
    lines = []
    for t in tools:
        flag = " (needs owner approval)" if t.outward else ""
        lines.append(f"- {t.name}: {t.description}{flag}")
    return "\n".join(lines)


def render(result: Any) -> str:
    """Tool output as text for a person or a model (approval requests read naturally)."""
    if isinstance(result, str):
        return result
    if isinstance(result, dict) and result.get("status") == "pending_approval":
        return (f"Filed for the owner's approval ({result['queue_id']}): {result.get('summary', '')}. "
                f"Nothing happens until they say `approve {result['queue_id']}`.")
    if isinstance(result, dict) and result.get("status") == "held":
        return f"The reviewer held this and it was not queued: {result.get('review', {}).get('notes', '')}"
    return json.dumps(result, indent=2, default=str)[:4000]


def call(name: str, args: Any = None, *, requested_by: str = "") -> Any:
    """Validate model- or client-supplied arguments against the tool's signature, then call it.

    ``requested_by`` names who is asking; it is passed only to gated tools (it labels the approval
    request) and is never accepted from ``args``.
    """
    from .toolschema import validate
    t = get(name)
    if t is None:
        raise KeyError(f"unknown tool {name!r}")
    clean = validate(t, args)
    if requested_by and t.outward:
        return t.func(**clean, requested_by=requested_by)
    return t.func(**clean)
