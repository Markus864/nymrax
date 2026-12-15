# Build it with your AI

Nymrax is meant to be finished by your own AI coding agent, because nobody's setup is the same.
Open the repo folder in the agent you use and paste:

> Build my Nymrax. Read AGENTS.md, interview me first, then set it up for my accounts, build
> anything I use that isn't covered, and give me the checklist at the end.

| Agent | Reads |
|---|---|
| Claude Code | `CLAUDE.md` (points to `AGENTS.md`) |
| Codex | `AGENTS.md` |
| Gemini CLI, Antigravity | `GEMINI.md` (points to `AGENTS.md`) |
| Cursor | `.cursor/rules/nymrax.mdc` |
| GitHub Copilot | `.github/copilot-instructions.md` |
| Anything else | tell it to read `AGENTS.md` |

What the agent will do:

1. Ask one round of questions: names, model, how you want to talk to it, which services, daily jobs, vault, machine.
2. Write an inventory: everything you named and what it will be used for (or why not).
3. Install only the extras you need and any programs they require.
4. Write `~/.nymrax/config.yaml`, leave `.env` for you to paste keys into, create your vault.
5. Walk you through each service's setup page and `nymrax connect`.
6. Build integrations for anything you use that Nymrax doesn't cover yet, with tests.
7. Optionally make it start with your computer.
8. Prove it: `nymrax doctor` clean, a real answer through each surface, one approval end to end, your checklist.

!!! tip "Keys"
    Paste keys into `~/.nymrax/.env` yourself or into the hidden prompt of `nymrax setup`.
    You never need to show a key to the agent.
