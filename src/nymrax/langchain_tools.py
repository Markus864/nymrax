"""LangChain bridge: every Nymrax tool as a ``langchain_core`` ``StructuredTool``.

The planner (``nymrax.planner``) binds these to the chat model with
``bind_tools``, and any LangChain or LangGraph agent you write can use them too.
Each wrapper validates the arguments against the tool's signature and calls the
real function, so outward tools still only file approval requests.

If ``langchain-core`` is missing, ``to_langchain_tool`` returns None and
``LANGCHAIN_AVAILABLE`` is False, so importing this module never fails.
"""
from __future__ import annotations

import logging
from typing import Any, Iterable, Optional

from . import tools
from .toolschema import pydantic_model, validate

log = logging.getLogger(__name__)

try:
    from langchain_core.tools import StructuredTool
    LANGCHAIN_AVAILABLE = True
except Exception as _exc:  # noqa: BLE001
    StructuredTool = None  # type: ignore[assignment,misc]
    LANGCHAIN_AVAILABLE = False
    log.info("langchain-core not installed (%s); the LangChain bridge is off", _exc)


def to_langchain_tool(t: tools.Tool) -> Optional[Any]:
    if not LANGCHAIN_AVAILABLE:
        return None

    def _run(**kwargs: Any) -> str:
        return tools.render(t.func(**validate(t, kwargs)))[:6000]

    desc = t.description + (" (files an approval request; nothing happens until the owner approves)"
                            if t.outward else "")
    return StructuredTool.from_function(func=_run, name=t.name, description=desc[:1000],
                                        args_schema=pydantic_model(t))


def toolset(only: Optional[Iterable[tools.Tool]] = None) -> list[Any]:
    """LangChain tools for every model-callable registry tool (or the ones given)."""
    picked = list(only) if only is not None else [t for t in tools.all_tools() if t.model_callable]
    return [lt for lt in (to_langchain_tool(t) for t in picked) if lt is not None]


__all__ = ["LANGCHAIN_AVAILABLE", "to_langchain_tool", "toolset"]
