# Coding agents

Hand coding and file work to the AI agents installed on your machine:

> ask claude to add a dark mode to my notes site
> have codex write a script that renames my photos by date

| Name | Command it runs |
|---|---|
| `claude` | `claude -p --permission-mode acceptEdits` (prompt on stdin) |
| `codex` | `codex exec --sandbox workspace-write --skip-git-repo-check -` |
| `gemini` | `gemini --approval-mode auto_edit -p "<prompt>"` |
| `agy` | `agy --mode accept-edits --sandbox --print "<prompt>"` |
| `cursor` | `cursor-agent -p "<prompt>"` |
| `ollama` | `ollama run <your model>` |

Safety, in code: only your own surfaces can start an agent (not the API token, MCP or n8n). The flags above let
an agent edit files in its workspace but never skip permissions. It starts with a scrubbed environment: every
variable that looks like a key, token, secret or password, everything from Nymrax's own `.env` and all `NYMRAX_*`
settings are removed, except the sign-in variable that agent needs (for example `ANTHROPIC_API_KEY` for claude,
`OPENAI_API_KEY` for codex, `GEMINI_API_KEY` for gemini, `CURSOR_API_KEY` for cursor; each command can list its own
`env_allow`, and `agents.pass_env` adds more). A request to push, publish or deploy does not start the agent: it files a
`change_code` approval, and approving it runs the agent only if you set an `elevated_cmd` for it. This wording check
is a safety net; the real limit is the sandbox. `agents.enabled: []` means no agent at all.

`nymrax agents` shows which are installed. They run in `agents.workdir`
(default `~/.nymrax/workspace`). Some agents do nothing outside a folder they trust: make that
folder trusted in the agent first. Add your own:

```yaml
agents:
  workdir: ~/projects
  commands:
    aider: {cmd: ["aider", "--message-file", "-"], stdin: true}
```
