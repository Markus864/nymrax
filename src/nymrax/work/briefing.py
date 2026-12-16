"""The morning briefing as a LangGraph graph, delivered to Slack (and every notify sink).

Graph::

    START -> gather -> write -> deliver -> END

* ``gather`` calls read-only tools in parallel: calendar, unread email, tasks,
  weather, news headlines, pending approvals, failed jobs and model spend.
  A source that is not connected is skipped and listed, never invented.
* ``write`` asks the model for a short brief grounded ONLY in what was gathered.
  If the model is down, the brief falls back to the raw facts (``facts_only``),
  so the owner still gets it.
* ``deliver`` posts it through ``notify`` (Slack ``notify_channel``, the vault
  log, Telegram ...) and saves it to ``20-Output/executive/``.

Also provides ``morning_digest()``: the fact-only digest (approvals waiting,
failed jobs, spend) with no model call at all.
"""
from __future__ import annotations

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypedDict

from .. import config, models, notify, tools
from ..memory import vault

log = logging.getLogger(__name__)

# section -> (tool name, kwargs)
SOURCES: dict[str, tuple[str, dict[str, Any]]] = {
    "Calendar today": ("calendar_list", {"days": 1}),
    "Unread email": ("gmail_search", {"query": "is:unread in:inbox newer_than:1d", "max_results": 8}),
    "Tasks": ("tasks_list", {}),
    "Weather": ("weather", {"days": 1}),
    "News": ("news", {}),
}

# Words that mean a line is about a source. When that source returned nothing (not connected, turned
# off, or it failed), lines and sections about it are removed from the brief, so the model cannot fill
# the gap with "no emails need you" or a made-up forecast.
TOPICS: dict[str, str] = {
    "Calendar today": r"calendar|meetings?|appointments?|agenda",
    "Unread email": r"e-?mails?|inbox|unread|messages? to answer",
    "Tasks": r"to-?dos?|tasks?",
    "Weather": r"weather|forecast|rain|snow|temperature|sunny|cloudy|wind",
    "News": r"news|headlines?",
}
# A line about these is about the owner's own system (approvals, failed jobs, spend): never removed.
_HOUSE = re.compile(r"approv|fail|job|spend|spent|cap\b|budget", re.I)
_HEADING = re.compile(r"^\s*(#{1,6}\s+.*|\*\*[^*]+\*\*:?\s*|__[^_]+__:?\s*)$")


class BriefState(TypedDict, total=False):
    facts: dict[str, str]
    skipped: list[str]
    brief: str
    delivered: bool
    facts_only: bool


def _call(name: str, kwargs: dict[str, Any]) -> str:
    t = tools.get(name)
    if t is None:
        raise LookupError(f"{name} is not installed")
    from ..router.core import _enabled_tools
    if t not in _enabled_tools():
        raise LookupError(f"{name} is not turned on")
    return tools.render(t.func(**kwargs))[:2500]


def _house_facts() -> dict[str, str]:
    from ..approvals import queue as approvals
    from . import queue
    out: dict[str, str] = {}
    pending = approvals.list_pending()
    out["Waiting for your approval"] = ("\n".join(f"- {r.queue_id}: {r.summary}" for r in pending[:10])
                                        or "Nothing.")
    day_ago = time.time() - 86400
    failed = [i for i in queue.list_items(limit=500)
              if i.get("error") and (i.get("finished_at") or 0) > day_ago]
    out["Jobs that failed in the last day"] = ("\n".join(f"- {i['title']}: {(i.get('error') or '')[:120]}"
                                                         for i in failed) or "None.")
    try:
        from ..cost import guard
        st = guard.status()
        out["Model spend today so far"] = f"${st['total_usd']} of ${st['cap_usd'] or 'no'} cap"
    except Exception:  # noqa: BLE001
        pass
    return {k: v for k, v in out.items() if v}


def gather(state: BriefState) -> dict[str, Any]:
    from ..router.core import _ensure_loaded
    _ensure_loaded()  # import the enabled integrations so their tools are registered
    wanted = config.load().get("briefing.sources") or list(SOURCES)
    facts, skipped = {}, []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {sec: pool.submit(_call, *SOURCES[sec]) for sec in wanted if sec in SOURCES}
        for sec, fut in futs.items():
            try:
                facts[sec] = fut.result(timeout=60)
            except Exception as exc:  # noqa: BLE001 - a missing source is listed, not fatal
                skipped.append(f"{sec} ({exc})"[:120])
    facts.update(_house_facts())
    return {"facts": facts, "skipped": skipped}


