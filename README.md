<div align="center">

<img src="docs/assets/banner.png" alt="Nymrax: your own AI company, on your own machine" width="100%">

# Nymrax

**Your own AI company. You give the orders, it does the work.**

Talk to it from your phone, your desk, Slack, out loud, or face to face with a live video avatar.
Behind it, a team of AI departments writes your posts, runs your social media, researches, plans
and keeps watch, and hands coding work to Claude Code, Codex or Gemini CLI.

Free and open source. Runs on your own computer with the AI model you pick, including free local ones.

[Try the demo](#quick-start) · [Build it with your AI](#build-it-with-your-ai) · [What's inside](#whats-inside) · [Docs](https://markus864.github.io/nymrax) · [Checklist](docs/checklist.md)

![license](https://img.shields.io/badge/license-Apache--2.0-blue) ![python](https://img.shields.io/badge/python-3.11%2B-blue) ![platforms](https://img.shields.io/badge/runs%20on-Windows%20%7C%20macOS%20%7C%20Linux%20%7C%20Docker-lightgrey)

</div>

---

## A day with Nymrax

- **Morning.** Your briefing is ready before your coffee: today's calendar, the emails that need
  you, and anything waiting for your OK.
- **Out and about.** You say "post about our launch." Marketing writes it, a second AI fact-checks
  it, and it lands on your phone ready to go out to Instagram, Facebook, Threads, LinkedIn and X.
- **At your desk.** "Ask Claude to fix the login bug." Nymrax hands the job to the coding agent you
  already use and brings back the result.
- **While you're busy.** A camera sees a delivery at the front door. You get a Slack message
  saying what it saw.
- **Evening.** "How did today's posts do?" It pulls the numbers from your platforms and answers in
  your terminal, on your phone or out loud.

## Your social media on autopilot

One pipeline from idea to posted, on seven platforms, through their official APIs.

| | |
|---|---|
| **Write** | Marketing drafts posts, captions and carousels in your voice, using your notes and house rules. |
| **Check** | A second model reviews every post (PASS, FIXED or HOLD). A held post never goes out. |
| **Publish** | YouTube uploads, Instagram photos, carousels and Reels, Facebook posts and videos, Threads, LinkedIn, X and TikTok. |
| **Engage** | Reads your YouTube comments and replies to comments on YouTube, Instagram, Facebook, Threads and X. |
| **Measure** | Views, likes and comments for your posts on each platform, whenever you ask. |
| **Schedule** | Daily drafting and news digests run on Nymrax's scheduler or the included n8n workflows. |

## Why people keep it running

- **Any AI, even a free one.** Run models on your own GPU with Ollama at no cost, or plug in
  Claude, GPT, Gemini, OpenRouter or any OpenAI-compatible server. Switch with `nymrax model`.
  Put a cheap model on daily chores and a strong one on reviewing your posts.
- **CrewAI departments.** Eleven departments (Marketing, Sales, Customer Success, R&D, Legal,
  Finance, Security, IT and more), each a CrewAI crew of specialist agents with their own tools,
  run as a sequential pipeline. A hierarchical Chief of Staff crew takes questions that span them.
  Limits are set in code: what a crew can act on depends on its tier, not on its prompt.
- **A LangGraph agent with real tools.** Everything else goes to a LangGraph agent loop that calls
  your tools through LangChain's native tool calling, checks every argument, recovers from its
  own mistakes, and remembers each conversation across restarts. Ask for your inbox, your
  calendar, the weather or your post stats and you get the real result.
- **RAG over your own notes.** Hybrid retrieval (embeddings plus keywords plus recency) over a
  markdown vault you can open in Obsidian, plus a memory of your preferences and past
  conversations. Write your house rules once and every agent follows them.
- **A morning brief in Slack.** A LangGraph briefing graph gathers your calendar, unread email,
  tasks, weather, news, pending approvals and anything that failed overnight, writes it up and
  posts it to Slack before you're up.
- **Voice, vision and a face.** Whisper (faster-whisper) with its own wake-word detector,
  follow-up conversation and optional clap-to-wake; spoken replies streamed from ElevenLabs with
  Kokoro and your system voice as fallbacks; cameras through OpenCV with timed watches and photo
  alerts, a camera audio listener that hears smoke alarms; and a live video avatar over LiveKit.
- **Plugs into your stack.** An MCP server so Claude Desktop, Cursor and other MCP apps can use its
  tools, an OpenAI-compatible `/v1/chat/completions` endpoint, an HTTP API, ready-made n8n
  workflows, Slack, Telegram, Gmail, Google Calendar, Drive, Sheets and Tasks.
- **Your AI builds your version.** Hand this repo to Claude Code, Codex, Gemini CLI or Cursor. It
  interviews you, installs only what you need, connects your accounts and builds anything missing.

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
nymrax demo        # see it work with fake data, no keys
nymrax setup       # pick your model, turn on integrations, paste keys (hidden)
nymrax doctor      # checks every part and tells you what to fix
nymrax chat        # talk in the terminal
nymrax serve       # API + dashboard at http://127.0.0.1:9101/dashboard/
```

Docker: `docker compose up -d` (add `--profile ollama` for a local model server,
`--profile n8n` for automations). See [docs/install.md](docs/install.md).

## Build it with your AI

Open this folder in Claude Code, Codex, Gemini CLI, Antigravity, Cursor or any coding agent and say:

> Build my Nymrax. Interview me first, then set it up for my accounts and give me the checklist.

The agent reads [AGENTS.md](AGENTS.md): it asks what you use, writes an inventory, installs only the
extras you need, walks you through each account, builds integrations Nymrax does not have yet,
and finishes with `nymrax doctor` clean and a personal `nymrax checklist`.

## What's inside

| Area | What you get |
|---|---|
| **Router** | One front door for every surface; approval commands, delegation, departments, tool triggers, then the planner |
| **Planner** | LangGraph agent loop: LangChain native tool calling, argument validation, self-correction, SQLite-checkpointed sessions |
| **Models** | Ollama, Anthropic, OpenAI, Gemini, OpenRouter, OpenAI-compatible, demo; daily spend cap with automatic stop |
| **Departments** | 11 CrewAI crews with their own tools, sequential pipelines, hierarchical chief of staff, tiers enforced in code |
| **Approvals** | File-per-request queue in your vault, review gate for posts, expiry, idempotent execution |
| **Scheduler** | LangGraph morning brief to Slack, daily digest, memory upkeep, stuck-action alerts, any `daily@08:00` / `weekly@mon@07:00` / `every:3600` job |
| **Memory** | Obsidian-compatible vault, hybrid RAG index (sentence-transformers or Ollama embeddings), conversation memory, remembered preferences, daily logs |
| **Coding agents** | "ask claude / codex / gemini / agy / cursor / ollama to ..." |
| **Chat & voice** | Terminal, web dashboard, Slack (emoji approvals), Telegram, phone app, OpenAI-compatible API, voice with wake word and follow-ups (faster-whisper + ElevenLabs/Kokoro/system voice) |
| **Live avatar** | LiveKit + HeyGen LiveAvatar, hard time caps, always stopped |
| **Vision** | Webcams and IP cameras described by a local vision model, timed watches with a pixel-change gate, photo alerts, smoke-alarm listener, history, digest; glasses/phone `/vision/ask` |
| **Google** | Gmail, Calendar, Drive, Sheets, Tasks with your own OAuth client; file tidy-up agent for a folder you choose |
| **Social (official APIs)** | YouTube, Facebook Page + Instagram, Threads, LinkedIn, X, TikTok; every post approved first |
| **Automation** | n8n client + importable workflow templates, MCP server for Claude Desktop/Cursor, news, web search |
| **Skills** | Agent skills for graph workflows, good-enough search, ML basics, Rust, harness refining and more; catalog of third-party skills |

Full list with what each needs: [docs/checklist.md](docs/checklist.md).

## How it fits together

```
 terminal  dashboard  Slack  Telegram  phone  voice  avatar  n8n  MCP  OpenAI API
      \         |        |       |        |      |      |      |    |    /
       +------------------------ router.handle(text) ---------------------+
          |            |               |              |              |
     approvals   coding agents   CrewAI crews    tool triggers   LangGraph planner
          |                      (departments)                   (LangChain tools)
   approval queue  <-- outward tools only ever file requests here
          |
   you approve  ->  the gated action runs once
```

## Safety

- Secrets live only in `~/.nymrax/.env` (mode 600). Vault writes refuse text that looks like a key.
- The HTTP API needs a bearer token; without one it only answers local calls.
- Outward actions are gated in code (`@requires_approval`), not by prompt.
- Spend cap per day; departments in the `propose` tier can only file recommendations.
- See [SECURITY.md](SECURITY.md) to report a problem.

## Support the project

Nymrax is free under Apache-2.0. If it saves you time:
[GitHub Sponsors](https://github.com/sponsors/Markus864). Paid setup help and the extended
workflow and skills pack are listed in [docs/support.md](docs/support.md).

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). Third-party services, models and skills
keep their own terms.
