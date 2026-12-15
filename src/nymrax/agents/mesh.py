"""Hand work to AI coding agents installed on this machine.

"ask claude to fix the failing test" or "have codex write a script that ..."
routes here. Each agent is a command-line tool run headless with the prompt
on standard input, inside ``agents.workdir`` (default ``<NYMRAX_HOME>/workspace``).

Supported out of the box (install whichever you use):

========  ===========================================================  ==========================
name      command                                                      install
========  ===========================================================  ==========================
claude    ``claude -p``                                                Claude Code
codex     ``codex exec --sandbox workspace-write --skip-git-repo-check -``  OpenAI Codex CLI
gemini    ``gemini -p``                                                Gemini CLI
agy       ``agy --print``                                              Antigravity CLI
cursor    ``cursor-agent -p``                                          Cursor CLI
ollama    ``ollama run <model>``                                       Ollama
========  ===========================================================  ==========================

Add or change an agent in ``config.yaml`` under ``agents.commands``::

    agents:
      commands:
        aider: {cmd: ["aider", "--message-file", "-"], stdin: true}
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from .. import config

DEFAULT_COMMANDS: dict[str, dict[str, Any]] = {
    "claude": {"cmd": ["claude", "-p"], "stdin": True},
    "codex": {"cmd": ["codex", "exec", "--sandbox", "workspace-write", "--skip-git-repo-check", "-"], "stdin": True},
    "gemini": {"cmd": ["gemini", "-p"], "stdin": False},
    "agy": {"cmd": ["agy", "--print"], "stdin": False},
    "cursor": {"cmd": ["cursor-agent", "-p"], "stdin": False},
    "ollama": {"cmd": ["ollama", "run", "{model}"], "stdin": True},
}
ALIASES = {"claude code": "claude", "antigravity": "agy", "cursor-agent": "cursor", "gpt": "codex"}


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


def run(agent: str, prompt: str, *, timeout: int = 900) -> dict[str, Any]:
    agent = ALIASES.get(agent.lower(), agent.lower())
    spec = commands().get(agent)
    if spec is None:
        return {"ok": False, "error": f"unknown agent '{agent}'. Known: {', '.join(commands())}"}
    enabled = config.load().get("agents.enabled") or list(DEFAULT_COMMANDS)
    if agent not in enabled and agent not in (config.load().get("agents.commands") or {}):
        return {"ok": False, "error": f"agent '{agent}' is turned off in config (agents.enabled)"}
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
                              encoding="utf-8", errors="replace", timeout=timeout, cwd=workdir())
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