def _facts_text(facts: dict[str, str]) -> str:
    return "\n\n".join(f"## {k}\n{v}" for k, v in facts.items())


def missing_sources(facts: dict[str, str]) -> list[str]:
    """Brief sources that returned no data this time (not connected, turned off, or failed)."""
    return [sec for sec in SOURCES if not (facts.get(sec) or "").strip()]


def drop_missing(brief: str, missing: list[str]) -> str:
    """Remove every line, and every section under a heading, that talks about a source with no data."""
    pats = [TOPICS[sec] for sec in missing if sec in TOPICS]
    if not pats:
        return brief
    about = re.compile(r"\b(?:%s)\b" % "|".join(pats), re.I)
    out: list[str] = []
    skipping = house = False
    for line in brief.splitlines():
        if _HEADING.match(line):
            house = bool(_HOUSE.search(line))
            skipping = bool(about.search(line)) and not house
            if skipping:
                continue
        elif skipping:
            continue
        elif not house and about.search(line) and not _HOUSE.search(line):
            continue
        out.append(line)
    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    # a heading left with nothing under it: the next non-blank line is another heading, or there is none
    lines = text.splitlines()
    kept = []
    for i, ln in enumerate(lines):
        if _HEADING.match(ln):
            nxt = next((x for x in lines[i + 1:] if x.strip()), None)
            if nxt is None or (_HEADING.match(nxt) and not ln.lstrip().startswith("# ")):
                continue
        kept.append(ln)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()


def write(state: BriefState) -> dict[str, Any]:
    facts = state.get("facts") or {}
    missing = missing_sources(facts)
    have = [sec for sec in facts if sec not in missing]
    profile = vault.profile_text()
    rule = ""
    if missing:
        rule = ("These sources are NOT connected and returned nothing: " + ", ".join(missing) + ". Do not mention "
                "them at all, not even to say there is nothing or that nothing needs attention. ")
    prompt = (
        "Write my morning briefing from ONLY the facts below. Start with the one or two things that matter most "
        "today, then a short section for each of these, in this order, only if it has something in it: "
        + ", ".join(have) + ". " + rule + "Short sections, plain sentences, no filler. Never add facts.\n\n"
        + _facts_text(facts))
    try:
        brief = models.chat(prompt, system="You are the owner's chief of staff.\n" + (profile or ""),
                            purpose="crew", agent_id="executive.briefing", max_tokens=900)
        return {"brief": drop_missing(brief, missing), "facts_only": False}
    except Exception as exc:  # noqa: BLE001 - the brief must still go out
        log.warning("briefing model failed, sending facts only: %s", exc)
        return {"brief": "Morning briefing (facts only, the model was unavailable)\n\n" + _facts_text(facts),
                "facts_only": True}


def deliver(state: BriefState) -> dict[str, Any]:
    text = state.get("brief", "")
    if state.get("skipped"):
        text += "\n\n_Not included: " + "; ".join(state["skipped"]) + "_"
    vault.save_output("executive", time.strftime("Morning briefing %Y-%m-%d"), text)
    notify.notify(text)
    return {"brief": text, "delivered": True}


def build_graph() -> Any:
    from langgraph.graph import END, START, StateGraph
    g = StateGraph(BriefState)
    g.add_node("gather", gather)
    g.add_node("write", write)
    g.add_node("deliver", deliver)
    g.add_edge(START, "gather")
    g.add_edge("gather", "write")
    g.add_edge("write", "deliver")
    g.add_edge("deliver", END)
    return g.compile()


def morning_brief() -> dict[str, Any]:
    """Run the briefing graph once. Returns {ok, answer, facts_only, skipped}."""
    try:
        out = build_graph().invoke({})
    except ImportError:  # langgraph missing: same steps, in order
        st: dict[str, Any] = {}
        for step in (gather, write, deliver):
            st.update(step(st))  # type: ignore[arg-type]
        out = st
    return {"ok": bool(out.get("delivered")), "answer": out.get("brief", ""),
            "facts_only": out.get("facts_only", False), "skipped": out.get("skipped", [])}


def morning_digest() -> dict[str, Any]:
    """Fact-only digest: approvals waiting, failed jobs, spend. No model call."""
    text = "Daily digest\n\n" + _facts_text(_house_facts())
    notify.notify(text)
    return {"ok": True, "answer": text}


__all__ = ["morning_brief", "morning_digest", "build_graph", "SOURCES", "drop_missing", "missing_sources"]
