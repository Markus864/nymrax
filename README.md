<div align="center">

<img src="docs/assets/banner.png" alt="Nymrax: your own AI company, on your own machine" width="100%">

# Nymrax

### A multi-agent AI company that runs on your own computer.

Nineteen specialist agents across eleven CrewAI departments, a LangGraph agent with real tools, and the coding
agents you already use, each on the model that suits its job: local models for the daily work, a strong
one where quality counts, a different one to check the first. Plus a social media pipeline for seven
platforms, voice, cameras and a live video avatar. You reach it from Slack, your phone, your terminal
or by talking to it. It runs on the model you pick, including free local ones.

[**Quick start**](#quick-start) · [**Build it with your AI**](#build-it-with-your-ai) · [**Docs**](https://markus864.github.io/nymrax) · [**What's inside**](#whats-inside) · [**Recipes**](docs/recipes.md)

![license](https://img.shields.io/badge/license-Apache--2.0-blue)
![python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)
![stack](https://img.shields.io/badge/CrewAI%20%C2%B7%20LangGraph%20%C2%B7%20LangChain-black)
![models](https://img.shields.io/badge/models-Ollama%20%C2%B7%20Claude%20%C2%B7%20GPT%20%C2%B7%20Gemini-7c3aed)
![platforms](https://img.shields.io/badge/runs%20on-Windows%20%7C%20macOS%20%7C%20Linux%20%7C%20Docker-lightgrey)

</div>

---

```text
07:00  Slack     Morning brief: 3 meetings, 2 emails that need you, rain after 4, 2 posts waiting for you.
07:02  You       approve apv-0193
07:02  Nymrax    Approved apv-0193. It will run at its scheduled time (09:40).
11:15  Camera    Package at the front door (photo attached).
14:30  You       ask codex to fix the failing date test in billing/
14:41  Nymrax    Codex finished: 1 file changed, tests pass.
18:00  Slack     Daily digest: 4 posts out, 1 reply drafted and waiting for you.
```

*An example day. Every line is a feature that ships in this repo.*

## Many agents, many models, one team

Nymrax is an agent system. Every job goes to the agent built for it, and every agent runs on
the model you assign to that kind of work. One request can pass through several of them:

```
 you: "post about Friday's launch"
   -> router            picks the Marketing department
   -> Marketing crew    writer agent + editor agent (CrewAI), on your crew model      e.g. local Ollama
   -> review chain      a second, independent model checks it; then Codex / Claude     e.g. Claude, then GPT
                        / Gemini in read-only mode if the first reviewer is down
   -> picture review    a vision model looks at the image or the video frames         e.g. GPT-4o
   -> slot book         books a time; the approval card lands in Slack
 you: Approve           -> posts at its slot, stats come back, the voice profile learns
```

| Role | What does it | Model you pick (examples) |
|---|---|---|
| **Main agent** | LangGraph planner: chat, tool calls, follow-ups | `model.provider` / `name`: Claude, GPT, Gemini, or Qwen on Ollama |
| **Department crews** | 11 CrewAI crews of role agents; a manager LLM runs the hierarchical Chief of Staff | `model.crew_provider` / `crew_name`: a cheap or local model for volume |
| **Reviewers** | Independent second opinion on posts, replies, scripts, email, with failover | `review.reviewers`: other models, then CLI agents read-only |
| **Vision** | Camera descriptions, timed watches, picture and video-frame review | `vision_model` + a fast one for polling (e.g. moondream), `review.picture` |
| **Coding agents** | "ask claude / codex / gemini / agy / cursor / ollama to ..." in a sandbox | the CLIs installed on your machine, each with its own sign-in |
| **Memory** | Embeddings for hybrid RAG over your vault | sentence-transformers or an Ollama embedding model |
| **Voice** | Speech in, speech out | faster-whisper locally; ElevenLabs, Kokoro or the system voice |
| **Fallbacks** | When a provider fails or the day's budget runs low | `model.fallback` chain; at 80% of the cap paid calls switch to your local model |

Run everything locally on one GPU for free, everything in the cloud, or mix them: local models for the
crews and cameras, a frontier model for the main agent, a different vendor for review so no model ever
grades its own work.

## Why Nymrax

**A real team, in code.** Marketing, Sales, Customer Success, R&D, Legal, Finance, Security, IT,
Agent Ops, Embodiment and an Executive office. Each is a **CrewAI** crew of specialist agents with
its own tools and a permission tier. A hierarchical Chief of Staff crew takes the questions that span
them. What a crew may touch is decided in code, by its tier.

**An agent that does things.** Anything that isn't a department job goes to a **LangGraph** agent loop
with **LangChain** native tool calling over every tool you've turned on: mail, calendar, Drive,
tasks, weather, news, web search, your notes, your post stats. It validates every argument, corrects
its own bad calls and keeps each conversation across restarts in SQLite.

**Memory that's yours.** **Hybrid RAG** (embeddings, keywords and recency) over a markdown vault you
can open in Obsidian, plus conversation recall and the preferences you've told it. Write your house
rules once; every department reads them.

**A social media department that works the whole loop.**

| Step | What happens |
|---|---|
| **Write** | Marketing drafts posts in your learned voice and keeps a queue topped up per platform |
| **Review** | A chain of independent reviewers (other models, or Codex / Claude / Gemini in read-only mode) checks text, pictures and video frames. HOLD stops it |
| **Schedule** | A slot book picks collision-free times per platform, with minimum gaps and your posting windows, around the clock if you like |
| **Approve** | A Slack card with Approve and Drop. Approve now and it posts at its slot. Drop it and Marketing rewrites it with your reason |
| **Publish** | YouTube, Instagram (photos, carousels, Reels), Facebook, Threads, LinkedIn, X and TikTok, through their official APIs |
| **Engage** | Reply drafts for new comments, re-checked against the live comment before they're filed |
| **Learn** | Daily stats per platform feed back into the voice profile Marketing writes from |

**Talk to it however you like.** Terminal, web dashboard, Slack, Telegram, a phone app, voice with
**Whisper** speech-to-text, its own wake word and ElevenLabs or Kokoro speech, or a live video avatar
over LiveKit. Every surface reaches the same assistant through one `handle(text)`.

**Eyes and ears.** Webcams and IP cameras described by a local vision model, timed watches ("tell me
when the garage door opens in the next hour"), photo alerts to Slack, and an audio listener that hears
smoke alarms.

**Hands work to your coding agents.** "ask claude / codex / gemini / agy / cursor to ..." runs the agent
you already have, in a sandbox, with your secrets stripped from its environment.

**Any model, with a budget.** Ollama on your own GPU at no cost, or Claude, GPT, Gemini, OpenRouter or
any OpenAI-compatible server. Set a fallback chain for outages. A daily spend cap alerts you at 50% and
80%, switches paid calls to your local model at 80%, and stops paid calls at 100%.

**Plugs into everything else.** An MCP server for Claude Desktop and Cursor, an OpenAI-compatible
`/v1/chat/completions` endpoint, an HTTP API, ready-made n8n workflows, and Gmail, Calendar, Drive,
Sheets and Tasks with your own Google sign-in.

## Quick start

```bash
# macOS / Linux / WSL
curl -fsSL https://raw.githubusercontent.com/Markus864/nymrax/main/install.sh | sh
```

```powershell
# Windows PowerShell
irm https://raw.githubusercontent.com/Markus864/nymrax/main/install.ps1 | iex
```

Or by hand:

```bash
git clone https://github.com/Markus864/nymrax.git && cd nymrax
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e .
nymrax demo        # watch it work on fake data, no keys needed
nymrax setup       # pick a model, turn on integrations, paste keys into a hidden prompt
nymrax doctor      # checks every part you turned on and says what to fix
nymrax chat        # talk to it
nymrax serve       # API + dashboard at http://127.0.0.1:9101/dashboard/
nymrax run         # everything: server, scheduler, Slack, voice, cameras
```

Docker: `docker compose up -d` (add `--profile ollama` for a local model, `--profile n8n` for
automations). Details in [docs/install.md](docs/install.md).

<details>
<summary><b>More commands</b></summary>

```bash
nymrax crew marketing "Three post ideas from this week's notes"   # run a department crew
nymrax crew cos "What needs my attention today?"                  # the chief of staff crew
nymrax brief                                                       # morning brief now
nymrax social status                                               # queue, slots, today's plan
nymrax memory search "pricing decision"                            # search your vault
nymrax approvals                                                   # what's waiting for you
nymrax work add --dept agent_ops --schedule every:900 --kind stuck_actions
nymrax model                                                       # switch models
```

</details>

## Build it with your AI

Open this folder in Claude Code, Codex, Gemini CLI, Antigravity, Cursor or any coding agent and say:

> Build my Nymrax. Interview me first, then set it up for my accounts and give me the checklist.

Your agent follows [AGENTS.md](AGENTS.md). It asks what you use, writes an inventory, installs only
the extras you need, walks you through each account and builds what's missing for your setup. The
[recipes](docs/recipes.md) cover self-repair, learning from videos, system stats, a network allowlist,
writer fallbacks, shared-resource windows and any service you use that isn't here yet. It finishes when
`nymrax doctor` is clean and you have your own `nymrax checklist`.

## What's inside

| Area | What you get |
|---|---|
| **Router** | One front door for every surface: approval commands, delegation, `dept: goal`, tool triggers, then the planner |
| **Planner** | LangGraph agent loop, LangChain tool calling, argument validation, self-correction, SQLite-checkpointed sessions |
| **Multi-model** | Separate models per role (main, crews, review, vision, embeddings, voice), fallback chains, local switch under budget |
| **Departments** | 11 CrewAI crews, sequential pipelines with retries, hierarchical chief of staff, tool access by tier |
| **Memory** | Obsidian-compatible vault, hybrid RAG (sentence-transformers or Ollama embeddings), conversation recall, preferences |
| **Approvals** | Signed requests, Slack Approve/Drop cards, CONFIRM for deletes, payments and messages, run-at-slot scheduling, run-once execution |
| **Review** | Fallback chain of reviewer models and read-only CLI agents, picture and video-frame review, rubrics per kind, `/tech_review` |
| **Social** | Post queue, slot book, publisher, repost guard, daily stats, learned voice, reply drafts; 7 platforms on official APIs |
| **Scheduler** | Morning brief and daily digest to Slack, memory upkeep, stuck-approval alerts, your own `@kind` jobs on `daily@08:00` / `every:3600` |
| **Models** | Ollama, Anthropic, OpenAI, Gemini, OpenRouter, OpenAI-compatible, `claude_cli`, demo; fallback chain; spend cap with local switch |
| **Voice & avatar** | faster-whisper, trainable wake word, follow-ups, ElevenLabs / Kokoro / system voice; LiveKit + HeyGen avatar with hard time caps |
| **Vision** | Local vision model over webcams and IP cameras, timed watches, photo alerts, smoke-alarm listener, `/vision/ask` for phone or glasses |
| **Google & files** | Gmail, Calendar, Drive (one-folder write guard), Sheets, Tasks; a file tidy-up agent that moves and logs but never deletes |
| **Interfaces** | Terminal, dashboard, Slack, Telegram, phone app, MCP server, OpenAI-compatible API, HTTP API, n8n workflows |
| **Coding agents** | Claude Code, Codex, Gemini CLI, Antigravity, Cursor, Ollama, with a scrubbed environment |
| **Skills** | Agent skills for graph workflows, good-enough search, ML basics, Rust, harness refining; a catalog of third-party skills |

Everything with what it needs: [docs/checklist.md](docs/checklist.md).

## How it fits together

```
 terminal  dashboard  Slack  Telegram  phone  voice  avatar  n8n  MCP  OpenAI API
      \         |        |       |        |      |      |      |    |    /
       +------------------------ router.handle(text) ---------------------+
          |            |               |              |              |
     approvals   coding agents   CrewAI crews    tool triggers   LangGraph planner
          |                      (departments)                   (LangChain tools)
          |
   review chain -> signed approval request -> Slack card / dashboard -> runs once, on time
```

Deeper: [architecture](docs/architecture.md) · [departments](docs/departments.md) ·
[social pipeline](docs/social-pipeline.md) · [review](docs/review.md) · [approvals](docs/approvals.md) ·
[memory](docs/memory.md)

## Security

- Keys live only in `~/.nymrax/.env`. Vault writes and the reviewer refuse text that looks like a key.
- Two tokens: an API token for apps, an owner token for decisions. Approvals are HMAC-signed and checked again before they run.
- Outward actions are gated in code with `@requires_approval`. Coding agents run with secrets stripped from their environment.
- The MCP server exposes read-only tools. Vault paths can't escape the vault.
- Report a problem: [SECURITY.md](SECURITY.md).

## Support the project

Nymrax is free under Apache-2.0. If it's useful to you, **star the repo**; it helps others find it.
[GitHub Sponsors](https://github.com/sponsors/Markus864) keeps it going, and paid setup help plus the
extended workflow and skills pack are in [docs/support.md](docs/support.md).

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). Third-party services, models and skills keep
their own terms.
