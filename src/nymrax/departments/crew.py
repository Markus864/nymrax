"""Run a department on a goal as a CrewAI crew.

Every department is a ``crewai`` crew built from its team in ``registry.py``:

* Each team role is a ``crewai.Agent`` (role, goal, backstory = mission, the
  owner's profile and house rules, plus the department's learned voice).
* The working roles get the department's tools, bridged from the Nymrax
  registry and filtered by tier. The last role synthesises the final answer and
  gets no tools, so it cannot act on its own.
* The roles run as a sequential pipeline (``Process.sequential``): one ``Task``
  each, every task sees the earlier tasks as context. Transient model errors
  are retried with backoff.
* Relevant vault notes (hybrid RAG when the index is built) go into the first
  task, so the crew starts from what the owner already wrote down.

What happens to the result depends on the department's tier:

* execute  -> saved to the vault under ``20-Output/<dept>/`` (a draft, never published)
* propose  -> filed as an approval request for the owner
* readonly -> returned as a report

``ask_chief_of_staff`` answers questions that span departments with a
hierarchical crew (``Process.hierarchical``) over the department leads.

Demo mode (no model configured) runs the same team as plain prompts through
the demo provider, so the whole flow can be tried without installing a model.
"""
from __future__ import annotations

import time
from typing import Any

from .. import config, models
from ..approvals import queue
from ..memory import vault
from . import crewai_runtime as rt
from . import registry

TIER_RULES = {
    "execute": "You may produce finished drafts and use your draft tools. Outward actions (posting, sending, "
               "buying, deleting) only file a request the owner must approve.",
    "propose": "You only analyse and recommend. End with a clear RECOMMENDATION the owner can approve or reject.",
    "readonly": "You only read and report. Do not claim you took any action.",
}


def _notes_for(goal: str) -> str:
    try:
        from ..memory import neural  # hybrid RAG, when the index exists
        text = neural.context_for(goal)
        if text:
            return text
    except Exception:  # noqa: BLE001 - optional layer
        pass
    return vault.context_for(goal)


def _backstory(dept: registry.Department, tier: str) -> str:
    profile = vault.profile_text() or "The owner has not filled in their profile yet."
    learned = vault.read_for_prompt(f"05-Departments/{dept.key}/PROFILE.md")
    text = (f"You work in the {dept.label} department of the owner's personal AI company.\n"
            f"Department mission: {dept.mission}\nPermission: {TIER_RULES[tier]}\n"
            "Never invent facts, numbers, tool results or sources. If you do not know, say so.\n"
            "Tools already know the owner's defaults (home location, accounts): leave optional tool "
            "arguments out instead of asking the owner for them.\n\n"
            f"## About the owner and the house rules\n{profile}")
    if learned:
        text += f"\n\n## What this department has learned about the owner\n{learned[:3000]}"
    return text


def build_crew(dept: registry.Department, tier: str) -> tuple[list[Any], list[str]]:
    """The crewai agents for a department (one per role) and the tool names they got."""
    llm = rt.crew_llm()
    allowed = rt.tools_for(tier, list(dept.tools))
    bridged = [rt.to_crewai_tool(t) for t in allowed]
    backstory = _backstory(dept, tier)
    agents = []
    team = dept.team or (registry.Role("Lead", "Do the job well."),)
    for i, role in enumerate(team):
        last = i == len(team) - 1
        agents.append(rt.Agent(
            role=role.title, goal=role.job, backstory=backstory, llm=llm,
            tools=[] if (last and len(team) > 1) else bridged,
            allow_delegation=False, max_iter=6 if bridged and not last else 4, verbose=False,
        ))
    return agents, [t.name for t in allowed]


def _task_specs(dept: registry.Department, goal: str, notes: str) -> list[dict[str, Any]]:
    team = dept.team or (registry.Role("Lead", "Do the job well."),)
    specs = []
    for i, role in enumerate(team):
        desc = f"Owner's goal: {goal}\nYour part as {role.title}: {role.job}\n"
        if i == 0 and notes:
            desc += f"\nRelevant notes from the owner's vault:\n{notes}\n"
        tools_hint = ("\nFirst call your tools to get the real data this needs. Leave optional tool arguments "
                      "out to use the owner's defaults (home location, all news), and never ask the owner for them. "
                      "Base your work only on tool results, the notes and earlier tasks.")
        if i == len(team) - 1:
            if len(team) == 1:
                desc += tools_hint
            desc += "\nYou are last: return the final result for the owner, ready to use. No plans, no questions."
            expected = "The final result for the owner: accurate, specific and ready to use."
        else:
            desc += tools_hint + "\nReturn only your part."
            expected = f"The {role.title}'s part, grounded in tool results and the notes."
        specs.append({"agent": i, "description": desc, "expected_output": expected,
                      "context": list(range(i))})
    return specs


