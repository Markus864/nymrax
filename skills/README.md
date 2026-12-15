# Nymrax skills

A **skill** is a folder with a `SKILL.md` file. The file starts with a short header (the skill's
`name` and a `description` that says when to use it), and the rest is plain instructions your AI
coding agent follows. A skill can also carry helper files next to it (a script, examples).
The format is the open agent-skills standard (agentskills.io), so the same folder works in
Claude Code, Codex and other agents.

The agent reads only the header of every skill at the start. It opens the full instructions
when your request matches the description. So a skill costs almost nothing until it is needed.

## What is included

| Skill | What it does |
| --- | --- |
| `graph-engineering` | Decide when a multi-step agent job should be a graph (steps, routes, saved state, human approval) instead of one model in a loop, and how to build it. |
| `np-hard-good-enough` | Spot problems that blow up when you try every combination, and solve them with a fast checker plus a good-enough search and a stop rule. |
| `ml-from-scratch` | Core machine learning explained and coded from scratch, plus which method to pick for a job. |
| `rust-when-and-how` | When a job should move from Python to Rust (profile first, port only the hot function) and how to build it. |
| `harness-refine` | Make a skill or prompt better from its own runs: practice tasks, a checker, tested edits, kept only if they win on held-out tasks. Includes `refine.py` and a worked example. |
| `vault-write` | Write markdown into an Obsidian vault safely: UTF-8 with no BOM, LF endings, owner sections kept, backup first. |
| `prod-verify` | Check a change through its real entry point, read-only first, before you say it works or take an outward action. |
| `safe-commit` | Careful git commits: read the diff, stage only named files, no secrets, push only when the owner says so. |
| `nymrax-restart` | Restart the Nymrax server on Windows, macOS or Linux, stop only the right process, and confirm `/health`. |
| `nymrax-add-job` | Add a scheduled department job with `nymrax work add`, check it landed correctly, and test it once with `nymrax work tick`. |

A longer list, including third-party skills we also used and where to get them, is in
[`../docs/skills-catalog.md`](../docs/skills-catalog.md).

## Install

Copy (or link) a skill's whole folder into the place your agent looks for skills. Linking is
better: you edit one copy and every agent sees the change. Replace `<repo>` with the path to this
repository and `<name>` with a skill folder such as `prod-verify`.

### Claude Code

- For one project: `.claude/skills/<name>/` inside that project.
- For every project: `~/.claude/skills/<name>/`.

```bash
# macOS / Linux
mkdir -p ~/.claude/skills && ln -s <repo>/skills/<name> ~/.claude/skills/<name>
# install all of them
for d in <repo>/skills/*/; do ln -sfn "$d" ~/.claude/skills/$(basename "$d"); done
```
```powershell
# Windows PowerShell (a junction needs no admin rights)
New-Item -ItemType Directory -Force "$HOME\.claude\skills" | Out-Null
New-Item -ItemType Junction -Path "$HOME\.claude\skills\<name>" -Target "<repo>\skills\<name>"
```
Or simply copy the folder. Restart the Claude Code session; type `/skills` to see the list.

### Codex

Folder: `~/.codex/skills/<name>/`. Use the same `ln -s` or junction as above with that target.
Codex reads `AGENTS.md` from your project as well, so rules written there apply to anything
Codex does, skills included.

### Antigravity

Folder: `.agents/skills/<name>/` inside your workspace. Make sure the workspace is one
Antigravity trusts, or it will not load anything from it.

### Gemini CLI

Folder: `.gemini/skills/<name>/` in your project, or `~/.gemini/skills/<name>/` for every project.
If your Gemini CLI version does not list skills, put the text of the `SKILL.md` into `GEMINI.md`
(project root) under a heading for that skill.

### Cursor

Cursor uses rules instead of skill folders. Make one rule per skill: create
`.cursor/rules/<name>.mdc` that starts with

```
---
description: <copy the description line from the skill's SKILL.md>
alwaysApply: false
---
```

and then paste the body of the `SKILL.md` (everything after its own header) below it. Helper
files such as `refine.py` can stay in a normal folder in your project; mention their path in the rule.

### Any other agent

If it can read files, tell it in its instructions file (`AGENTS.md`, `CLAUDE.md`, the system prompt)
where the skills folder is and to read a skill's `SKILL.md` when the description matches the task.

## Check that it worked

Ask your agent: "What skills do you have?" or give it a task that matches one, for example
"Restart the Nymrax server" (that should open `nymrax-restart`). If it does not know the skill,
the folder is in the wrong place, or the session needs a restart.

## Write your own

Make a folder with a `SKILL.md`:

```
---
name: my-skill
description: One or two sentences. Say what it does AND when to use it. The agent decides from this line alone.
---

# My skill
Step-by-step instructions, rules, and examples.
```

Keep the name in lowercase letters and hyphens, matching the folder name. Put long reference
material or scripts in extra files in the same folder and point to them from the `SKILL.md`.
Never put passwords, tokens or personal details inside a skill, since skills are meant to be shared.
