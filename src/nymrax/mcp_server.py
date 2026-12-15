"""Nymrax as an MCP server (stdio), so Claude Desktop, Claude Code, Cursor and any
other MCP client can use your assistant.

Run it with ``python -m nymrax.mcp_server`` (or ``nymrax mcp``). Needs the extra:
``pip install "nymrax[mcp]"``. The SDK is imported lazily; every handler in this
file works without it, which is how the tests exercise them.

What is exposed
---------------
* ``ask_nymrax(text)``           - the router, same as typing to the assistant
* ``list_approvals()``           - what is waiting for the owner
* ``vault_search(query)``, ``vault_read(path)`` - your notes (read-only, inside the vault)
* ``run_department(dept, goal)`` - hand a bigger job to a department
* every registered tool that is NOT gated, under its own name
* every gated tool as ``request_<name>``: calling it only FILES an approval request.
  Approvals cannot be decided over MCP (the ``mcp`` surface is not trusted for that);
  the owner approves in the dashboard, Slack or the terminal.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import sys
from typing import Any, Callable

from . import config, tools
from .approvals import queue
from .integrations import base as integrations
from .memory import vault

log = logging.getLogger("nymrax.mcp")

SURFACE = "mcp"
_CORE = {"ask_nymrax", "list_approvals", "vault_search", "vault_read", "run_department"}


# ---------------------------------------------------------------- handlers (SDK-free)
def ask_nymrax(text: str) -> str:
    from .router import core

    return str(core.handle(text, surface=SURFACE).get("answer", ""))


def list_approvals() -> str:
    pending = queue.list_pending()
    if not pending:
        return "Nothing is waiting for approval."
    return "\n".join(f"{r.queue_id} [{r.action_kind}] {r.summary} (requested by {r.requested_by})" for r in pending)


def vault_search(query: str) -> str:
    hits = vault.search(query, limit=5, max_chars=800)
    if not hits:
        return "No matching notes."
    return "\n\n".join(f"### {h['path']}\n{h['text']}" for h in hits)


def vault_read(path: str) -> str:
    """Read one note. Paths are relative to the vault and may not leave it."""
    root = vault.root().resolve()
    target = (root / path).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return "Refused: that path is outside the vault."
    if target.suffix.lower() not in {".md", ".txt"} or not target.is_file():
        return "No such note (only .md and .txt files inside the vault can be read)."
    return target.read_text(encoding="utf-8-sig")[:20000]


def run_department(dept: str, goal: str) -> str:
    from .departments import run_department as run

    res = run(dept, goal, requested_by="mcp")
    text = res.get("answer") or res.get("error", "")
    if res.get("queue_id"):
        text += f"\n\n(Filed for approval: {res['queue_id']})"
    if res.get("saved_to"):
        text += f"\n\n(Saved to {res['saved_to']})"
    return text


_CORE_SPECS: list[dict[str, Any]] = [
    {"name": "ask_nymrax", "description": "Ask the assistant anything, exactly as if typing to it.",
     "func": ask_nymrax, "properties": {"text": {"type": "string"}}, "required": ["text"]},
    {"name": "list_approvals", "description": "List requests waiting for the owner's approval.",
     "func": list_approvals, "properties": {}, "required": []},
    {"name": "vault_search", "description": "Search the owner's notes (the vault) by keywords.",
     "func": vault_search, "properties": {"query": {"type": "string"}}, "required": ["query"]},
    {"name": "vault_read", "description": "Read one note from the vault by relative path.",
     "func": vault_read, "properties": {"path": {"type": "string"}}, "required": ["path"]},
    {"name": "run_department",
     "description": "Give a goal to a department (marketing, sales, rnd, ...). Its permission tier is enforced.",
     "func": run_department, "properties": {"dept": {"type": "string"}, "goal": {"type": "string"}},
     "required": ["dept", "goal"]},
]

_JSON_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean", dict: "object", list: "array"}


def _schema_for(func: Callable[..., Any]) -> tuple[dict[str, Any], list[str]]:
    props: dict[str, Any] = {}
    required: list[str] = []
    for name, p in inspect.signature(func).parameters.items():
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD) or name == "requested_by":
            continue
        ann = p.annotation
        if isinstance(ann, str):
            ann = {"str": str, "int": int, "float": float, "bool": bool}.get(ann.split("|")[0].strip(), str)
        props[name] = {"type": _JSON_TYPES.get(ann, "string")}
        if p.default is inspect.Parameter.empty:
            required.append(name)
    return props, required


def _registry_tools() -> list[tools.Tool]:
    integrations.load_enabled()  # importing registers the tools
    s = config.load()
    return [t for t in tools.all_tools()
            if t.name not in _CORE and t.model_callable and (t.integration == "core" or s.demo or s.integration_enabled(t.integration))]


def tool_specs() -> list[dict[str, Any]]:
    """Every MCP tool: core ones, plain registered tools, and ``request_*`` for gated tools."""
    specs: list[dict[str, Any]] = [
        {"name": c["name"], "description": c["description"],
         "inputSchema": {"type": "object", "properties": c["properties"], "required": c["required"]}}
        for c in _CORE_SPECS]
    for t in _registry_tools():
        props, required = _schema_for(t.func)
        if t.outward:
            specs.append({"name": f"request_{t.name}",
                          "description": f"REQUEST (files an approval, does nothing until the owner approves): {t.description}",
                          "inputSchema": {"type": "object", "properties": props, "required": required}})
        else:
            specs.append({"name": t.name, "description": t.description,
                          "inputSchema": {"type": "object", "properties": props, "required": required}})
    return specs


def call(name: str, arguments: dict[str, Any] | None) -> str:
    """Run one MCP tool call and return text. Never raises."""
    arguments = dict(arguments or {})
    try:
        for c in _CORE_SPECS:
            if c["name"] == name:
                return str(c["func"](**arguments))
        base = name.removeprefix("request_")
        t = next((x for x in _registry_tools() if x.name == base), None)
        if t is None or (name.startswith("request_") != t.outward):
            return f"error: unknown tool '{name}'"
        arguments.pop("requested_by", None)
        result = t(**arguments, requested_by="mcp") if t.outward else t(**arguments)
        if isinstance(result, str):
            return result
        if isinstance(result, dict) and result.get("status") == "pending_approval":
            return (f"Filed for the owner's approval ({result['queue_id']}): {result.get('summary', '')}. "
                    "Nothing has been done yet.")
        if isinstance(result, dict) and result.get("status") == "held":
            return "The reviewer held this and it was not queued."
        return json.dumps(result, indent=2, default=str)[:8000]
    except Exception as exc:
        return f"error: {exc.__class__.__name__}: {exc}"


# ---------------------------------------------------------------- the server
def build_server() -> Any:
    try:
        from mcp.server import Server
        from mcp.types import TextContent, Tool
    except ImportError as exc:
        raise SystemExit('The MCP SDK is not installed. Run: pip install "nymrax[mcp]"') from exc

    server = Server("nymrax")

    @server.list_tools()
    async def _list() -> list[Any]:
        return [Tool(name=s["name"], description=s["description"], inputSchema=s["inputSchema"]) for s in tool_specs()]

    @server.call_tool()
    async def _call(name: str, arguments: dict[str, Any]) -> list[Any]:
        log.info("call %s", name)
        text = await asyncio.to_thread(call, name, arguments)
        return [TextContent(type="text", text=text)]

    return server


async def _run() -> None:
    from mcp.server.stdio import stdio_server

    server = build_server()
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main() -> None:
    # stdout belongs to the protocol; log to stderr only.
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="[nymrax.mcp %(levelname)s] %(message)s")
    asyncio.run(_run())


if __name__ == "__main__":
    main()
