<div align="center">

<img src="docs/assets/banner.png" alt="Nymrax: your own AI company, on your own machine" width="100%">

# Nymrax

## Hire an entire AI company. Run it on your own computer.

Nineteen specialist agents in eleven departments research, write, plan, post, code and keep watch for you.
Every agent runs on the model you pick for its job, from free local models to Claude, GPT and Gemini.
Talk to it in Slack, from your phone, in the terminal, out loud, or face to face with a live avatar.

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

<sub>An example day. Each line is something Nymrax ships with.</sub>

## What it does for you

<table>
<tr>
<td width="50%" valign="top">

### Runs your social media
Marketing writes in your voice, a second model fact-checks it, and a scheduler spreads posts across
**YouTube, Instagram, Facebook, Threads, LinkedIn, X and TikTok** at collision-free times. It drafts
replies to new comments, pulls stats every day and rewrites its own voice profile from what worked.

</td>
<td width="50%" valign="top">

### Briefs you every morning
Calendar, unread mail, tasks, weather, the news you follow and anything that broke overnight,
written up and waiting in Slack. A digest closes the day.

</td>
</tr>
<tr>
<td valign="top">

### Works your inbox and files
Reads and summarizes Gmail, drafts replies in the thread, books meetings from "lunch with Sam
Thursday at 1", manages Google Tasks, reads and writes Drive and Sheets, and tidies a messy folder
with a full undo log.

</td>
<td valign="top">

### Codes through your agents
"ask claude / codex / gemini / agy / cursor to ..." hands the job to the coding agent already on
your machine, in a sandbox, and reports back what changed.

</td>
</tr>
<tr>
<td valign="top">

### Sees and hears
Watches your webcams and IP cameras with a local vision model, answers "is the garage door open?",
runs timed watches with photo alerts, and hears smoke alarms on a camera's microphone.

</td>
<td valign="top">

### Talks back
Wake word, follow-up questions and local Whisper speech recognition; replies in ElevenLabs,
Kokoro or your system voice. Or meet it as a live video avatar.

</td>
</tr>
<tr>
<td valign="top">

### Remembers everything
Hybrid RAG search over a markdown vault you can open in Obsidian, every conversation, and the
preferences you've told it. Write your rules once and every agent follows them.

</td>
<td valign="top">

### Researches, plans, advises
R&D, Legal, Finance, Sales, Security and IT crews turn a one-line goal into research, a plan or
a recommendation, using live tools: web search, news, your documents, your numbers.

</td>
</tr>
</table>

## One system, many minds

Nymrax is a multi-agent system. A router reads each request and sends it to the right worker:
a department crew, the planning agent, a specialist tool or one of your coding agents. Each kind of
work runs on the model you assign to it.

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

Run it all on one GPU for free, all in the cloud, or mix: local models for the crews and cameras, a
frontier model for the main agent, another vendor for review.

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
nymrax run         # server, dashboard, scheduler, Slack, voice and cameras
```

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

Free and open source under Apache-2.0. If Nymrax earns a spot on your machine, **give it a star** so
others can find it. [GitHub Sponsors](https://github.com/sponsors/Markus864) keeps it moving; paid
setup help and the extended skills pack are in [docs/support.md](docs/support.md).

<sub>Apache-2.0 · [LICENSE](LICENSE) · [NOTICE](NOTICE) · Third-party services, models and skills keep their own terms.</sub>
