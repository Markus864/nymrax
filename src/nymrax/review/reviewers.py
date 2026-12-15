"""The reviewers a review can ask, in order: model providers and installed coding-agent CLIs.

``review.reviewers`` is a list of entries:

* ``model``                       the review model (``model.review_provider`` / ``review_name``, else the main model)
* ``model:<provider>[/<model>]``  one specific provider, for example ``model:openai/gpt-4o``
* ``codex`` / ``claude`` / ``gemini`` / ``agy`` (or ``agent:<name>``)   a CLI agent started READ-ONLY

CLI reviewers are never started with the edit-capable commands of ``agents/mesh.py``. Each has its own
read-only command (below, or yours under ``review.agent_commands``), runs in an empty temporary folder with
a scrubbed environment and only if the agent is enabled in ``agents.enabled``. An agent with no read-only
command is skipped. Nothing here puts the text under review on a command line except where the CLI offers no
other way (and then a long text is refused, never cut).
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Sequence

from .. import config
from . import health

ARG_PROMPT_LIMIT = 20000

# Read-only commands. {out} is a temp file for the final answer; {tools} comes from the review settings.
READONLY_COMMANDS: dict[str, dict[str, Any]] = {
    "codex": {"cmd": ["codex", "exec", "--skip-git-repo-check", "-s", "read-only", "--ephemeral", "-o", "{out}", "-"],
              "stdin": True, "out_file": True, "image_flag": "--image",
              "env_allow": ["OPENAI_API_KEY", "CODEX_API_KEY"]},
    "claude": {"cmd": ["claude", "-p", "--output-format", "text", "--no-session-persistence", "--strict-mcp-config",
                       "--disable-slash-commands", "--setting-sources", "project", "--tools", "{tools}"],
               "stdin": True, "tools": True, "add_dir": True,
               "env_allow": ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"]},
    "gemini": {"cmd": ["gemini", "--approval-mode", "plan", "--skip-trust", "-p", "Follow the instructions on standard input."],
               "stdin": True, "env_allow": ["GEMINI_API_KEY", "GOOGLE_API_KEY"]},
    "agy": {"cmd": ["agy", "--mode", "plan", "--sandbox", "--print"], "stdin": False, "cwd": "workspace",
            "env_allow": ["GEMINI_API_KEY", "GOOGLE_API_KEY"]},
}


class ReviewerError(RuntimeError):
    """This reviewer could not give a usable answer (the next one is tried)."""


class ReviewerLimit(ReviewerError):
    """This reviewer is out of quota; ``wait`` seconds until it is worth asking again."""

    def __init__(self, msg: str, wait: float):
        super().__init__(msg)
        self.wait = wait


def _scrub(text: str) -> str:
    from ..approvals.gate import _SECRET_SHAPES

    return _SECRET_SHAPES.sub("[hidden]", re.sub(r"\s+", " ", text or "")).strip()[:240]


class Reviewer:
    key = ""
    can_see_images = False

    def ask(self, system: str, prompt: str, *, images: Sequence[Path] = (), timeout: float = 120) -> str:
        raise NotImplementedError

    def external(self) -> bool:
        """True when what is sent leaves this machine's local models (so vault rules may be withheld)."""
        return True


class ModelReviewer(Reviewer):
    can_see_images = True

    def __init__(self, provider: str = "", model: str = ""):
        self.provider, self.model = provider, model
        self.key = "model" + (f":{provider}" + (f"/{model}" if model else "") if provider else "")

    def external(self) -> bool:
        from ..memory import vault

        if self.provider:
            from ..models import providers

            base = providers.CATALOG[self.provider].default_base_url if self.provider in providers.CATALOG else ""
            return not vault._is_local_model(self.provider, base)
        return vault.cloud_blocked(("review",))

    def ask(self, system: str, prompt: str, *, images: Sequence[Path] = (), timeout: float = 120) -> str:
        from .. import models

        kw: dict[str, Any] = {"system": system, "purpose": "review", "temperature": 0.0, "agent_id": "review",
                              "timeout": timeout, "fallback": False}
        if self.provider:
            kw["provider"] = self.provider
            if self.model:
                kw["model"] = self.model
        if images:
            kw["images"] = [str(i) for i in images]
        try:
            return models.chat(prompt, **kw)
        except models.ModelError as exc:
            if isinstance(exc, models.SpendCapError) or health.looks_like_limit(str(exc)):
                raise ReviewerLimit(f"{self.key}: {_scrub(str(exc))}", health.limit_wait(str(exc))) from None
            raise ReviewerError(f"{self.key}: {_scrub(str(exc))}") from None


def readonly_command(name: str) -> dict[str, Any] | None:
    custom = (config.load().get("review.agent_commands") or {}).get(name)
    return custom if isinstance(custom, dict) and custom.get("cmd") else READONLY_COMMANDS.get(name)


