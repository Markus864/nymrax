# Recipes: parts your AI builds for you

Nymrax ships the core: the router, the LangGraph agent, the CrewAI departments, memory, the approval gate,
review, the social pipeline, voice, cameras and the integrations. Some parts depend so much on your own
setup that they are better built by your AI coding agent, on your machine, against your accounts.

Each recipe below says what the part does, where it plugs in, a prompt to paste into your agent (Claude Code,
Codex, Gemini CLI, Antigravity, Cursor, Aider ...) and how to check it. Your agent should read `AGENTS.md`
first; the ground rules there (secrets only in `.env`, never weaken the approval gate, official APIs only,
tests in demo mode) apply to every recipe.

The building blocks every recipe uses:

| You want to | Use | Where |
|---|---|---|
| Give the assistant a new ability | `@tool("name", "description", integration=..., triggers=(...))` | `tools.py`, see [Extend](extending.md) |
| Make an outward action wait for your OK | `@requires_approval("post_content" \| "send_message" \| "spend_money" \| "change_code" \| "delete_data" \| "other", summary=lambda ...: ...)` | `approvals/gate.py` |
| Run something on a schedule | `@kind("my_job")` in a module, then `nymrax work add ... --kind my_job` | `work/dispatcher.py`, [Jobs](jobs.md) |
| Tell you something | `notify.notify(text, level="info" \| "warning" \| "error")` | `notify.py` (Slack, Telegram, log) |
| Ask a model | `models.chat(messages, purpose="main" \| "crew" \| "review")` | `models/providers.py` |
| Hand work to a department | `departments.crew.run_department(dept, goal, tier=...)` | `departments/crew.py` |
| Save or read notes | `memory.vault.write(rel, text)`, `vault.read(rel)`, `memory.neural` search | `memory/` |
| Add an HTTP route | a `register(app)` function in a new `router/<name>.py`, called from `create_app` | copy `router/review_api.py` |
| Keep two jobs off one resource | `social.slot_book.lock_take(name, owner, ttl_minutes)` / `lock_free` | `social/slot_book.py` |

---

## Self-repair

