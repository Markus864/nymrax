<div align="center">

<img src="docs/assets/banner.png" alt="Nymrax: hire an entire AI company, run it on your own machine" width="100%">

# Nymrax

## Hire an entire AI company. It works while you sleep.

Marketing, sales, research, legal, finance, security, engineering. Nineteen AI specialists in eleven
departments that write your content, run your social media, answer your inbox, ship your code and watch
your home, around the clock, on your own machine. Every agent runs on the best model for its job, from
free local models to Claude, GPT and Gemini. You run the company from Slack, your phone, your voice or a
live video call with your AI.

[**Quick start**](#quick-start) · [**Build yours with AI**](#build-yours-with-your-ai) · [**Docs**](https://markus864.github.io/nymrax) · [**Recipes**](docs/recipes.md)

![license](https://img.shields.io/badge/license-Apache--2.0-blue)
![python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)
![stack](https://img.shields.io/badge/CrewAI%20%C2%B7%20LangGraph%20%C2%B7%20LangChain-black)
![models](https://img.shields.io/badge/models-Ollama%20%C2%B7%20Claude%20%C2%B7%20GPT%20%C2%B7%20Gemini-7c3aed)
![platforms](https://img.shields.io/badge/runs%20on-Windows%20%7C%20macOS%20%7C%20Linux%20%7C%20Docker-lightgrey)

</div>

---

```text
07:00  Slack    Morning brief: 3 meetings, 2 emails that need you, rain after 4, AI news you follow.
08:15  You      "Marketing: a launch post for Friday, all platforms"
08:16  Nymrax   Seven drafts written, fact-checked by a second model, booked into today's posting slots.
11:15  Camera   Package at the front door. Photo attached.
13:00  You      "What did we decide about pricing in March?"
13:00  Nymrax   Pulled from your notes: $29 tier, annual discount 20%, decided 2026-03-14.
14:30  You      "ask codex to fix the failing date test in billing/"
14:41  Nymrax   Codex finished. 1 file changed, all tests pass.
18:00  Slack    Social stats: 4 posts live, LinkedIn leading. 3 replies drafted to new comments.
```

<sub>A Tuesday with Nymrax.</sub>

## Everything a team would do. None of the payroll.

<table>
<tr>
<td width="50%" valign="top">

### Runs your social media
A full content team on seven platforms: **YouTube, Instagram, Facebook, Threads, LinkedIn, X and
TikTok**. It writes in your voice, fact-checks every post with a second AI, schedules around the clock,
answers your comments and studies its own stats every night to get better at sounding like you.

</td>
<td width="50%" valign="top">

### Briefs you every morning
Wake up to your whole day in one Slack message: meetings, the emails that matter, tasks, weather,
the news you follow and anything that broke overnight. A digest closes the day.

</td>
</tr>
<tr>
<td valign="top">

### Clears your inbox and calendar
Summarizes Gmail, writes the replies, books "lunch with Sam Thursday at 1" straight onto your
calendar, runs your task list, works your Drive and Sheets, and cleans up the folder you've been
ignoring for a year.

</td>
<td valign="top">

### Ships your code
Say "ask codex to fix the billing test" from your phone. Nymrax hands it to Claude Code, Codex,
Gemini CLI, Antigravity or Cursor on your machine and tells you when it's done. Your whole fleet of
coding agents, one sentence away.

</td>
</tr>
<tr>
<td valign="top">

### Watches over your place
Every camera becomes a set of eyes that understands what it sees. Ask "is the garage door open?",
have it watch the driveway for the next hour, get the photo the moment something happens. It even
hears a smoke alarm through a camera's microphone.

</td>
<td valign="top">

### Talks like a person
Call it by name across the room and have a real back-and-forth conversation, with Whisper listening
and ElevenLabs speaking. Or video-call it and talk to your AI face to face.

</td>
</tr>
<tr>
<td valign="top">

### Never forgets
Every note, decision and conversation becomes searchable memory, a second brain you can open in
Obsidian. Tell it something once and every agent knows it from then on.

</td>
<td valign="top">

### Thinks with you
Give any department a one-line goal. R&D researches it, Legal reads the contract, Finance checks
the numbers, Sales writes the proposal, Security audits your setup. Real tools, real answers, in minutes.

</td>
</tr>
</table>

## One system, many minds

Under the hood, Nymrax orchestrates a whole fleet of AI. A router reads every request and hands it to
the right mind: a CrewAI department, the LangGraph agent, a reviewer, a vision model or one of your
coding agents. Every role runs on the model that's best at it, so you get frontier quality where it
counts and free local power everywhere else.

```
                        Slack · phone · terminal · voice · avatar · dashboard · Telegram · MCP · API
                                                     │
                                                  ROUTER
              ┌──────────────────┬───────────────────┼────────────────────┬──────────────────┐
     11 CrewAI departments   LangGraph agent    Review chain         Coding agents       Senses
     19 role agents          LangChain tools    independent models   Claude Code, Codex,  vision, voice,
     + Chief of Staff        on every service   + read-only CLIs     Gemini CLI, agy,     wake word,
       (hierarchical)        you connect                             Cursor, Ollama       cameras
              └──────────────────┴───────────────────┼────────────────────┴──────────────────┘
                                                     │
                     Memory: hybrid RAG over your vault · conversations · preferences
                     Scheduler: briefs, digests, posting slots, stats, upkeep
```

| Role | Who does it | Runs on (you choose) |
|---|---|---|
| **Main agent** | LangGraph loop with native tool calling, self-correction, sessions that survive restarts | Claude, GPT, Gemini, or Qwen and Llama on Ollama |
| **Departments** | 19 CrewAI role agents in 11 crews, plus a hierarchical Chief of Staff | A cheap or local model built for volume |
| **Review** | A second opinion on every post, reply, script and email, with failover to Codex, Claude or Gemini | A different vendor, so no model grades its own work |
| **Vision** | Camera descriptions, watches, picture and video-frame checks | Llava or Qwen-VL for detail, Moondream for fast polling |
| **Coding** | Real code changes in your repos | The agent CLIs already installed, each on its own plan |
| **Memory** | Embeddings for search across your notes | sentence-transformers or an Ollama embedding model |
| **Voice** | Speech in and out | faster-whisper locally; ElevenLabs, Kokoro or system voice |
| **Backup** | Takes over when a provider fails or the day's budget runs low | A fallback chain that ends on your local model |

Run the whole company on one gaming GPU for free. Go all-cloud for maximum power. Or mix them: local
models for the crews and cameras, a frontier model as the boss, another vendor checking its work.

## The departments

| | | |
|---|---|---|
| **Executive** · your chief of staff, briefs and priorities | **Marketing** · posts, captions, campaigns, your voice | **Sales** · leads, proposals, follow-ups |
| **Customer Success** · replies, feedback, community | **R&D** · research, tool comparisons, prototypes | **Legal** · contracts, terms, risk flags |
| **Finance** · spending, invoices, subscriptions | **Security** · risky settings, leaked keys, odd activity | **IT & Engineering** · code, servers, automations |
| **Agent Ops** · failures, costs, stuck jobs across the agents | **Embodiment** · voice, avatar, cameras | *your own* · add one in `config.yaml` |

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
nymrax demo        # the whole system on fake data, no keys needed
nymrax setup       # pick your models, connect your services
nymrax doctor      # checks every part you turned on
nymrax serve       # server, dashboard, scheduler, plus Slack, voice and cameras if turned on
```

Running models locally? Install [Ollama](https://ollama.com) and run `ollama pull llama3.1:8b` (the
default) before `nymrax setup`. Keys and tokens go in `~/.nymrax/.env`: `nymrax setup` asks for each one
in a hidden prompt, or paste them into that file yourself (`.env.example` lists every name). For Slack you
need a bot token and an app token (`SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`); [docs/integrations/slack.md](docs/integrations/slack.md)
makes the app from a manifest in two minutes.

Docker: `docker compose up -d` (add `--profile ollama` for local models, `--profile n8n` for
automations). Details in [docs/install.md](docs/install.md).

<details>
<summary><b>Try these</b></summary>

```bash
nymrax chat                                                         # talk to it
nymrax crew marketing "Three post ideas from this week's notes"     # put a department to work
nymrax crew cos "What needs my attention today?"                    # ask the chief of staff
nymrax brief                                                         # your morning brief, now
nymrax social status                                                 # today's posting plan
nymrax memory search "pricing decision"                              # search everything you know
nymrax model                                                         # switch models
```

</details>

## Build yours with your AI

Open this folder in Claude Code, Codex, Gemini CLI, Antigravity or Cursor and say:

> Build my Nymrax. Interview me first, then set it up for my accounts and give me the checklist.

Your agent reads [AGENTS.md](AGENTS.md), asks what you use, installs only what you need, connects
your accounts and builds whatever your setup is missing. The [recipes](docs/recipes.md) cover
self-repair, learning from videos, system stats, writer fallbacks, a network allowlist and any service
you use that isn't here yet. You end with a working system and your own checklist.

## Plugs into your stack

**Models:** Ollama, Anthropic, OpenAI, Gemini, OpenRouter, any OpenAI-compatible server, the Claude CLI ·
**Chat:** Slack, Telegram, web dashboard, phone app, terminal ·
**Google:** Gmail, Calendar, Drive, Sheets, Tasks ·
**Social:** YouTube, Instagram, Facebook, Threads, LinkedIn, X, TikTok (official APIs) ·
**Automation:** n8n workflows, MCP server for Claude Desktop and Cursor, OpenAI-compatible `/v1/chat/completions`, HTTP API ·
**Senses:** webcams, IP cameras, microphones, LiveKit avatar ·
**Memory:** Obsidian · **Agents:** Claude Code, Codex, Gemini CLI, Antigravity, Cursor

Everything with what it needs: [docs/checklist.md](docs/checklist.md) ·
Deeper: [architecture](docs/architecture.md), [departments](docs/departments.md),
[social pipeline](docs/social-pipeline.md), [memory](docs/memory.md), [models](docs/models.md)

## Built to be trusted with your accounts

Your keys stay in one file on your machine, and coding agents run with your secrets stripped out.
Details in [SECURITY.md](SECURITY.md).

## Support the project

Free and open source under Apache-2.0. If Nymrax just gave you a company, **give it a star** so
others can find it. [GitHub Sponsors](https://github.com/sponsors/Markus864) keeps it moving; paid
setup help and the extended skills pack are in [docs/support.md](docs/support.md).

<sub>Apache-2.0 · [LICENSE](LICENSE) · [NOTICE](NOTICE) · Third-party services, models and skills keep their own terms.</sub>
