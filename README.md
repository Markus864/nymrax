<div align="center">

<img src="docs/assets/banner.png" alt="Nymrax: your own AI company, on your own machine" width="100%">

# Nymrax

**Your own AI company, running on your own machine.**

One assistant you can talk to from your terminal, a web dashboard, Slack, your phone, your voice
or a live video avatar. Behind it is a team of AI departments that draft, research and plan
for you. It hands coding jobs to the AI agents you already use, watches your cameras, remembers
everything in your own notes vault, and never posts, sends or spends without your OK.

[Quick start](#quick-start) · [Build it with your AI](#build-it-with-your-ai) · [What's inside](#whats-inside) · [Docs](https://markus864.github.io/nymrax) · [Checklist](docs/checklist.md)

![license](https://img.shields.io/badge/license-Apache--2.0-blue) ![python](https://img.shields.io/badge/python-3.10%2B-blue) ![platforms](https://img.shields.io/badge/runs%20on-Windows%20%7C%20macOS%20%7C%20Linux%20%7C%20Docker-lightgrey)

</div>

---

## Why Nymrax

- **Any model.** Ollama on your own GPU for free, or Claude, GPT, Gemini, OpenRouter, or any
  OpenAI-compatible server. Change it with one command. Use a cheap model for the departments
  and a stronger one for reviewing posts.
- **Approve-first by design.** Anything that leaves your machine (a post, an email, a payment,
  a deletion) becomes a request you approve from the dashboard, Slack or your phone. Posts get a
  second-model review before they even reach you. Requests expire; they never auto-approve.
- **Deterministic before clever.** "Weather in Denver", "check my email" and
  "approve apv-..." are matched by rules and run the real tool. The model only answers what no
  rule covers, and it cannot invent a tool result: Nymrax inserts real output into the chat.
- **Departments, not one chatbot.** Marketing, Sales, Customer Success, R&D, Legal, Finance,
  Security, IT and more, each with a team pipeline and a permission tier (execute, propose,
  read-only) enforced in code.
- **Your memory, your files.** Long-term memory is a folder of markdown notes you can open in
  Obsidian. Agents read your profile and house rules before they work.
- **Built to be rebuilt.** Hand this repo to your own AI coding agent. `AGENTS.md` tells it how to
  interview you, install only what you need, connect your accounts and fill any gaps.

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
| **Router** | One front door for every surface; approval commands, delegation, departments, tool triggers, then the model with one real tool hop |
| **Models** | Ollama, Anthropic, OpenAI, Gemini, OpenRouter, OpenAI-compatible, demo; daily spend cap with automatic stop |
| **Departments** | 11 built-in, custom ones in config, tiers enforced in code, outputs saved to the vault |
| **Approvals** | File-per-request queue in your vault, review gate for posts, expiry, idempotent execution |
| **Scheduler** | Morning briefing, weekly review, any `daily@08:00` / `weekly@mon@07:00` / `every:3600` job |
| **Memory** | Obsidian-compatible vault, profile and rules, wiki pages ranked first, daily logs |
| **Coding agents** | "ask claude / codex / gemini / agy / cursor / ollama to ..." |
| **Chat & voice** | Terminal, web dashboard, Slack (emoji approvals), phone app, voice loop (faster-whisper + ElevenLabs/Kokoro/system voice) |
| **Live avatar** | LiveKit + HeyGen LiveAvatar, hard time caps, always stopped |
| **Vision** | Webcams and IP cameras described by a local vision model, history, digest, change alerts; glasses/phone `/vision/ask` |
| **Google** | Gmail, Calendar, Drive, Sheets, Tasks with your own OAuth client |
| **Social (official APIs)** | YouTube, Facebook Page + Instagram, Threads, LinkedIn, X, TikTok; every post approved first |
| **Automation** | n8n client + importable workflow templates, MCP server for Claude Desktop/Cursor, news, web search |
| **Skills** | Agent skills for graph workflows, good-enough search, ML basics, Rust, harness refining and more; catalog of third-party skills |

Full list with what each needs: [docs/checklist.md](docs/checklist.md).

## How it fits together

```
 terminal  dashboard  Slack  phone  voice  avatar  n8n  MCP
     \         |        |      |      |      |      |    /
      +--------------- router.handle(text) ---------------+
        |           |             |              |
   approvals   departments    tool triggers    model (+1 real tool call)
        |           |             |
   approval queue  vault      integrations (Google, social, cameras, ...)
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
