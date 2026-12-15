"""Preference memory: what you told the assistant to always or never do.

An append-only JSONL store (``<data_dir>/preferences.jsonl``) of preferences, corrections,
facts and profile lines. Relevant entries are loaded into the prompt every turn, so a stated
preference carries across sessions without retraining anything.

One line per entry::

    {"ts": 1767225600.0, "kind": "preference", "text": "...", "tags": [], "context": null}

``kind`` is ``preference`` | ``correction`` | ``fact`` | ``profile``. Text that looks like a
secret is refused. Two tools are registered for the router and crews: ``remember`` (a
non-outward write, so read-only crews never get it) and ``recall_memory`` (read).

Disable with ``NYMRAX_MEMORY_DISABLED=1``.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Iterable, Optional

from .. import config
from ..tools import tool
from . import vault

log = logging.getLogger("nymrax.memory.preferences")

KINDS = ("preference", "correction", "fact", "profile")
_MAX_TEXT = 4000
_WORD = re.compile(r"\w+", re.UNICODE)
_SECRET = re.compile(
    r"(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|xox[abprs]-[A-Za-z0-9-]{8,}|AKIA[0-9A-Z]{16}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?i:(?:api[_-]?key|secret|token|password)\s*[:=]\s*\S{8,}))")


def disabled() -> bool:
    return os.environ.get("NYMRAX_MEMORY_DISABLED", "").strip().lower() in ("1", "true", "yes", "on")


def store_path() -> Path:
    return config.load().data_dir / "preferences.jsonl"


def add(kind: str, text: str, tags: Optional[list[str]] = None, context: Optional[str] = None) -> dict[str, Any]:
    """Append one entry and return it. Returns ``{}`` when disabled, empty, or secret-looking.
    Never raises: memory failure must not break the caller."""
    if disabled() or not text or not text.strip():
        return {}
    if _SECRET.search(text):
        log.warning("refusing to store something that looks like a secret")
        return {}
    kind = kind if kind in KINDS else "preference"
    entry = {"ts": time.time(), "kind": kind, "text": text.strip()[:_MAX_TEXT],
             "tags": [str(t) for t in (tags or [])], "context": (context or "")[:500] or None}
    try:
        p = store_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry
    except OSError as exc:
        log.warning("could not store memory entry: %s", exc)
        return {}


def _load_all() -> list[dict[str, Any]]:
    p = store_path()
    if disabled() or not p.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        for line in p.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    except OSError as exc:
        log.warning("could not read memory store: %s", exc)
    return rows


def recent(limit: int = 20, kinds: Optional[Iterable[str]] = None, tags: Optional[Iterable[str]] = None) -> list[dict[str, Any]]:
    """Newest first, optionally filtered by kind and/or tags."""
    rows = _load_all()
    if kinds:
        ks = set(kinds)
        rows = [r for r in rows if r.get("kind") in ks]
    if tags:
        ts = set(tags)
        rows = [r for r in rows if ts & set(r.get("tags") or [])]
    rows.sort(key=lambda r: r.get("ts", 0), reverse=True)
    return rows[:limit]


def _tokens(s: str) -> set[str]:
    return {w.lower() for w in _WORD.findall(s or "") if len(w) > 2}


def recent_relevant(query: str, k: int = 5, kinds: Optional[Iterable[str]] = None) -> list[dict[str, Any]]:
    """Token overlap with the query (times 1000) plus recency as the tiebreak. With no overlap at
    all, the most recent ``k`` come back as ambient context. No embedding model needed."""
    rows = recent(limit=200, kinds=kinds)
    if not rows:
        return []
    q = _tokens(query)
    if not q:
        return rows[:k]
    scored = []
    for r in rows:
        overlap = len(q & _tokens((r.get("text") or "") + " " + " ".join(r.get("tags") or [])))
        if overlap:
            scored.append((overlap * 1000 + r.get("ts", 0) / 1e9, r))
    if scored:
        scored.sort(key=lambda x: x[0], reverse=True)
        return [r for _, r in scored[:k]]
    return rows[:k]


def purge_older_than(days: int = 180) -> int:
    """Drop entries older than ``days`` (rewrites the file). Returns how many were removed."""
    rows = _load_all()
    cutoff = time.time() - days * 86400
    keep = [r for r in rows if r.get("ts", 0) > cutoff]  # strict: days=0 drops everything up to now
    purged = len(rows) - len(keep)
    if purged > 0:
        try:
            store_path().write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in keep),
                                    encoding="utf-8", newline="\n")
        except OSError as exc:
            log.error("purge rewrite failed: %s", exc)
            return 0
    return purged


def count() -> int:
    return len(_load_all())


def as_prompt_lines(entries: list[dict[str, Any]], max_chars: int = 2000) -> str:
    """Compact bullet lines for system-prompt injection, cut at ``max_chars``."""
    lines: list[str] = []
    used = 0
    for e in entries:
        line = f"  - [{e.get('kind', '?')}] {e.get('text') or ''}"
        if used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)


def _slug(s: str, maxlen: int = 30) -> str:
    s = re.sub(r"[-\s]+", "_", re.sub(r"[^\w\s-]", "", s).strip().lower())
    return (s or "memory")[:maxlen]


def dump(content: str, label: Optional[str] = None) -> str:
    """Save a labelled note to ``00-Inbox/`` ("save this to memory: ..."). Returns its vault path."""
    rel = f"00-Inbox/memory_{time.strftime('%Y%m%d_%H%M%S')}_{_slug(label or content[:30])}.md"
    vault.write(rel, f"# {label or 'Memory note'}\n\nSaved {time.strftime('%Y-%m-%d %H:%M:%S')}\n\n---\n\n{content}\n")
    return rel


def export_markdown(rel: str = "07-Agent-Memory/Preferences.md") -> str:
    """Write every stored entry, grouped by kind, to a readable vault note. Returns its path.
    The JSONL store stays the source of truth; this file is regenerated each time."""
    rows = sorted(_load_all(), key=lambda r: r.get("ts", 0))
    out = ["---", "type: preferences-export", f"entries: {len(rows)}", "---", "", "# Remembered preferences", ""]
    for kind in KINDS:
        group = [r for r in rows if r.get("kind") == kind]
        if not group:
            continue
        out += [f"## {kind.title()}", ""]
        for r in group:
            day = time.strftime("%Y-%m-%d", time.localtime(r.get("ts", 0)))
            tags = f" #{' #'.join(r['tags'])}" if r.get("tags") else ""
            out.append(f"- {r.get('text', '')} ({day}){tags}")
        out.append("")
    vault.write(rel, "\n".join(out))
    return rel


# ---------------------------------------------------------------- tools

def _remember_args(text: str, m: re.Match[str]) -> dict[str, Any]:
    return {"text": m.group("text").strip()}


def _recall_args(text: str, m: re.Match[str]) -> dict[str, Any]:
    return {"query": (m.groupdict().get("q") or "").strip()}


@tool("remember",
      "Store a preference, correction or fact so it carries into future sessions. "
      "Args: text, kind (preference|correction|fact|profile), tags (optional list).",
      triggers=(r"^\s*remember\s*(?:that\b|:)\s*(?P<text>.+)$", r"^\s*(?:please\s+)?remember\s+(?:that\s+)?(?P<text>i\s+(?:prefer|like|hate|always|never|want)\b.+)$"),
      args_from_text=_remember_args, writes=True)
def remember(text: str, kind: str = "preference", tags: Optional[list[str]] = None) -> str:
    if kind not in KINDS:
        return f"kind must be one of {', '.join(KINDS)}"
    if disabled():
        return "Memory is switched off (NYMRAX_MEMORY_DISABLED)."
    if _SECRET.search(text or ""):
        return "That looks like a secret, so I did not store it. Put secrets in the .env file instead."
    entry = add(kind, text, tags=tags)
    return f"Remembered ({kind}): {entry['text']}" if entry else "Nothing was stored."


@tool("recall_memory",
      "List remembered preferences and corrections relevant to a query (newest if no query). "
      "Args: query (optional), limit (default 5).",
      triggers=(r"^\s*what\s+do\s+you\s+remember(?:\s+about\s+(?P<q>.+?))?\s*\??\s*$",),
      args_from_text=_recall_args)
def recall_memory(query: str = "", limit: int = 5) -> str:
    limit = max(1, min(int(limit), 25))
    entries = recent_relevant(query, k=limit) if query else recent(limit=limit)
    return as_prompt_lines(entries, max_chars=3000) or "Nothing stored yet."


__all__ = ["add", "recent", "recent_relevant", "purge_older_than", "count", "as_prompt_lines", "dump",
           "export_markdown", "remember", "recall_memory", "store_path", "KINDS"]
