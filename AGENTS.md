# AGENTS.md: build this person's Nymrax

You are an AI coding agent (Claude Code, Codex, Gemini CLI, Antigravity, Cursor, Aider or any
other). The person who handed you this repository wants **their own** Nymrax: a personal AI
company that runs on their machine, uses the model they choose, and connects to the tools and
accounts they already have. Your job is to build it with them, end to end, and leave them with
a working system and a finished checklist.

Read this whole file before you change anything.

## What Nymrax is (60-second tour)

- `src/nymrax/router/core.py` - the front door. Every surface (terminal, dashboard, Slack,
  Telegram, voice, avatar, phone, n8n, MCP, the OpenAI-compatible API) calls `handle(text)`.
  Routing is deterministic first (approval commands, "ask <agent> to ...", "dept: goal", regex
  tool triggers) and only then the planner.
- `src/nymrax/planner/` - a LangGraph agent loop: LangChain native tool calling over every
  enabled tool, argument validation, corrective tool messages, SqliteSaver sessions.
- `src/nymrax/models/` - one `chat()` for Ollama, Anthropic, OpenAI, Gemini, OpenRouter, any
  OpenAI-compatible server, and a demo provider.
- `src/nymrax/departments/` - eleven departments, each a CrewAI crew (`crewai_runtime.py`,
  `crew.py`) with its own tools and a permission tier (execute / propose / readonly) that decides
  which tools it can call. Plus a hierarchical chief of staff crew.
- `src/nymrax/approvals/` - the approve-first gate. Anything outward (post, send, spend, delete,
  push) becomes a request the owner approves. Posts are reviewed by a second model first.
- `src/nymrax/work/` - scheduled jobs and job kinds; `briefing.py` is the LangGraph morning
  brief that posts to Slack.
- `src/nymrax/memory/` - the markdown vault (Obsidian-compatible), hybrid RAG index
  (`neural.py`), conversation memory and remembered preferences.
- `src/nymrax/toolschema.py`, `langchain_tools.py` - tool argument schemas and the LangChain
  bridge; `departments/crewai_runtime.py` holds the CrewAI bridge.
- `src/nymrax/integrations/` - one module per service. Each declares its secrets, Python extra,
  software, settings and docs page in an `INTEGRATION` object, plus `health()` and tools.
- `src/nymrax/agents/mesh.py` - hands coding work to CLI agents installed on the machine.
- `docs/` - the documentation site. `docs/integrations/*.md` explain every service step by step.

## Ground rules (do not break these)

1. **Their secrets stay theirs.** Keys and tokens go only in `~/.nymrax/.env` (or the folder in
   `NYMRAX_HOME`). Never put them in code, `config.yaml`, notes, commits, logs or your replies.
   Never echo a key back. If you need one, ask them to paste it into the file themselves or into
   the hidden prompt of `nymrax setup`.
2. **Never weaken the approval gate.** Outward actions must stay wrapped in
   `@requires_approval`. Do not add "auto-approve" paths. Expiry cancels; it never approves.
3. **Official APIs only** for social platforms. No phone automation, browser automation,
   scraping or unofficial endpoints.
4. **Ask, don't guess,** about anything only they can know: accounts, names, what to post, which
   tools they use. Look in the repo and on the machine first (installed programs, existing
   Obsidian vault, existing n8n) before you ask.
5. **Verify before you say it works.** "Works" means `nymrax doctor` passes for the parts they
   turned on and a real request through the real surface (terminal, Slack, phone) got a real
   answer.
6. Keep their data local unless they choose a cloud service.

## The build, step by step

### 1. Interview (short, one round)
Ask these together, then wait:
1. What should the assistant be called, and what should it call you? Your timezone?
2. Which model? (local with Ollama, or a cloud key: Anthropic, OpenAI, Gemini, OpenRouter, or
   another OpenAI-compatible server). Do they have a GPU? A monthly budget?
