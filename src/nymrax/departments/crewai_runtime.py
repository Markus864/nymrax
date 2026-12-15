"""CrewAI runtime: every department is a real ``crewai`` crew.

Each department is a team of ``crewai.Agent`` specialists that run as a
sequential pipeline (``Process.sequential``): each role owns one ``Task``,
reads the earlier tasks as context, and the last role writes the result.
Cross-department questions can go to a hierarchical Chief of Staff
(``Process.hierarchical``) that delegates to the department leads.

Sequential is the default on purpose: a fixed pipeline is far more reliable
on local models than letting a manager decide who talks next.

Tools come from Nymrax's own registry, bridged into ``crewai.tools.BaseTool``.
The department's tier decides which tools a crew gets, so the tier is enforced
by what the crew can physically call, not by prompt text:

* ``readonly`` - read tools only.
* ``propose``  - read tools only; the result becomes an approval request.
* ``execute``  - read tools, safe write tools (drafts, notes, tasks) and the
  outward tools. Outward tools are wrapped by ``@requires_approval``, so a crew
  calling one only files a request the owner must approve.
"""
from __future__ import annotations

import errno
import fnmatch
import logging
import os
import random
import re
import socket
import time
import urllib.error
from typing import Any, Callable, Optional

# crewai asks an interactive "view traces?" question on first kickoff, which would
# hang a headless server. Turn tracing and telemetry off BEFORE importing it.
os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")
os.environ.setdefault("OTEL_SDK_DISABLED", "true")
os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")

try:  # pragma: no cover - exercised when crewai is installed (it is a core dependency)
    from crewai import LLM, Agent, Crew, Process, Task
    from crewai.tools import BaseTool
    CREWAI_AVAILABLE = True
except Exception as _exc:  # noqa: BLE001
    LLM = Agent = Crew = Process = Task = BaseTool = None  # type: ignore[assignment,misc]
    CREWAI_AVAILABLE = False
    logging.getLogger(__name__).warning("crewai import failed: %s", _exc)

from .. import config, tools
from ..models.providers import CATALOG, ModelError, resolve

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------
# transient errors: retry these, never turn them into proposals
# --------------------------------------------------------------------------

_TRANSIENT_HTTP = {408, 409, 425, 429, 500, 502, 503, 504}
_TRANSIENT_ERRNOS = {errno.ECONNABORTED, errno.ECONNREFUSED, errno.ECONNRESET, errno.EHOSTUNREACH,
                     errno.ENETDOWN, errno.ENETUNREACH, errno.ETIMEDOUT}
_TRANSIENT_NAMES = {"APIConnectionError", "APITimeoutError", "ConnectError", "ConnectTimeout",
                    "InternalServerError", "RateLimitError", "ReadTimeout", "ServiceUnavailableError",
                    "Timeout", "TimeoutException", "RemoteProtocolError"}


