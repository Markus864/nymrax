"""The company: departments, what each one does, and how much it may do.

Every department has a permission **tier**:

* ``execute``  - may write safe, reversible things itself (drafts, notes,
  reports in the vault). Anything outward still goes through approvals.
* ``propose``  - analysis only; its recommendation becomes an approval
  request you decide on.
* ``readonly`` - reads and reports, nothing else.

The tier removes write tools from a department; it is not just a polite
instruction in a prompt. Override any department in ``config.yaml``:

    departments:
      marketing: {tier: propose}
      legal: {enabled: false}
      research: {label: Research, tier: readonly, mission: "Track new papers on ..."}
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from .. import config

TIERS = ("execute", "propose", "readonly")


@dataclass(frozen=True)
class Role:
    title: str
    job: str


@dataclass(frozen=True)
class Department:
    key: str
    label: str
    mission: str
    tier: str
    keywords: tuple[str, ...] = ()
    team: tuple[Role, ...] = field(default_factory=tuple)
    max_tier: str = "execute"   # hard ceiling; config can lower but never raise past this
    enabled: bool = True
    # Registry tools this department's crew may use (exact names, `prefix_*`, `integration:<name>`).
    # The tier filters this list further: readonly/propose crews only ever get read tools.
    tools: tuple[str, ...] = ()


def _team(*pairs: tuple[str, str]) -> tuple[Role, ...]:
    return tuple(Role(t, j) for t, j in pairs)


BUILT_IN: dict[str, Department] = {d.key: d for d in [
    Department("executive", "Executive (chief of staff)",
               "Run the day: morning briefing, priorities, route work to the right department, "
               "keep the owner's goals in view.", "readonly",
               ("brief", "priorit", "plan my", "today", "summary", "status"),
               _team(("Chief of Staff", "Turn the request into a clear plan and a short answer."))),
    Department("marketing", "Marketing",
               "Content ideas, scripts, captions, posts and campaigns in the owner's voice. Drafts only; "
               "publishing waits for approval.", "execute",
               ("post", "caption", "content", "script", "marketing", "campaign", "social", "hook", "thumbnail"),
               _team(("Strategist", "Pick the angle and audience; say why it will work."),
                     ("Writer", "Write the draft in the owner's voice, ready to use."),
                     ("Editor", "Tighten it, check facts and the voice rules, return the final version."))),
    Department("sales", "Sales",
               "Leads, outreach drafts, proposals and follow-ups.", "execute",
               ("lead", "prospect", "proposal", "outreach", "pitch", "client", "deal", "quote"),
               _team(("Researcher", "Find what matters about the prospect and their need."),
                     ("Writer", "Draft the outreach or proposal."),
                     ("Lead", "Check it against the goal and return the final draft."))),
    Department("customer_success", "Customer success",
               "Answer customers and community members, collect feedback, draft replies.", "execute",
               ("customer", "support", "reply to", "feedback", "complaint", "member", "community"),
               _team(("Support lead", "Understand the question and draft a helpful, human reply."),)),
    Department("rnd", "Research and development",
               "Research topics, compare tools, prototype ideas, write findings to the vault.", "execute",
               ("research", "compare", "investigate", "prototype", "explain", "how does"),
               _team(("Researcher", "Gather the facts and sources."),
                     ("Analyst", "Turn them into findings and a recommendation."))),
    Department("legal", "Legal",
               "Read contracts and terms, flag risks, draft simple documents. Not legal advice.", "execute",
               ("contract", "terms", "legal", "agreement", "privacy policy", "license", "nda"),
               _team(("Reviewer", "List the risks in plain words and what to ask a lawyer."),)),
    Department("finance", "Finance",
               "Spending, invoices, subscriptions and budgets. Recommends; never moves money.", "propose",
               ("invoice", "budget", "spend", "cost", "subscription", "revenue", "expense", "price"),
               _team(("Analyst", "Work out the numbers."),
                     ("Controller", "Recommend an action and the risk."),), max_tier="propose"),
    Department("cybersec", "Security",
               "Watch for risky settings, leaked keys and suspicious activity; recommend fixes.", "propose",
               ("security", "password", "leak", "breach", "firewall", "vulnerab", "suspicious", "2fa"),
               _team(("Analyst", "Assess the risk."), ("Lead", "Recommend the fix and its urgency.")),
               max_tier="propose"),
    Department("it_eng", "IT and engineering",
               "Code, servers, automations and the health of Nymrax itself. Changes wait for approval.",
               "propose",
               ("code", "bug", "server", "deploy", "script", "automation", "n8n", "docker", "error"),
               _team(("Engineer", "Diagnose and propose the change."), ("Reviewer", "Check the change is safe.")),
               max_tier="propose"),
    Department("agent_ops", "Agent operations",
               "Watch the agents: failures, costs, stuck jobs, and suggest improvements.", "readonly",
               ("agent", "cost today", "stuck", "failed job", "health", "usage"),
               _team(("Ops analyst", "Report what's working, what's failing and why."),)),
    Department("embodiment", "Embodiment (voice, avatar, cameras)",
               "Everything Nymrax sees and says out loud: cameras, voice, avatar.", "readonly",
               ("camera", "see", "look", "voice", "avatar", "say out loud"),
               _team(("Operator", "Report what the senses show."),)),
]}


COMMON_TOOLS = ("vault_search", "recall_memory", "web_search", "news", "weather")

DEPT_TOOLS: dict[str, tuple[str, ...]] = {
    "executive": ("calendar_list", "calendar_next_meeting", "gmail_read", "gmail_search", "gmail_summarize",
                  "tasks_list", "list_approvals",
                  "n8n_executions", "camera_digest", "*_stats"),
    "marketing": ("*_stats", "youtube_my_videos", "youtube_comments", "vault_save_draft",
                  "x_post", "threads_post", "facebook_post", "instagram_post_*", "linkedin_post",
                  "tiktok_post_video", "youtube_upload"),
    "sales": ("gmail_search", "gmail_read", "gmail_draft", "calendar_list", "sheets_read", "drive_search",
              "vault_save_draft"),
    "customer_success": ("youtube_comments", "gmail_search", "gmail_read", "gmail_draft", "vault_save_draft",
                         "x_reply", "threads_reply", "instagram_reply_comment", "facebook_reply_comment",
                         "youtube_reply_comment"),
    "rnd": ("drive_search", "drive_list_folder", "drive_read", "transcribe_audio", "vault_save_draft"),
    "legal": ("drive_search", "drive_list_folder", "drive_read", "vault_save_draft"),
    "finance": ("sheets_read", "gmail_search", "cost_report"),
    "cybersec": ("n8n_list_workflows", "n8n_executions", "active_sessions"),
    "it_eng": ("n8n_list_workflows", "n8n_executions", "agent_status"),
    "agent_ops": ("n8n_executions", "cost_report", "list_approvals", "active_sessions", "agent_status"),
    "embodiment": ("look", "camera_digest", "camera_history", "camera_watches", "watch_camera",
                   "stop_watching_camera", "say_out_loud"),
}


def all_departments() -> dict[str, Department]:
    """Built-ins merged with config overrides and custom departments."""
    overrides = config.load().get("departments") or {}
    out: dict[str, Department] = {}
    for key, dept in BUILT_IN.items():
        o = overrides.get(key) or {}
        tier = o.get("tier", dept.tier)
        if TIERS.index(tier) < TIERS.index(dept.max_tier):
            tier = dept.max_tier  # never raise past the ceiling
        tools = tuple(o.get("tools") or ()) or COMMON_TOOLS + DEPT_TOOLS.get(key, ())
        out[key] = replace(dept, tier=tier, enabled=bool(o.get("enabled", True)),
                           mission=o.get("mission", dept.mission), tools=tools)
    for key, o in overrides.items():
        if key in BUILT_IN or not isinstance(o, dict):
            continue
        out[key] = Department(
            key=key, label=o.get("label", key.title()), mission=o.get("mission", ""),
            tier=o.get("tier", "readonly") if o.get("tier") in TIERS else "readonly",
            keywords=tuple(o.get("keywords", ())), enabled=bool(o.get("enabled", True)),
            team=_team(*[(r["title"], r["job"]) for r in o.get("team", [])]) or _team(("Lead", "Do the job well.")),
            tools=tuple(o.get("tools") or ()) or COMMON_TOOLS,
        )
    return {k: d for k, d in out.items() if d.enabled}


def get(key: str) -> Department | None:
    return all_departments().get(key)


def effective_tier(key: str, requested: str) -> str:
    """Clamp a requested tier to what the department is allowed to do."""
    dept = get(key)
    if dept is None:
        return "readonly"
    requested = requested if requested in TIERS else "readonly"
    allowed = TIERS.index(dept.tier)
    return TIERS[max(TIERS.index(requested), allowed)]


def classify(text: str) -> str:
    """Cheap keyword routing to a department; 'executive' when nothing fits."""
    low = text.lower()
    best, score = "executive", 0
    for key, dept in all_departments().items():
        hits = sum(1 for k in dept.keywords if k in low)
        if hits > score:
            best, score = key, hits
    return best
