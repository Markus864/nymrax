"""Argument schemas for tools, built from the function signature.

One pydantic model per tool, used everywhere a model or a client calls a tool:
the CrewAI bridge, the LangChain bridge, the LangGraph planner and the MCP
server. Model-supplied arguments are validated against it before the function
runs, so a wrong type (a dict where a camera name belongs, a string where a list
belongs) is refused instead of reaching the integration.
"""
from __future__ import annotations

import inspect
import typing
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError, create_model


def _unwrap(func: Any) -> Any:
    while hasattr(func, "__wrapped__"):
        func = func.__wrapped__
    return func


@lru_cache(maxsize=None)
def _model_for(func: Any, name: str) -> type[BaseModel]:
    real = _unwrap(func)
    try:
        hints = typing.get_type_hints(real)
    except Exception:  # noqa: BLE001
        hints = {}
    fields: dict[str, Any] = {}
    for pname, p in inspect.signature(real).parameters.items():
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD) or pname.startswith("_"):
            continue
        ann = hints.get(pname, Any)
        default = ... if p.default is inspect.Parameter.empty else p.default
        fields[pname] = (ann, default)
    model = create_model(f"{name.title().replace('_', '')}Args",
                         __config__=ConfigDict(extra="forbid", arbitrary_types_allowed=True), **fields)
    return model


def pydantic_model(t: Any) -> type[BaseModel]:
    """The argument model for a registry Tool."""
    return _model_for(t.func, t.name)


def json_schema(t: Any) -> dict[str, Any]:
    schema = pydantic_model(t).model_json_schema()
    schema.pop("title", None)
    schema.setdefault("properties", {})
    schema["additionalProperties"] = False
    return schema


def validate(t: Any, args: Any) -> dict[str, Any]:
    """Return clean arguments or raise ValueError with a short, model-readable reason."""
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ValueError(f"arguments for {t.name} must be an object, got {type(args).__name__}")
    try:
        return pydantic_model(t)(**args).model_dump(exclude_unset=True)
    except ValidationError as exc:
        parts = [f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()[:5]]
        raise ValueError(f"bad arguments for {t.name}: " + "; ".join(parts)) from None


__all__ = ["pydantic_model", "json_schema", "validate"]