def _demo_pipeline(dept: registry.Department, goal: str, notes: str, tier: str) -> dict[str, Any]:
    """Same team, run as plain prompts through the configured (demo) provider."""
    work, steps = "", []
    for i, role in enumerate(dept.team):
        prompt = f"Goal: {goal}\n" + (f"\nRelevant notes from the vault:\n{notes}\n" if notes else "")
        if work:
            prompt += f"\nWork so far (from the previous teammate):\n{work}\n"
        prompt += ("\nDo your part and return only your result." if i < len(dept.team) - 1
                   else "\nYou are last: return the final result for the owner.")
        system = (f"You are the {role.title} in the {dept.label} department.\nYour job: {role.job}\n"
                  f"Permission: {TIER_RULES[tier]}")
        work = models.chat(prompt, system=system, purpose="crew",
                           agent_id=f"{dept.key}.{role.title.lower().replace(' ', '_')}")
        steps.append({"role": role.title, "chars": len(work)})
    return {"ok": True, "answer": work, "steps": steps, "engine": "demo_pipeline"}


def run_department(dept_key: str, goal: str, *, tier: str | None = None, title: str | None = None,
                   requested_by: str = "owner") -> dict[str, Any]:
    dept = registry.get(dept_key)
    if dept is None:
        return {"ok": False, "error": f"unknown or disabled department '{dept_key}'"}
    tier = registry.effective_tier(dept_key, tier or dept.tier)
    title = title or goal[:60]
    notes = _notes_for(goal)
    started = time.time()

    if config.load().demo or not rt.CREWAI_AVAILABLE:
        run = _demo_pipeline(dept, goal, notes, tier)
        tools_used: list[str] = []
    else:
        try:
            agents, tools_used = build_crew(dept, tier)
        except models.ModelError as exc:
            return {"ok": False, "dept": dept_key, "error": str(exc)}
        run = rt.run_pipeline(agents=agents, task_specs=_task_specs(dept, goal, notes), dept=dept_key)
        if not run.get("ok"):
            vault.log(f"{dept.label} failed on '{title}': {run.get('error')}", source=dept_key)
            return {"ok": False, "dept": dept_key, "tier": tier, "error": run.get("error", "crew failed"),
                    "transient": run.get("transient", False)}

    work = run["answer"]
    result: dict[str, Any] = {"ok": True, "dept": dept_key, "tier": tier, "answer": work,
                              "engine": run.get("engine"), "tools": tools_used,
                              "steps": run.get("steps") or [{"role": r.title} for r in dept.team],
                              "seconds": round(time.time() - started, 1)}
    if tier == "execute":
        result["saved_to"] = str(vault.save_output(dept_key, title, work))
    elif tier == "propose":
        rec = queue.enqueue(action_kind="autonomous_proposal", summary=f"[{dept.label}] {title}",
                            requested_by=f"dept.{dept_key}", payload={"recommendation": work, "goal": goal})
        result["queue_id"] = rec.queue_id
    vault.log(f"{dept.label} ran '{title}' ({tier}, {result['engine']}, {result['seconds']}s)", source=dept_key)
    return result


def classify(text: str) -> str | None:
    """Pick a department for a question. Imperative jobs return None (they go to the planner)."""
    if rt.TASK_VERBS.search(text) and not text.lower().startswith(("what", "how", "why", "who", "when")):
        return None
    key = registry.classify(text)
    return key


def ask_chief_of_staff(query: str) -> dict[str, Any]:
    """A hierarchical crew: a manager delegates the question across the department leads."""
    if config.load().demo or not rt.CREWAI_AVAILABLE:
        dept = classify(query) or "executive"
        return run_department(dept, query, tier="readonly")
    leads = []
    for dept in registry.all_departments().values():
        tier = "readonly" if dept.tier == "readonly" else "propose"
        try:
            agents, _ = build_crew(registry.Department(dept.key, dept.label, dept.mission, tier,
                                                       team=dept.team[:1], tools=dept.tools), tier)
        except models.ModelError as exc:
            return {"ok": False, "error": str(exc)}
        leads.append(agents[0])
    return rt.ask_hierarchical(query, leads)