class AgentReviewer(Reviewer):
    def __init__(self, name: str):
        self.name = name
        self.key = name

    @property
    def can_see_images(self) -> bool:  # type: ignore[override]
        spec = readonly_command(self.name) or {}
        return bool(spec.get("image_flag") or spec.get("add_dir"))

    def _enabled(self) -> bool:
        from ..agents import mesh

        raw = config.load().get("agents.enabled")
        enabled = list(mesh.DEFAULT_COMMANDS) if raw is None else [str(x).lower() for x in raw]
        return self.name in enabled

    def ask(self, system: str, prompt: str, *, images: Sequence[Path] = (), timeout: float = 120) -> str:
        from ..agents import mesh

        spec = readonly_command(self.name)
        if spec is None:
            raise ReviewerError(f"{self.name}: no read-only command is defined for it (see review.agent_commands)")
        if not self._enabled():
            raise ReviewerError(f"{self.name}: turned off in agents.enabled")
        if images and not self.can_see_images:
            raise ReviewerError(f"{self.name}: cannot look at pictures")
        if config.load().demo:
            return '{"verdict": "PASS", "issues": [], "fixed": null, "checked": ["demo"]}'
        exe = shutil.which(spec["cmd"][0])
        if exe is None:
            raise ReviewerError(f"{self.name}: '{spec['cmd'][0]}' is not installed or not on PATH")
        full = system + "\n\n" + prompt
        use_stdin = bool(spec.get("stdin", True))
        if not use_stdin and len(full) > ARG_PROMPT_LIMIT:
            raise ReviewerError(f"{self.name}: the text is too long for this agent (it only takes it on the command line)")
        tools = ["Read"] if images else []
        if config.load().get("review.web"):
            tools += ["WebSearch", "WebFetch"]
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "answer.txt"
            cmd = [exe]
            for part in spec["cmd"][1:]:
                cmd.append(part.replace("{out}", str(out_path)).replace("{tools}", ",".join(tools)))
            if spec.get("image_flag"):
                at = cmd.index("-") if "-" in cmd else len(cmd)
                for img in images:
                    cmd[at:at] = [spec["image_flag"], str(img)]
                    at += 2
            if spec.get("add_dir") and images:
                for d in sorted({str(Path(i).parent) for i in images}):
                    cmd += ["--add-dir", d]
                full += "\n\nThe pictures are these files. Open every one with the Read tool before you judge:\n" \
                    + "\n".join(str(i) for i in images)
            if not use_stdin:
                cmd.append(full)
            cwd = str(mesh.workdir()) if spec.get("cwd") == "workspace" else tmp
            try:
                proc = subprocess.run(cmd, input=full if use_stdin else None, capture_output=True, text=True,
                                      encoding="utf-8", errors="replace", timeout=timeout, cwd=cwd,
                                      env=mesh.scrubbed_env(spec.get("env_allow") or ()))
            except subprocess.TimeoutExpired:
                raise ReviewerError(f"{self.name}: timed out after {int(timeout)}s") from None
            except OSError as exc:
                raise ReviewerError(f"{self.name}: could not start ({exc.__class__.__name__})") from None
            raw = ""
            if spec.get("out_file") and out_path.exists():
                raw = out_path.read_text(encoding="utf-8", errors="replace")
            raw = raw or (proc.stdout or "")
        err = proc.stderr or ""
        if health.looks_like_limit(err + " " + raw[:400]) and '"verdict"' not in raw.lower() \
                and "verdict:" not in raw.lower():
            raise ReviewerLimit(f"{self.name}: hit its usage limit", health.limit_wait(err + raw))
        if not raw.strip():
            raise ReviewerError(f"{self.name}: returned nothing ({_scrub(err[-160:])})")
        return raw


def make(entry: str) -> Reviewer:
    e = str(entry).strip()
    low = e.lower()
    if low == "model":
        return ModelReviewer()
    if low.startswith("model:"):
        prov, _, mod = e[6:].partition("/")
        return ModelReviewer(prov.strip(), mod.strip())
    return AgentReviewer(low.removeprefix("agent:").strip())


def build_chain(kind: str = "text") -> list[Reviewer]:
    """The configured reviewers. ``kind`` is ``text`` or ``picture`` (``review.picture.reviewers``)."""
    s = config.load()
    if kind == "picture":
        raw = s.get("review.picture.reviewers")
        if raw is None:
            raw = ["model"] if s.demo else []
    else:
        raw = s.get("review.reviewers")
        if raw is None:
            raw = ["model"]
    if isinstance(raw, str):
        raw = [raw]
    out: list[Reviewer] = []
    for entry in raw or []:
        if str(entry).strip():
            out.append(make(str(entry)))
    return out
