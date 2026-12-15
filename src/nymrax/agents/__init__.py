"""Delegation to AI coding agents (Claude Code, Codex, Gemini CLI, Antigravity, Cursor, Ollama)."""
from .mesh import available, run

__all__ = ["available", "run"]
