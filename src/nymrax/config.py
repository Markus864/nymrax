"""Nymrax configuration.

Everything Nymrax needs to know about one person's setup lives in two files
inside ``NYMRAX_HOME`` (default ``~/.nymrax``):

* ``config.yaml`` - choices: which model provider, which integrations are on,
  department tiers, paths. Safe to read, never holds secrets.
* ``.env``        - secrets: API keys and tokens. Never committed, never logged.

``nymrax setup`` writes both. Environment variables always win over the files,
so Docker and CI can inject settings without touching disk.
"""
from __future__ import annotations

import copy
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULTS: dict[str, Any] = {
    "assistant_name": "Nymrax",
    "owner_name": "Operator",
    "timezone": "UTC",
    "demo": False,
    "model": {
        # ollama | anthropic | openai | gemini | openrouter | openai_compatible | demo
        "provider": "ollama",
        "name": "llama3.1:8b",
        "base_url": "",
        "temperature": 0.3,
        "max_tokens": 1500,
        # Optional cheaper / local model for background crews.
        "crew_provider": "",
        "crew_name": "",
        # Optional second model that reviews outward content before it posts.
        "review_provider": "",
        "review_name": "",
    },
    "server": {"host": "127.0.0.1", "port": 9101, "dashboard": True},
    "paths": {
        # Obsidian-compatible markdown vault used as long-term memory.
        "vault": "",
        "data": "",
        "logs": "",
    },
    "approvals": {
        "ttl_days": {"draft": 14, "autonomous_proposal": 3, "default": 30},
        "archive_after_days": 7,
        "max_post_retries": 3,
    },
    "cost": {"daily_cap_usd": 5.0, "alert_threshold": 0.8},
    "departments": {},  # per-department overrides, see departments/registry.py
    "integrations": {},  # per-integration settings, see integrations/*
    "agents": {
        # CLI coding agents Nymrax may delegate to ("ask claude to ..."). An empty list means none.
        "enabled": ["claude", "codex", "gemini", "cursor", "ollama"],
    },
    "memory": {
        # False: notes from your vault (profile, rules, search hits, past conversations) are never put
        # into a prompt that goes to a cloud model. Local models (Ollama, or an OpenAI-compatible
        # server on this machine) still get them.
        "send_to_cloud": True,
    },
}


def home() -> Path:
    raw = os.environ.get("NYMRAX_HOME", "").strip()
    if raw:
        return Path(raw).expanduser()
    # `NYMRAX_DEMO=1 nymrax chat` gets its own folder so fake data never mixes with the real install.
    if os.environ.get("NYMRAX_DEMO", "").strip().lower() in {"1", "true", "yes"}:
        return Path.home() / ".nymrax-demo"
    return Path.home() / ".nymrax"


def _deep_merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def load_env_file(path: Path) -> dict[str, str]:
    """Read a .env file without extra dependencies. Existing env vars win."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        val = val.strip().strip('"').strip("'")
        values[key] = val
        os.environ.setdefault(key, val)
    return values


@dataclass
class Settings:
    raw: dict[str, Any] = field(default_factory=lambda: copy.deepcopy(DEFAULTS))
    root: Path = field(default_factory=home)

    # ---- generic access -------------------------------------------------
    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.raw
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def integration(self, name: str) -> dict[str, Any]:
        return dict(self.raw.get("integrations", {}).get(name, {}) or {})

    def integration_enabled(self, name: str) -> bool:
        return bool(self.integration(name).get("enabled", False))

    @property
    def demo(self) -> bool:
        flag = os.environ.get("NYMRAX_DEMO", "").strip().lower()
        if flag in {"1", "true", "yes"}:
            return True
        if flag in {"0", "false", "no"}:
            return False
        return bool(self.raw.get("demo", False))

    # ---- paths ----------------------------------------------------------
    def _path(self, key: str, fallback: str) -> Path:
        raw = (self.get(f"paths.{key}") or "").strip()
        p = Path(raw).expanduser() if raw else self.root / fallback
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def data_dir(self) -> Path:
        return self._path("data", "data")

    @property
    def logs_dir(self) -> Path:
        return self._path("logs", "logs")

    @property
    def vault_dir(self) -> Path:
        return self._path("vault", "vault")

    @property
    def approvals_dir(self) -> Path:
        p = self.vault_dir / "Approvals"
        p.mkdir(parents=True, exist_ok=True)
        return p


_SETTINGS: Settings | None = None


def load(reload: bool = False) -> Settings:
    """Load settings from NYMRAX_HOME/config.yaml and .env (cached)."""
    global _SETTINGS
    if _SETTINGS is not None and not reload:
        return _SETTINGS
    root = home()
    load_env_file(root / ".env")
    raw = copy.deepcopy(DEFAULTS)
    cfg_file = root / "config.yaml"
    if cfg_file.exists():
        raw = _deep_merge(raw, yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {})
    # A few env overrides that matter for containers.
    env_map = {
        "NYMRAX_MODEL_PROVIDER": ("model", "provider"),
        "NYMRAX_MODEL": ("model", "name"),
        "NYMRAX_MODEL_BASE_URL": ("model", "base_url"),
        "NYMRAX_HOST": ("server", "host"),
        "NYMRAX_PORT": ("server", "port"),
        "NYMRAX_VAULT": ("paths", "vault"),
    }
    for env_key, (section, key) in env_map.items():
        val = os.environ.get(env_key, "").strip()
        if val:
            raw[section][key] = int(val) if key == "port" else val
    _SETTINGS = Settings(raw=raw, root=root)
    return _SETTINGS


def save(settings: Settings) -> Path:
    settings.root.mkdir(parents=True, exist_ok=True)
    path = settings.root / "config.yaml"
    path.write_text(yaml.safe_dump(settings.raw, sort_keys=False), encoding="utf-8", newline="\n")
    return path


def secret(name: str, default: str = "") -> str:
    """Read a secret from the environment (filled from NYMRAX_HOME/.env)."""
    load()
    return os.environ.get(name, default).strip()


def write_env(values: dict[str, str]) -> Path:
    """Merge key=value pairs into NYMRAX_HOME/.env (keeps existing keys)."""
    root = home()
    root.mkdir(parents=True, exist_ok=True)
    path = root / ".env"
    existing: dict[str, str] = {}
    order: list[str] = []
    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            if "=" in raw and not raw.strip().startswith("#"):
                k, _, v = raw.partition("=")
                existing[k.strip()] = v.strip()
                order.append(k.strip())
    for k, v in values.items():
        if k not in existing:
            order.append(k)
        existing[k] = v
        os.environ[k] = v
    body = "\n".join(f"{k}={existing[k]}" for k in order) + "\n"
    path.write_text(body, encoding="utf-8", newline="\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path