def is_transient(exc: BaseException) -> bool:
    if isinstance(exc, (ConnectionError, TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in _TRANSIENT_HTTP
    if isinstance(exc, urllib.error.URLError):
        return True
    if isinstance(exc, OSError) and getattr(exc, "errno", None) in _TRANSIENT_ERRNOS:
        return True
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    if status in _TRANSIENT_HTTP:
        return True
    if type(exc).__name__ in _TRANSIENT_NAMES:
        return True
    msg = str(exc).lower()
    return any(s in msg for s in ("connection refused", "connection reset", "timed out", "temporarily unavailable",
                                  "service unavailable", "too many requests", "bad gateway", "gateway timeout"))


# --------------------------------------------------------------------------
# LLM factory: the owner's chosen provider, as a crewai LLM
# --------------------------------------------------------------------------

_LLM_CACHE: dict[str, Any] = {}

# crewai model prefixes for each Nymrax provider
_PREFIX = {"ollama": "ollama", "anthropic": "anthropic", "openai": "openai", "gemini": "gemini",
           "openrouter": "openai", "openai_compatible": "openai"}


def crew_llm(purpose: str = "crew", *, temperature: Optional[float] = None, timeout: int = 150) -> Any:
    """Return a cached ``crewai.LLM`` for the configured crew model."""
    if not CREWAI_AVAILABLE:
        raise ModelError("crewai is not installed: pip install crewai")
    provider, model, base_url = resolve(purpose)
    if provider == "demo":
        raise ModelError("demo mode has no model")
    s = config.load()
    temp = float(s.get("model.crew_temperature", 0.1) if temperature is None else temperature)
    key = f"{provider}|{model}|{base_url}|{temp}|{timeout}"
    if key in _LLM_CACHE:
        return _LLM_CACHE[key]
    kwargs: dict[str, Any] = {"model": f"{_PREFIX[provider]}/{model}", "temperature": temp, "timeout": timeout}
    info = CATALOG[provider]
    if provider in {"ollama", "openrouter", "openai_compatible"}:
        kwargs["base_url"] = base_url
    if info.env_key:
        api_key = config.secret(info.env_key)
        if not api_key and provider != "openai_compatible":
            raise ModelError(f"{info.env_key} is not set. Run `nymrax setup` or add it to ~/.nymrax/.env")
        kwargs["api_key"] = api_key or "not-needed"
    _LLM_CACHE[key] = LLM(**kwargs)
    return _LLM_CACHE[key]


# --------------------------------------------------------------------------
# tool bridge: Nymrax registry -> crewai BaseTool
# --------------------------------------------------------------------------

def _args_model(t: tools.Tool) -> Any:
    from ..toolschema import pydantic_model
    return pydantic_model(t)


def to_crewai_tool(t: tools.Tool) -> Any:
    """Wrap one Nymrax tool as a crewai tool. Arguments are validated before the call."""
    if not CREWAI_AVAILABLE:
        raise ModelError("crewai is not installed")
    schema = _args_model(t)
    desc = t.description + (" (files an approval request; nothing happens until the owner approves)"
                            if t.outward else "")
    func = t.func

    class _Bridged(BaseTool):  # type: ignore[misc,valid-type]
        name: str = t.name
        description: str = desc
        args_schema: Any = schema

        def _run(self, **kwargs: Any) -> str:
            try:
                from ..toolschema import validate
                out = func(**validate(t, kwargs))
            except Exception as exc:  # noqa: BLE001  - a tool error is information for the agent
                return f"tool error: {type(exc).__name__}: {exc}"[:2000]
            return tools.render(out)[:6000]

    _Bridged.__name__ = f"Tool_{t.name}"
    return _Bridged()


def tools_for(tier: str, names: Optional[list[str]] = None) -> list[tools.Tool]:
    """Registry tools a crew with this tier may use, optionally limited to some names."""
    from ..router.core import _enabled_tools, _ensure_loaded
    _ensure_loaded()  # import the enabled integrations so their tools are registered
    enabled = _enabled_tools()
    picked = []
    for t in tools.all_tools():
        if not t.model_callable or t not in enabled:
            continue
        if names is not None and not any(_name_match(t, n) for n in names):
            continue
        if tier in {"readonly", "propose"} and not tools.is_read_only(t):
            continue
        picked.append(t)
    return picked


def _name_match(t: tools.Tool, pattern: str) -> bool:
    """Match a tool by name with shell wildcards (`calendar_*`, `*_stats`) or `integration:<name>`."""
    if pattern.startswith("integration:"):
        return t.integration == pattern.split(":", 1)[1]
    return fnmatch.fnmatchcase(t.name, pattern)


# --------------------------------------------------------------------------
# running crews
# --------------------------------------------------------------------------

def run_pipeline(*, agents: list[Any], task_specs: list[dict[str, Any]], dept: str,
                 on_step: Optional[Callable[[str, str], None]] = None,
                 max_attempts: int = 4) -> dict[str, Any]:
    """Run a sequential multi-agent crew. Each spec: {agent, description, expected_output?, context?}.

    Returns {ok, answer, seconds, tasks, transient?, error?}. Never raises.
    """
    if not CREWAI_AVAILABLE:
        return {"ok": False, "answer": "", "error": "crewai is not installed"}
    if not agents or not task_specs:
        return {"ok": False, "answer": "", "error": "empty crew"}
    last: Optional[BaseException] = None
    for attempt in range(1, max_attempts + 1):
        started = time.time()
        try:
            tasks: list[Any] = []
            for spec in task_specs:
                ai = int(spec.get("agent", 0))
                ai = ai if 0 <= ai < len(agents) else 0
                ctx = [tasks[i] for i in spec.get("context") or [] if 0 <= i < len(tasks)]
                kw: dict[str, Any] = {
                    "description": spec["description"],
                    "expected_output": spec.get("expected_output",
                                                "A concise, accurate result grounded only in your tool results "
                                                "and the earlier tasks. Never invent facts or numbers."),
                    "agent": agents[ai], "context": ctx or None,
                }
                if on_step:
                    role = getattr(agents[ai], "role", f"agent{ai}")
                    kw["callback"] = (lambda out, _r=role: on_step(_r, str(getattr(out, "raw", out))[:300]))
                tasks.append(Task(**kw))
            out = Crew(agents=agents, tasks=tasks, process=Process.sequential, verbose=False).kickoff()
            answer = str(getattr(out, "raw", out) or "").strip()
            return {"ok": bool(answer), "answer": answer, "seconds": round(time.time() - started, 1),
                    "tasks": len(tasks), "engine": "crewai"}
        except Exception as exc:  # noqa: BLE001
            last = exc
            if is_transient(exc) and attempt < max_attempts:
                delay = 2.0 * (2 ** (attempt - 1)) + random.uniform(0, 0.5)
                log.warning("%s crew: transient failure (attempt %d/%d), retrying in %.1fs: %s",
                            dept, attempt, max_attempts, delay, exc)
                time.sleep(delay)
                continue
            return {"ok": False, "answer": "", "transient": is_transient(exc), "engine": "crewai",
                    "error": f"{type(exc).__name__}: {exc}"[:300]}
    return {"ok": False, "answer": "", "transient": True, "engine": "crewai",
            "error": f"{type(last).__name__}: {last}"[:300] if last else "unknown"}


def ask_hierarchical(query: str, leads: list[Any]) -> dict[str, Any]:
    """Chief of Staff as a real ``Process.hierarchical`` crew over the department leads."""
    if not CREWAI_AVAILABLE:
        return {"ok": False, "answer": "", "error": "crewai is not installed"}
    if len(leads) < 2:
        return {"ok": False, "answer": "", "error": "need at least two department leads"}
    started = time.time()
    try:
        task = Task(description=query,
                    expected_output="A short report answering the owner. Delegate to the right department leads, "
                                    "use their tools, never invent numbers. Never ask the owner for details the "
                                    "tools already know (their location, accounts); finish the answer.")
        out = Crew(agents=leads, tasks=[task], process=Process.hierarchical,
                   manager_llm=crew_llm(), verbose=False).kickoff()
        answer = str(getattr(out, "raw", out) or "").strip()
        return {"ok": bool(answer), "answer": answer, "seconds": round(time.time() - started, 1),
                "engine": "crewai_hierarchical"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "answer": "", "engine": "crewai_hierarchical",
                "error": f"{type(exc).__name__}: {exc}"[:300]}


# Imperative requests are jobs, not questions: a read-only crew must not answer them.
TASK_VERBS = re.compile(
    r"\b(create|build|make|set\s?up|configure|deploy|install|schedule|automate|enable|disable|add|remove|delete|"
    r"update|change|rewrite|write|draft|post|send|email|text|notify|fix|edit|rename|restart|generate|publish)\b",
    re.I)


__all__ = ["CREWAI_AVAILABLE", "crew_llm", "to_crewai_tool", "tools_for", "run_pipeline",
           "ask_hierarchical", "is_transient", "TASK_VERBS"]
