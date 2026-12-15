# Departments

Type `<department>: <goal>` anywhere (terminal, Slack, dashboard, phone) or schedule a job.

| Key | Department | Default tier | Ceiling |
|---|---|---|---|
| `executive` | Executive office (briefings, priorities) | readonly | execute |
| `marketing` | Marketing | execute | execute |
| `sales` | Sales | execute | execute |
| `customer_success` | Customer success | execute | execute |
| `rnd` | Research and development | execute | execute |
| `legal` | Legal | execute | execute |
| `finance` | Finance | propose | propose |
| `cybersec` | Security | propose | propose |
| `it_eng` | IT and engineering | propose | propose |
| `agent_ops` | Agent operations | readonly | execute |
| `embodiment` | Senses (cameras, voice, avatar) | readonly | execute |

## Tiers

- **execute**: drafts and reports are saved to `20-Output/<dept>/` in your vault. Still no outward actions: those always go through approvals.
- **propose**: the result is filed as a recommendation for your approval.
- **readonly**: answers only; nothing saved or filed.

The ceiling is enforced in code: config can lower a tier but never raise it past the ceiling.
Finance, security and IT can never act on their own.

## How a department works

Every department is a [CrewAI](https://www.crewai.com/) crew:

- Each team role (for example Strategist → Writer → Editor) is a `crewai.Agent`. Its backstory is
  the department's mission, your profile and house rules, and what the department has learned
  about you (`05-Departments/<dept>/PROFILE.md` in the vault).
- The roles run as a sequential pipeline (`Process.sequential`), one `Task` each; every task sees
  the earlier tasks. The first task also gets the vault notes hybrid RAG found for the goal.
- The working roles get the department's tools; the last role only writes the final answer.
- Transient model errors (timeouts, 429, 5xx) are retried with backoff.

Run one by hand with `nymrax crew <dept> "<goal>"`, or `nymrax crew cos "<question>"` for the
hierarchical chief of staff: a `Process.hierarchical` crew whose manager delegates to the
department leads. The crew model can differ from the chat model (`model.crew_provider`,
`model.crew_name`). In demo mode the same team runs as plain prompts so you can try it without
a model.

## Tools per department

The tier decides what a crew can physically call, not just what it is told:

- **readonly** and **propose** crews only get read tools (calendar, email search, stats, news,
  vault search ...).
- **execute** crews also get write tools (drafts, notes, tasks) and the outward tools. Outward
  tools are wrapped in `@requires_approval`, so a crew calling one only files a request.

Each department has its own tool list (`DEPT_TOOLS` in `departments/registry.py`); override it with
`tools:` in config. Names accept wildcards (`calendar_*`, `*_stats`) and `integration:<name>`.

## Change or add departments

```yaml
departments:
  marketing:
    mission: Grow the newsletter. Short, funny, no hype.
  legal:
    enabled: false
  bookings:                      # a new one
    label: Bookings
    mission: Keep my calendar sane and draft replies to booking requests.
    tier: propose
    keywords: [booking, schedule, appointment]
    tools: [calendar_*, gmail_search, gmail_draft]
    team:
      - {title: Scheduler, job: Find the options that fit my calendar.}
      - {title: Writer, job: Draft a short, friendly reply.}
```
