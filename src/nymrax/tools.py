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

    @property
    def outward(self) -> bool:
        return is_gated(self.func)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self.func(*args, **kwargs)


_TOOLS: dict[str, Tool] = {}


def tool(name: str, description: str, *, integration: str = "core",
         triggers: tuple[str, ...] | list[str] = (),
         args_from_text: Optional[Callable[[str, re.Match[str]], dict[str, Any]]] = None,
         model_callable: bool = True,
         ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register a function as a tool. Put ``@tool`` ABOVE ``@requires_approval``."""
    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        _TOOLS[name] = Tool(
            name=name, description=description, func=func, integration=integration,
            triggers=[re.compile(t, re.I) for t in triggers], args_from_text=args_from_text,
            model_callable=model_callable,
        )
        return func
    return decorator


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
