"""LangGraph agent loop with native tool calling and checkpointed sessions.

Graph::

    START -> fast_path --end--> END
                 |
                 v
             call_llm --no tool calls--> END
                 |   ^
       tool calls|   | (until max_rounds)
                 v   |
           dispatch_tools --max_rounds--> END

* ``fast_path`` answers trivial messages (time, greetings, thanks) without a model.
* ``call_llm`` sends the conversation to the owner's chat model with the
  registry tools bound through LangChain (``bind_tools``). Hybrid-RAG vault
  notes and remembered preferences go into the system prompt.
* ``dispatch_tools`` validates and runs each tool call. Unknown tools, bad
  arguments and tool errors come back as corrective ``ToolMessage``s, so the
  model can fix its call next round instead of the loop crashing. Outward
  tools only ever file approval requests.
* Weak local models sometimes write the tool call as JSON in the reply text
  instead of using the API; those are recovered ("salvaged") into real calls.

State is checkpointed with ``SqliteSaver`` in ``<data_dir>/planner.db`` under a
thread per session, so a conversation survives restarts.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from typing import Annotated, Any, Optional, TypedDict

from .. import config, tools
from ..memory import vault
from ..models.providers import CATALOG, ModelError, resolve
from ..toolschema import validate
from .fast_path import fast_path

log = logging.getLogger(__name__)

try:
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, START, StateGraph
    from langgraph.graph.message import add_messages
    LANGGRAPH_AVAILABLE = True
except Exception as _exc:  # noqa: BLE001
    LANGGRAPH_AVAILABLE = False
    log.warning("langgraph/langchain-core not available: %s", _exc)

    def add_messages(a, b):  # type: ignore[no-redef]
        return (a or []) + (b or [])

TRUSTED_TIERS = {"owner", "default"}
HISTORY_KEEP = 24  # messages sent to the model per round (the checkpoint keeps everything)


def _last(a: Any, b: Any) -> Any:
    return b


def _turn_log(a: Any, b: Any) -> list:
    """Tool calls of the current turn: None (sent at the start of each turn) resets it."""
    return [] if b is None else list(a or []) + list(b)


class PlannerState(TypedDict, total=False):
    messages: Annotated[list, add_messages]
    surface: Annotated[str, _last]
    site_tier: Annotated[str, _last]
    rounds_taken: Annotated[int, _last]
    max_rounds: Annotated[int, _last]
    tool_call_log: Annotated[list, _turn_log]
    next_action: Annotated[str, _last]
    final: Annotated[str, _last]
    fast_path_fired: Annotated[bool, _last]


# --------------------------------------------------------------------------
# chat model: the owner's provider as a LangChain chat model
# --------------------------------------------------------------------------

def chat_model(purpose: str = "main") -> Any:
    provider, model, base_url = resolve(purpose)
    s = config.load()
    temp = float(s.get("model.planner_temperature", 0.0))
    max_tokens = int(s.get("model.max_tokens", 1500))
    info = CATALOG[provider]
    key = config.secret(info.env_key) if info.env_key else ""
    if provider == "ollama":
        from langchain_ollama import ChatOllama
        # never set format="json" with bind_tools: the model then writes calls into the text
        return ChatOllama(model=model, base_url=base_url, temperature=temp,
                          num_ctx=int(s.get("model.num_ctx", 16384)), num_predict=max_tokens,
                          repeat_penalty=1.1)
    if not key and provider != "openai_compatible":
        raise ModelError(f"{info.env_key} is not set. Run `nymrax setup` or add it to ~/.nymrax/.env")
    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(model=model, api_key=key, temperature=temp, max_tokens=max_tokens)
    if provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI
        return ChatGoogleGenerativeAI(model=model, google_api_key=key, temperature=temp,
                                      max_output_tokens=max_tokens)
    if provider in {"openai", "openrouter", "openai_compatible"}:
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(model=model, api_key=key or "not-needed", base_url=base_url,
                          temperature=temp, max_tokens=max_tokens)
    raise ModelError(f"the planner does not support provider '{provider}'")


# --------------------------------------------------------------------------
# tools and prompt
# --------------------------------------------------------------------------

def planner_tools(site_tier: str) -> list[tools.Tool]:
    """Tools the model may call. Untrusted surfaces only get read tools."""
    from ..router.core import _enabled_tools  # the owner's enabled integrations
    enabled = _enabled_tools()
    picked = [t for t in tools.all_tools() if t.model_callable and t in enabled]
    if site_tier not in TRUSTED_TIERS:
        picked = [t for t in picked if tools.is_read_only(t)]
    return picked


def _system_prompt(text: str, tool_list: list[tools.Tool], surface: str) -> str:
    s = config.load()
    profile = vault.profile_text() or "(The owner has not written their profile yet.)"
    parts = [
        f"You are {s.get('assistant_name', 'Nymrax')}, the owner's personal AI. Be direct, warm and brief.",
        f"Local time: {time.strftime('%A %Y-%m-%d %H:%M')}. You are answering on: {surface}.",
        "Use a tool whenever one can answer; never invent facts, numbers or tool results.",
        "Call tools through the tool-calling interface, one or several per turn. When you have what you need, "
        "answer in your own words.",
        "Outward actions (posting, sending, spending, deleting) only create an approval request; tell the owner "
        "the request id and that it waits for their approval.",
        "Bigger jobs can go to a department: tell the owner to say '<department>: <goal>'. Departments: "
        + ", ".join(_department_names()),
        f"Available tools: {', '.join(t.name for t in tool_list) or 'none'}",
        f"\n## The owner and house rules\n{profile}",
    ]
    try:
        from ..memory import preferences
        prefs = preferences.as_prompt_lines(preferences.recent_relevant(text, k=6))
        if prefs:
            parts.append(f"\n## Things the owner told you to remember\n{prefs}")
    except Exception:  # noqa: BLE001 - optional layer
        pass
    try:
        from ..memory import conversation
        recall = conversation.build_recall_block_bounded(text)
        if recall:
            parts.append(f"\n## Recent conversations with the owner\n{recall}")
    except Exception:  # noqa: BLE001
        pass
    notes = ""
    try:
        from ..memory import neural
        notes = neural.context_for(text)
    except Exception:  # noqa: BLE001
        notes = ""
    notes = notes or vault.context_for(text)
    if notes:
        parts.append(f"\n## Possibly relevant notes from the owner's vault\n{notes}")
    return "\n".join(parts)


def _department_names() -> list[str]:
    from ..departments import all_departments
    return list(all_departments())


# Inline tool calls some local models emit as text: {"name": "x", "arguments": {...}}
_INLINE = re.compile(r'\{\s*"(?:name|tool)"\s*:\s*"([a-zA-Z0-9_]+)"\s*,\s*"(?:arguments|args|parameters)"\s*:\s*(\{.*?\})\s*\}',
                     re.S)


def salvage_tool_calls(content: str, known: set[str]) -> list[dict[str, Any]]:
    calls = []
    for m in _INLINE.finditer(content or ""):
        if m.group(1) not in known:
            continue
        try:
            args = json.loads(m.group(2))
        except json.JSONDecodeError:
            continue
        calls.append({"name": m.group(1), "args": args, "id": f"salvaged_{uuid.uuid4().hex[:8]}",
                      "type": "tool_call"})
    return calls


def _text(content: Any) -> str:
    if isinstance(content, list):
        return " ".join(str(b.get("text", "")) if isinstance(b, dict) else str(b) for b in content).strip()
    return str(content or "").strip()


# --------------------------------------------------------------------------
# nodes
# --------------------------------------------------------------------------

_MODEL_OVERRIDE: dict[str, Any] = {}  # tests inject a fake chat model here


def _fast_path_node(state: PlannerState) -> dict[str, Any]:
    msgs = state.get("messages") or []
    last = msgs[-1] if msgs else None
    reply = fast_path(_text(getattr(last, "content", ""))) if last is not None else None
    if reply:
        return {"final": reply, "messages": [AIMessage(content=reply)], "next_action": "end",
                "fast_path_fired": True}
    return {"next_action": "call_llm", "fast_path_fired": False, "rounds_taken": 0}


def _call_llm_node(state: PlannerState) -> dict[str, Any]:
    tool_list = planner_tools(state.get("site_tier", "default"))
    msgs = state.get("messages") or []
    question = next((_text(m.content) for m in reversed(msgs) if isinstance(m, HumanMessage)), "")
    model = _MODEL_OVERRIDE.get("model") or chat_model()
    from ..langchain_tools import toolset
    bound = model.bind_tools(toolset(tool_list)) if tool_list else model
    window = msgs[-HISTORY_KEEP:]
    while window and isinstance(window[0], ToolMessage):  # never start on an orphaned tool result
        window = window[1:]
    ai: AIMessage = bound.invoke([SystemMessage(content=_system_prompt(question, tool_list,
                                                                        state.get("surface", "cli"))), *window])
    calls = list(getattr(ai, "tool_calls", None) or [])
    if not calls:
        calls = salvage_tool_calls(_text(ai.content), {t.name for t in tool_list})
        if calls:
            ai = AIMessage(content="", tool_calls=calls)
    if calls:
        return {"messages": [ai], "next_action": "dispatch_tools"}
    return {"messages": [ai], "final": _text(ai.content), "next_action": "end"}


def _dispatch_tools_node(state: PlannerState) -> dict[str, Any]:
    allowed = {t.name: t for t in planner_tools(state.get("site_tier", "default"))}
    ai = state["messages"][-1]
    out_msgs, log_rows = [], []
    for tc in getattr(ai, "tool_calls", None) or []:
        name, args, tc_id = tc.get("name", ""), tc.get("args") or {}, tc.get("id") or ""
        t = allowed.get(name)
        if t is None:
            content, ok = f"REFUSED: unknown or unavailable tool {name!r}. Pick one from the tool list.", False
        else:
            try:
                content, ok = tools.render(t.func(**validate(t, args)))[:3000], True
            except ValueError as exc:
                content, ok = f"REFUSED: {exc}", False
            except Exception as exc:  # noqa: BLE001 - errors are information for the model
                content, ok = f"tool error: {type(exc).__name__}: {exc}"[:1000], False
        out_msgs.append(ToolMessage(content=content, tool_call_id=tc_id, name=name))
        log_rows.append({"name": name, "args": args, "ok": ok, "result_preview": content[:240]})
    rounds = int(state.get("rounds_taken", 0)) + 1
    update: dict[str, Any] = {"messages": out_msgs, "tool_call_log": log_rows, "rounds_taken": rounds,
                              "next_action": "call_llm"}
    if rounds >= int(state.get("max_rounds", 4)):
        update["next_action"] = "end"
        update["final"] = "\n\n".join(m.content for m in out_msgs if m.content)
    return update


def _route(state: PlannerState) -> str:
    return state.get("next_action", "end")


# --------------------------------------------------------------------------
# graph
# --------------------------------------------------------------------------

_GRAPH: Any = None
_LOCK = threading.Lock()


def build_graph(checkpointer: Any = None) -> Any:
    g = StateGraph(PlannerState)
    g.add_node("fast_path", _fast_path_node)
    g.add_node("call_llm", _call_llm_node)
    g.add_node("dispatch_tools", _dispatch_tools_node)
    g.add_edge(START, "fast_path")
    g.add_conditional_edges("fast_path", _route, {"end": END, "call_llm": "call_llm"})
    g.add_conditional_edges("call_llm", _route, {"end": END, "dispatch_tools": "dispatch_tools"})
    g.add_conditional_edges("dispatch_tools", _route, {"end": END, "call_llm": "call_llm"})
    return g.compile(checkpointer=checkpointer)


def _graph() -> Any:
    global _GRAPH
    with _LOCK:
        if _GRAPH is None:
            db = config.load().data_dir / "planner.db"
            db.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(db), check_same_thread=False)
            _GRAPH = build_graph(SqliteSaver(conn))
        return _GRAPH


def reset() -> None:
    """Drop the cached graph (tests, or after the data folder changes)."""
    global _GRAPH
    with _LOCK:
        _GRAPH = None


def run(text: str, *, surface: str = "cli", session: str = "", site_tier: str = "default",
        max_rounds: Optional[int] = None) -> dict[str, Any]:
    """Run one turn. Returns {ok, answer, route, tool_calls, rounds, fast_path}."""
    if not LANGGRAPH_AVAILABLE:
        return {"ok": False, "answer": "The planner needs langgraph and langchain-core installed.",
                "route": "planner", "error": True}
    rounds = int(max_rounds or config.load().get("planner.max_rounds", 4))
    thread = session or f"{surface}:{uuid.uuid4().hex}"
    try:
        out = _graph().invoke(
            {"messages": [HumanMessage(content=text)], "surface": surface, "site_tier": site_tier,
             "max_rounds": rounds, "rounds_taken": 0, "next_action": "", "final": "",
             "tool_call_log": None, "fast_path_fired": False},
            config={"configurable": {"thread_id": thread}},
        )
    except ModelError as exc:
        return {"ok": False, "answer": f"I couldn't reach the model: {exc}", "route": "planner", "error": True}
    except Exception as exc:  # noqa: BLE001
        log.exception("planner failed")
        return {"ok": False, "answer": f"The planner failed: {type(exc).__name__}: {exc}", "route": "planner",
                "error": True}
    turn_calls = list(out.get("tool_call_log") or [])
    return {"ok": bool(out.get("final")), "answer": out.get("final", ""),
            "route": "fast_path" if out.get("fast_path_fired") else ("planner+tools" if turn_calls else "planner"),
            "tool_calls": turn_calls, "rounds": out.get("rounds_taken", 0), "thread": thread}


def record_turn(session: str, text: str, answer: str) -> None:
    """Add a turn answered elsewhere (a direct tool, a department) to the session's history."""
    if not (LANGGRAPH_AVAILABLE and session and answer):
        return
    try:
        _graph().update_state({"configurable": {"thread_id": session}},
                              {"messages": [HumanMessage(content=text), AIMessage(content=answer[:4000])]},
                              as_node="call_llm")
    except Exception:  # noqa: BLE001 - history is best effort
        log.debug("could not record turn", exc_info=True)


__all__ = ["run", "record_turn", "build_graph", "chat_model", "salvage_tool_calls", "planner_tools", "reset",
           "LANGGRAPH_AVAILABLE"]