3. How will you talk to it? (terminal, web dashboard, Slack, phone app, voice, live avatar)
4. Which services should it use? Show them the list from `nymrax integrations` and
   `docs/checklist.md`. Ask what else they use that is not on the list (a CRM, a different chat
   app, a smart home, a calendar that isn't Google, a different social network).
5. What should it do for them every day? (briefing, drafting posts, watching cameras ...)
6. Do they already have an Obsidian vault or notes folder to use as memory?
7. Which machine runs it (Windows, macOS, Linux, a home server, a VPS) and should it start
   automatically?

### 2. Inventory
Before building, write a table in your reply: every tool, service, account, model, app and
machine they named plus what this repo offers. For each: **used for what**, or **not used and
why**. Re-check this table at the end and tell them about anything dropped.

### 3. Install
- Python 3.11 to 3.13. Then from the repo root: `pip install -e ".[<extras>]"` with the extras their
  integrations need (`slack`, `google`, `voice`, `vision`, `avatar`, `social`, `mcp`, or `all`).
- System software their choices need: Ollama, ffmpeg, PortAudio, Docker, n8n (see each docs page).
- Or use Docker: `docker compose up -d` (see `docs/install.md`).

### 4. Configure
Either run `nymrax setup` with them (interactive), or write the files directly:
- `~/.nymrax/config.yaml` - start from `config.example.yaml`. Only include integrations they use.
- `~/.nymrax/.env` - start from `.env.example`. Leave values for them to paste.
- Create the vault with `nymrax setup` (copies `vault-template/`), or point `paths.vault` at their
  existing vault and copy only the missing folders. Help them fill in
  `07-Agent-Memory/PROFILE.md` and `RULES.md` from the interview.

### 5. Connect each service
For every integration they chose: follow `docs/integrations/<name>.md`, have them create the
app/keys on the service's site, run `nymrax connect <service>` where a sign-in is needed, then
`nymrax doctor`. Fix every `[!!]` line before moving on.

### 6. Fill the gaps (this is where you earn your keep)
Everyone's setup is different. When they use something Nymrax does not cover yet, **build it**:
- New service -> new module in `src/nymrax/integrations/<name>.py` following
  `docs/extending.md` (copy the shape of `weather.py`), a test in `tests/`, a docs page.
- Different chat app (Discord, Telegram, Teams, WhatsApp Business) -> a listener that calls
  `router.core.handle()` and replies, modeled on `integrations/slack.py`.
- New department or daily job -> `config.yaml` `departments:` block, `nymrax work add`.
- Different memory tool (Notion, Logseq) -> adapt `memory/vault.py` or sync into the vault.
Ready-made build recipes (self-repair, learn from a video, system stats, a network allowlist, a writer
fallback chain, usage windows for shared things, and any other service) are in `docs/recipes.md`, each with
where it plugs in and how to check it.
Gate every outward action. Keep demo mode working. Run `pytest`.

### 7. Make it always-on (if they want)
`docs/install.md` has a service recipe per OS (systemd on Linux, launchd on macOS, Task
Scheduler or NSSM on Windows, or Docker with `restart: unless-stopped`).

### 8. Prove it and hand over
- `nymrax doctor` is clean for what they enabled.
- A real request through each surface they chose got a real answer.
- One approval went end to end (request -> they approve -> it ran).
- `nymrax checklist` written; walk them through anything still unticked.
- Tell them plainly what is done, what is not, and why.

## Conventions
- Python 3.11 to 3.13, standard library first, optional packages imported lazily inside functions.
- Paths via `config.load()` (`data_dir`, `vault_dir`, `logs_dir`); never hardcode a user path.
- Cross-platform: `pathlib`, no shell-specific scripts in core code.
- Vault writes: UTF-8 without BOM, LF, keep `<!-- owner -->` sections (use `memory.vault.write`).
- Tests: `pytest` with `NYMRAX_DEMO=1` and a temp `NYMRAX_HOME`; no network in tests.
- Style: `ruff check src tests`.
