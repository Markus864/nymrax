"""Hand work to AI coding agents installed on this machine.

"ask claude to fix the failing test" or "have codex write a script that ..."
routes here. Each agent is a command-line tool run headless with the prompt
on standard input, inside ``agents.workdir`` (default ``<NYMRAX_HOME>/workspace``).

Supported out of the box (install whichever you use):

========  ==================================================================  ==========================
name      command                                                             install
========  ==================================================================  ==========================
claude    ``claude -p --permission-mode acceptEdits``                         Claude Code
codex     ``codex exec --sandbox workspace-write --skip-git-repo-check -``    OpenAI Codex CLI
gemini    ``gemini --approval-mode auto_edit -p``                             Gemini CLI
agy       ``agy --mode accept-edits --sandbox --print``                       Antigravity CLI
cursor    ``cursor-agent -p``                                                 Cursor CLI
ollama    ``ollama run <model>``                                              Ollama
========  ==================================================================  ==========================

Safety, in code:

* **Owner only.** The router only starts an agent for the owner's own surfaces (terminal, dashboard,
  Slack, phone, voice). The HTTP API token, MCP clients and n8n never can.
* **Edits inside the workspace, nothing else.** The default flags let an agent edit files in
  ``agents.workdir`` but not run arbitrary shell commands outside its sandbox (each CLI's own
  workspace-write / accept-edits mode). Nothing here uses a "skip all permissions" flag.
* **No secrets in its environment.** The agent starts with a scrubbed environment: every variable
  whose name looks like a key, token, secret or password, everything Nymrax loaded from its own
  ``.env`` and every ``NYMRAX_*`` variable is removed, except the few variables that agent needs to sign in
  (``env_allow``, listed per agent below) and anything you list under ``agents.pass_env``.
* **Push and deploy wait for you.** A request that asks the agent to push, publish, release or deploy
  does not start the agent: it files a ``change_code`` approval. Approving it runs the agent only if you
  configured an ``elevated_cmd`` for it; otherwise the approval just records your go-ahead and you push
  yourself after reading the diff. (The wording match is a safety net, not a guarantee: the real limit
  is the sandbox flags above.)
* ``agents.enabled: []`` turns every agent off.

Add or change an agent in ``config.yaml`` under ``agents.commands``::

    agents:
      commands:
        aider: {cmd: ["aider", "--message-file", "-"], stdin: true}
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .. import config
from ..approvals.gate import requires_approval

DEFAULT_COMMANDS: dict[str, dict[str, Any]] = {
    # env_allow: the sign-in variables that CLI needs. Everything else secret-looking is removed.
    "claude": {"cmd": ["claude", "-p", "--permission-mode", "acceptEdits"], "stdin": True,
               "env_allow": ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"]},
    "codex": {"cmd": ["codex", "exec", "--sandbox", "workspace-write", "--skip-git-repo-check", "-"], "stdin": True,
              "env_allow": ["OPENAI_API_KEY", "CODEX_API_KEY"]},
    "gemini": {"cmd": ["gemini", "--approval-mode", "auto_edit", "-p"], "stdin": False,
               "env_allow": ["GEMINI_API_KEY", "GOOGLE_API_KEY"]},
    "agy": {"cmd": ["agy", "--mode", "accept-edits", "--sandbox", "--print"], "stdin": False,
            "env_allow": ["GEMINI_API_KEY", "GOOGLE_API_KEY"]},
    "cursor": {"cmd": ["cursor-agent", "-p"], "stdin": False, "env_allow": ["CURSOR_API_KEY"]},
    "ollama": {"cmd": ["ollama", "run", "{model}"], "stdin": True, "env_allow": []},
}
ALIASES = {"claude code": "claude", "antigravity": "agy", "cursor-agent": "cursor", "gpt": "codex"}

# Names that look like a credential. (Not "PWD": that is the current folder.)
_SECRETISH = re.compile(r"(KEY|TOKEN|SECRET|PASSW|CREDENTIAL|PRIVATE|COOKIE|AUTH)", re.I)
# Asking an agent to publish things is outward: it waits for approval instead of running.
_PUSH_DEPLOY = re.compile(
    r"\b(git\s+push|force[- ]?push|push\s+(?:it|this|that|them|these|those|the|my|our|all|everything|changes?|code|"
    r"commits?|branch|to|upstream|origin|main|master)\b|npm\s+publish|pip\s+upload|twine\s+upload|cargo\s+publish|"
    r"docker\s+push|deploy(?:ing|ment)?\b|release\s+(?:it|this|to|a|the|v?\d)|publish\s+(?:it|this|to|the|a|my)|"
    r"ship\s+(?:it|this|to)|kubectl\s+apply|terraform\s+apply|rollout)\b", re.I)


def commands() -> dict[str, dict[str, Any]]:
    custom = config.load().get("agents.commands") or {}
    return {**DEFAULT_COMMANDS, **custom}


def workdir() -> Path:
    raw = (config.load().get("agents.workdir") or "").strip()
    p = Path(raw).expanduser() if raw else config.load().root / "workspace"
    p.mkdir(parents=True, exist_ok=True)
    return p


def available() -> dict[str, bool]:
    return {name: shutil.which(spec["cmd"][0]) is not None for name, spec in commands().items()}


def _enabled_agents() -> list[str]:
    """``agents.enabled``. Only a missing setting means "all the defaults"; an empty list means none."""
    raw = config.load().get("agents.enabled")
    return list(DEFAULT_COMMANDS) if raw is None else [str(x).lower() for x in raw]


def _dotenv_names() -> set[str]:
    path = config.home() / ".env"
    names: set[str] = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                names.add(line.partition("=")[0].strip().removeprefix("export ").strip())
    return names


def scrubbed_env(allow: list[str] | tuple[str, ...] = ()) -> dict[str, str]:
    """The environment an agent gets: no keys, tokens, secrets or passwords, nothing from Nymrax's own
    .env and no NYMRAX_* settings, except the variables in ``allow`` (that agent's own sign-in)
    and ``agents.pass_env``."""
    keep = {a.upper() for a in allow} | {str(x).upper() for x in (config.load().get("agents.pass_env") or [])}
    from_dotenv = {n.upper() for n in _dotenv_names()}
    out: dict[str, str] = {}
    for name, value in os.environ.items():
        up = name.upper()
        if up in keep:
            out[name] = value
            continue
        if up.startswith("NYMRAX_") or up in from_dotenv or _SECRETISH.search(up):
            continue
        out[name] = value
    return out


def asks_to_publish(prompt: str) -> bool:
    return bool(_PUSH_DEPLOY.search(prompt or ""))


def run(agent: str, prompt: str, *, timeout: int = 900) -> dict[str, Any]:
    agent = ALIASES.get(agent.lower(), agent.lower())
    spec = commands().get(agent)
    if spec is None:
        return {"ok": False, "error": f"unknown agent '{agent}'. Known: {', '.join(commands())}"}
    enabled = _enabled_agents()
    if not enabled:
        return {"ok": False, "error": "coding agents are turned off in config (agents.enabled is empty)"}
    if agent not in enabled and agent not in (config.load().get("agents.commands") or {}):
        return {"ok": False, "error": f"agent '{agent}' is turned off in config (agents.enabled)"}
    if asks_to_publish(prompt):
        filed = delegate_with_approval(agent, prompt)
        if isinstance(filed, dict) and filed.get("status") == "pending_approval":
            return {"ok": True, "agent": agent, "queue_id": filed["queue_id"],
                    "output": f"That asks {agent} to push, publish or deploy, so I filed it for your approval "
                              f"({filed['queue_id']}). Say `approve {filed['queue_id']}` to go ahead. "
                              "Nothing has run."}
        return {"ok": False, "agent": agent, "error": filed.get("summary", "not queued") if isinstance(filed, dict)
                else "not queued"}
    return _run(agent, spec, prompt, timeout=timeout)


@requires_approval("change_code", name="nymrax.agents.mesh.delegate",
                   summary=lambda agent, prompt, **_: f"Let {agent} work on a task that pushes or deploys: {prompt[:100]}")
def delegate_with_approval(agent: str, prompt: str) -> dict[str, Any]:
    """Runs only after the owner approves. With no ``elevated_cmd`` configured the agent is NOT started:
    the approval records the go-ahead and the owner pushes after reading the diff."""
    spec = commands().get(agent) or {}
    if not spec.get("elevated_cmd"):
        return {"ok": True, "note": "approved; no elevated_cmd is configured for this agent, so nothing was run. "
                                    "Review the agent's changes and push them yourself."}
    return _run(agent, {**spec, "cmd": spec["elevated_cmd"]}, prompt, timeout=900)


def _run(agent: str, spec: dict[str, Any], prompt: str, *, timeout: int) -> dict[str, Any]:
    if config.load().demo:
        return {"ok": True, "agent": agent, "output": f"[demo] {agent} would work on: {prompt[:120]}"}
    exe = shutil.which(spec["cmd"][0])
    if exe is None:
        return {"ok": False, "error": f"'{spec['cmd'][0]}' is not installed or not on PATH"}
    model = config.load().get("model.name") or "llama3.1:8b"
    cmd = [exe] + [part.replace("{model}", model) for part in spec["cmd"][1:]]
    use_stdin = bool(spec.get("stdin", True))
    if not use_stdin:
        cmd.append(prompt)
    try:
        proc = subprocess.run(cmd, input=prompt if use_stdin else None, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout, cwd=workdir(),
                              env=scrubbed_env(spec.get("env_allow") or ()))
    except subprocess.TimeoutExpired:
        return {"ok": False, "agent": agent, "error": f"timed out after {timeout}s"}
    out = (proc.stdout or "").strip()
    if proc.returncode != 0 and not out:
        return {"ok": False, "agent": agent, "error": (proc.stderr or "").strip()[-800:] or f"exit {proc.returncode}"}
    if not out:
        # Some agents silently do nothing when started outside a trusted folder.
        return {"ok": False, "agent": agent,
                "error": "the agent returned nothing; check that agents.workdir is a folder it trusts"}
    return {"ok": True, "agent": agent, "output": out}
