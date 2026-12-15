"""Vault tools for the router and crews: ``vault_search`` (read) and ``vault_save_draft`` (write).

Importing this module registers them (``from nymrax.memory import tools``). It also imports
:mod:`nymrax.memory.preferences`, so ``remember`` and ``recall_memory`` come along.
"""
from __future__ import annotations

import re
import time

from ..tools import tool
from . import neural, preferences, vault  # noqa: F401  (preferences registers its tools)

# Folders an agent may never write into: the approval queue and the index artifacts.
_FORBIDDEN_TOP = {"approvals"}
_FORBIDDEN_PREFIX = ("07-agent-memory/neural-memory",)


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60] or "draft"


def safe_vault_path(folder: str, filename: str) -> str:
    """Vault-relative path for ``folder/filename``, refusing anything outside the vault.

    Absolute paths, drive letters, ``..`` and symlinks that resolve outside the vault root are
    refused, as are the approval queue and the neural index folder. Raises ValueError.
    """
    folder = (folder or "20-Output").strip().replace("\\", "/")
    if folder.startswith("/"):
        raise ValueError("folder must be a plain path inside the vault")
    folder = folder.strip("/")
    if re.match(r"^[A-Za-z]:", folder) or folder.startswith("~") or ".." in folder.split("/"):
        raise ValueError("folder must be a plain path inside the vault")
    rel = f"{folder}/{filename}" if folder else filename
    root = vault.root().resolve()
    target = (root / rel).resolve()
    if not target.is_relative_to(root):
        raise ValueError("that path is outside the vault")
    norm = str(target.relative_to(root)).replace("\\", "/").lower()
    if norm.split("/")[0] in _FORBIDDEN_TOP or norm.startswith(_FORBIDDEN_PREFIX):
        raise ValueError("agents cannot write there")
    return str(target.relative_to(root)).replace("\\", "/")


@tool("vault_search",
      "Search the memory vault (hybrid semantic + keyword when an index exists, keyword otherwise). "
      "Args: query, limit (default 5).",
      triggers=(r"\b(?:search|look\s+up|find)\s+(?:my\s+|the\s+)?(?:vault|notes|memory)\s+(?:for|about)\s+(?P<q>.+)$",),
      args_from_text=lambda text, m: {"query": m.group("q").strip()})
def vault_search(query: str, limit: int = 5) -> str:
    if vault.cloud_blocked():  # the result goes straight back into a model prompt
        return "Vault search is off for this model: memory.send_to_cloud is false and the model is not local."
    limit = max(1, min(int(limit), 20))
    if neural.has_index():
        hits = neural.search(query, limit=limit)
        mode = "hybrid"
    else:
        hits = [{"path": h["path"], "text": h["text"], "verified": True} for h in vault.search(query, limit=limit)]
        mode = "keyword"
    if not hits:
        return f"No vault notes matched ({mode} search)."
    out = [f"{len(hits)} result(s) ({mode} search):"]
    for h in hits:
        tag = "" if h.get("verified", True) else " [unverified: note changed since indexing]"
        out.append(f"### {h['path']}{tag}\n{h['text'][:600]}")
    return "\n\n".join(out)


@tool("vault_save_draft",
      "Save a draft or report as a new markdown note in the vault (never overwrites; the owner reviews it). "
      "Args: title, body, folder (vault folder, default 20-Output).",
      writes=True)
def vault_save_draft(title: str, body: str, folder: str = "20-Output") -> str:
    try:
        stem = f"{time.strftime('%Y-%m-%d')}_{_slug(title)}"
        rel = safe_vault_path(folder, stem + ".md")
        n = 2
        while (vault.root() / rel).exists():  # a draft is never replaced, only added next to
            rel = safe_vault_path(folder, f"{stem}-{n}.md")
            n += 1
        text = f"---\ndate: {time.strftime('%Y-%m-%d')}\nstatus: draft\n---\n\n# {title.strip()}\n\n{body.strip()}\n"
        vault.write(rel, text)
    except ValueError as exc:
        return f"Not saved: {exc}"
    return f"Saved draft to {rel}"


__all__ = ["vault_search", "vault_save_draft", "safe_vault_path"]