**What it does.** A job checks your services every few minutes (the model server, Slack, n8n, the dashboard,
anything `nymrax doctor` checks). When one is down it runs a known fix from a short list you write ("restart
Ollama", "reconnect Slack") and tells you what it did. Fixes that change anything outside Nymrax go through
the approval gate.

**Where it plugs in.** A new module `src/nymrax/ops/self_repair.py` with a `@kind("self_repair")` job, a
`recipes:` list in `config.yaml` (name, health check, fix command, whether it needs approval), and
`integrations/*.health()` for the checks.

**Prompt for your agent:**

> Read AGENTS.md and docs/recipes.md. Build a self-repair job for my Nymrax: a `@kind("self_repair")` job that
> runs every 5 minutes, calls the `health()` of every enabled integration, and for each failure looks up a fix
> in `config.yaml` under `self_repair.recipes`. My services and how I restart them: [list them: e.g. Ollama runs
> as a Windows service, n8n in Docker]. A fix that restarts something outside Nymrax is wrapped in
> `@requires_approval("other")` unless I mark it `auto: true`. Try a fix at most twice an hour, then stop and
> notify me. Log every attempt. Tests in demo mode with mocked subprocess. Add docs.

**Check it.** Stop one service, wait one tick, see the notification and the fix (or the approval request).

---

## Learn from a video

**What it does.** You send a video link or file; Nymrax gets the transcript (captions, or local Whisper through
`transcribe_audio`), samples frames with ffmpeg, asks a model for the key steps and lessons, and saves a note in
your vault so departments and the agent can find it later.

**Where it plugs in.** A tool `learn_from_video(source)` in a new `integrations/video_learn.py`; frames with the
ffmpeg helper in `review/pictures.py`; the note through `memory.vault.write("20-Output/learned/<title>.md", ...)`
and `memory.neural.build_index()` to make it searchable.

**Prompt for your agent:**

> Read AGENTS.md and docs/recipes.md. Add a `learn_from_video` tool: it takes a local file or a link I have the
> right to download, gets the transcript (yt-dlp captions if installed, else `voice.transcribe`), samples 8
> frames with ffmpeg, asks `models.chat` (vision if the model supports it) for a summary, steps, tools named and
> open questions, and saves it as a vault note with the source and date in front matter. Reindex memory after.
> Optional packages imported lazily, a `video` extra in pyproject, tests with a tiny generated clip.

**Check it.** "learn from this video: <path>" in the terminal, then ask a question only the video answers.

---

## System stats

**What it does.** A `/system` page and a `system_stats` tool: CPU, memory, disk, GPU (if `nvidia-smi` exists),
uptime, the model server's loaded models, queue sizes and today's spend. Good for a phone widget or a
dashboard tile.

**Where it plugs in.** `router/system_api.py` with `register(app)` (owner token, copy `router/review_api.py`),
a read-only `@tool("system_stats", ...)`, `psutil` as an optional extra.

**Prompt for your agent:**

> Read AGENTS.md and docs/recipes.md. Add a read-only `system_stats` tool and a `GET /system` route (owner token
> only, registered from `create_app`). Report CPU, RAM, disk for the data and vault folders, GPU through
> `nvidia-smi` if present, Ollama's loaded models, pending approvals, queued jobs and `cost.guard.status()`.
> psutil as an optional extra, imported lazily; without it return what the standard library can see. Add a tile
> to the dashboard. Tests with psutil mocked.

**Check it.** `curl -H "Authorization: Bearer $NYMRAX_OWNER_TOKEN" http://127.0.0.1:9101/system`.

---

## Network allowlist

**What it does.** When you serve Nymrax beyond your own computer (a home server, a VPN like Tailscale), only
requests from the networks you list get in, on top of the tokens.

**Where it plugs in.** A `before_request` check in `router/server.py` reading `server.allow_networks`
(CIDR list) with the standard `ipaddress` module. Behind a reverse proxy, trust `X-Forwarded-For` only from the
proxy's own address.

**Prompt for your agent:**

> Read AGENTS.md and docs/recipes.md. Add `server.allow_networks` (a list of CIDRs, empty = no extra check) to
> config and enforce it before every route in `router/server.py`, returning 403 outside the list. Loopback is
> always allowed. `server.trusted_proxies` decides when X-Forwarded-For is believed. Tests for allowed, denied,
> IPv6 and a spoofed header. Update docs/install.md and SECURITY.md.

**Check it.** Call the API from a device outside the list and get 403; from inside, the normal answer.

---

## Writer fallback chain

**What it does.** When the model that writes your posts is down or out of credits, the next writer in your list
takes over (another provider, a local model, or a coding agent CLI) so the post queue keeps filling.

**Where it plugs in.** Model writers are already covered: set `model.fallback` (see [Models](models.md)) and the
marketing crew uses it. To add CLI agents as writers, add a `writers:` list read by `social/post_queue.fill()`
and call the agent read-only, the way `review/reviewers.py` calls its CLI reviewers (empty temp folder, scrubbed
environment, prompt on stdin).

**Prompt for your agent:**

> Read AGENTS.md, docs/recipes.md and src/nymrax/review/reviewers.py. Add `social.writers` (ordered: `crew`,
> `model:<provider>/<model>`, or a CLI agent name). `post_queue.fill()` tries them in order until one returns
> drafts; CLI writers run read-only exactly like the CLI reviewers. Every draft still goes through review and the
> approval gate. Record which writer made each draft. Tests with mocked writers.

**Check it.** Point the main model at a wrong address, run `nymrax social fill`, see drafts from the next writer.

---

## Usage windows for shared things

**What it does.** Keeps jobs from fighting over one thing at a time: a phone, a GPU, a rate-limited account,
a printer. Each job takes a named lock with a time limit, and `windows:` says when a resource may be used at all.

**Where it plugs in.** `social.slot_book.lock_take(name, owner, ttl_minutes)` and `lock_free(name, owner)`
already exist. Add a `resources:` block (name, allowed hours) and a small helper that jobs call before they
start.

**Prompt for your agent:**

> Read AGENTS.md and docs/recipes.md. Add `resources:` to config (name, windows like "07:00-23:00", max minutes
> per use) and a helper `use_resource(name, owner)` (context manager) built on `slot_book.lock_take/lock_free`
> that waits or skips outside the window. Use it in [the jobs that share my GPU / account]. Add a
> `resources_report` tool that shows who holds what. Tests with a fake clock.

**Check it.** Start two jobs that need the same resource; the second waits or skips and says why.

---

## Anything else you use

The same pattern covers what you use and Nymrax does not: another chat app, a CRM, a smart home, a different
calendar or notes app, a social network with an official API. Hand your agent this:

> Read AGENTS.md, docs/extending.md and docs/recipes.md. I use [service] for [what]. Build a Nymrax integration
> for it: one module in src/nymrax/integrations/, secrets only through config.secret, settings in config.yaml,
> every outward action wrapped in @requires_approval, demo mode with fake data, a health() check, tests with no
> network, and docs/integrations/<name>.md with the steps to get keys. If it needs a scheduled job, use @kind.
> Then add it to the right department's tools in config.yaml and run nymrax doctor.

Then check it the way AGENTS.md says: `nymrax doctor` is clean and a real request through a real surface got a
real answer.
