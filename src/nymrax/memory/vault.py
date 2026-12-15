"""Long-term memory in a plain markdown vault (works with Obsidian).

Layout (created by ``nymrax setup`` from ``vault-template/``)::

    vault/
      00-Inbox/            quick notes, things to sort later
      01-Projects/         one folder per project, PROJECT.md holds its state
      02-Systems/          how your setup works (machines, services, accounts - no secrets)
      03-SOPs/             step-by-step procedures
      04-Decisions/        DECISION_*.md - choices you made and why
      05-Departments/      what each department learned
      07-Agent-Memory/     PROFILE.md (who you are), RULES.md (how agents must work), per-agent notes
      10-Wiki/             compiled topic pages (agents keep these current)
      11-Logs/             daily logs written by Nymrax
      20-Output/           reports, drafts and anything else agents produce
      Approvals/           the approval queue (see nymrax.approvals)

Rules for every write: UTF-8 without BOM, LF line endings, never overwrite a
section the owner wrote (sections between ``<!-- owner -->`` and
``<!-- /owner -->`` are preserved), never store secrets.
"""
from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from .. import config

PROFILE = "07-Agent-Memory/PROFILE.md"
RULES = "07-Agent-Memory/RULES.md"
_OWNER = re.compile(r"<!-- owner -->.*?<!-- /owner -->", re.S)
_SECRET_HINT = re.compile(r"(api[_-]?key|secret|token|password)\s*[:=]\s*\S{8,}", re.I)


def root() -> Path:
    return config.load().vault_dir


def resolve_inside(rel: str | Path) -> Path:
    """The absolute path of a vault-relative note, refusing anything that lands outside the vault
    (``..``, absolute paths, drive letters, symlinks pointing out). Raises ValueError."""
    base = root().resolve()
    text = str(rel)
    # Drive letters and ".." are refused on every OS, also when written with backslashes.
    if re.match(r"^[A-Za-z]:", text) or ".." in re.split(r"[\\/]+", text):
        raise ValueError(f"refused: {text!r} is outside the vault")
    try:
        target = (base / rel).resolve()
    except (OSError, ValueError) as exc:
        raise ValueError(f"not a usable vault path: {rel!r}") from exc
    if target != base and base not in target.parents:
        raise ValueError(f"refused: {str(rel)!r} is outside the vault")
    return target


# ---------------------------------------------------------------- notes going to cloud models
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def _is_local_model(provider: str, base_url: str) -> bool:
    if provider == "demo":
        return True
    if provider in {"ollama", "openai_compatible"}:
        return (urlparse(base_url or "").hostname or "") in _LOOPBACK
    return False


def cloud_blocked(purposes: tuple[str, ...] = ("main", "crew")) -> bool:
    """True when notes from the vault must NOT go into a prompt: ``memory.send_to_cloud`` is false and
    any model that would receive the prompt (main, crew; review for the reviewer) is not local."""
    if config.load().get("memory.send_to_cloud", True) is not False:
        return False
    from ..models import providers

    for purpose in purposes:
        try:
            provider, _name, base_url = providers.resolve(purpose)
        except Exception:  # noqa: BLE001 - when in doubt, treat it as cloud
            return True
        if not _is_local_model(provider, base_url):
            return True
    return False


def read_for_prompt(rel: str, purposes: tuple[str, ...] = ("main", "crew")) -> str:
    """:func:`read` for text that is about to go into a model prompt: empty when notes may not go to the cloud."""
    return "" if cloud_blocked(purposes) else read(rel)


def read(rel: str) -> str:
    p = resolve_inside(rel)
    return p.read_text(encoding="utf-8-sig") if p.exists() else ""


def write(rel: str, text: str, *, keep_owner_sections: bool = True) -> Path:
    if _SECRET_HINT.search(text):
        raise ValueError("refusing to write something that looks like a secret into the vault")
    p = resolve_inside(rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    if keep_owner_sections and p.exists():
        old_owner = _OWNER.findall(p.read_text(encoding="utf-8-sig"))
        if old_owner and not _OWNER.search(text):
            text = text.rstrip("\n") + "\n\n" + "\n\n".join(old_owner) + "\n"
    p.write_text(text.replace("\r\n", "\n"), encoding="utf-8", newline="\n")
    return p


def append(rel: str, text: str) -> Path:
    existing = read(rel)
    sep = "" if not existing or existing.endswith("\n") else "\n"
    return write(rel, existing + sep + text.rstrip("\n") + "\n")


def log(line: str, *, source: str = "nymrax") -> Path:
    """Append a timestamped line to today's log."""
    day = datetime.now().strftime("%Y-%m-%d")
    return append(f"11-Logs/{day}.md", f"- {datetime.now():%H:%M} [{source}] {line}")


def save_output(dept: str, title: str, body: str) -> Path:
    """Where execute-tier departments put their drafts and reports."""
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60] or "output"
    rel = f"20-Output/{dept}/{datetime.now():%Y-%m-%d}_{slug}.md"
    return write(rel, f"---\ndept: {dept}\ndate: {datetime.now():%Y-%m-%d}\n---\n\n# {title}\n\n{body}\n")


def profile_text() -> str:
    """Who the owner is and how agents must behave, for system prompts."""
    if cloud_blocked():
        return ""
    parts = [read(PROFILE).strip(), read(RULES).strip()]
    return "\n\n".join(p for p in parts if p)


def search(query: str, limit: int = 5, max_chars: int = 1200) -> list[dict[str, str]]:
    """Simple keyword search; wiki pages rank first. Good enough and dependency-free."""
    words = [w for w in re.findall(r"\w{3,}", query.lower())]
    if not words:
        return []
    hits: list[tuple[float, Path, str]] = []
    base = root().resolve()
    for p in root().rglob("*.md"):
        if "Approvals" in p.parts:
            continue
        try:
            if base not in p.resolve().parents:
                continue  # a symlink pointing outside the vault is not a vault note
        except OSError:
            continue
        try:
            text = p.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        low = text.lower()
        score = sum(low.count(w) for w in words)
        if not score:
            continue
        if "10-Wiki" in p.parts:
            score *= 2
        score += sum(3 for w in words if w in p.stem.lower())
        age_days = (time.time() - p.stat().st_mtime) / 86400
        score *= 1 / (1 + age_days / 180)
        hits.append((score, p, text))
    hits.sort(key=lambda h: h[0], reverse=True)
    return [{"path": str(p.relative_to(root())).replace("\\", "/"), "text": t[:max_chars]}
            for _, p, t in hits[:limit]]


def context_for(query: str, limit: int = 3) -> str:
    if cloud_blocked():
        return ""
    found = search(query, limit=limit)
    if not found:
        return ""
    return "\n\n".join(f"### {h['path']}\n{h['text']}" for h in found)
