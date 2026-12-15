# Coding agents

Hand coding and file work to the AI agents installed on your machine:

> ask claude to add a dark mode to my notes site
> have codex write a script that renames my photos by date

| Name | Command it runs |
|---|---|
| `claude` | `claude -p` (prompt on stdin) |
| `codex` | `codex exec --sandbox workspace-write --skip-git-repo-check -` |
| `gemini` | `gemini -p "<prompt>"` |
| `agy` | `agy --print "<prompt>"` |
| `cursor` | `cursor-agent -p "<prompt>"` |
| `ollama` | `ollama run <your model>` |

`nymrax agents` shows which are installed. They run in `agents.workdir`
(default `~/.nymrax/workspace`). Some agents do nothing outside a folder they trust: make that
folder trusted in the agent first. Add your own:

```yaml
agents:
  workdir: ~/projects
  commands:
    aider: {cmd: ["aider", "--message-file", "-"], stdin: true}
```
