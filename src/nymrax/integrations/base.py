from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .. import config


@dataclass(frozen=True)
class Secret:
    env: str
    label: str
    where: str = ""        # URL or short instruction for getting it
    optional: bool = False


@dataclass(frozen=True)
class Integration:
    name: str               # module name and config key, e.g. "slack"
    label: str              # human name, e.g. "Slack"
    category: str           # chat | voice | vision | avatar | google | social | automation | memory | dev | info
    description: str
    secrets: tuple[Secret, ...] = ()
    pip_extra: str = ""     # pip install "nymrax[<extra>]"
    software: tuple[str, ...] = ()   # things to install outside pip (ffmpeg, ollama, n8n ...)
    settings: dict[str, Any] = field(default_factory=dict)  # default config values
    docs: str = ""          # docs page path, e.g. "integrations/slack.md"
    paid: bool = False      # costs money to use


_INTEGRATIONS: dict[str, Integration] = {}
_HEALTH: dict[str, Callable[[], tuple[bool, str]]] = {}


def _discover() -> None:
    if _INTEGRATIONS:
        return
    from . import __path__ as pkg_path

    for mod in pkgutil.iter_modules(pkg_path):
        if mod.name in {"base"} or mod.name.startswith("_"):
            continue
        try:
            module = importlib.import_module(f"{__package__}.{mod.name}")
        except Exception as exc:  # a missing optional dependency must not break the rest
            _INTEGRATIONS[mod.name] = Integration(
                name=mod.name, label=mod.name, category="unknown",
                description=f"failed to load: {exc.__class__.__name__}: {exc}")
            continue
        info = getattr(module, "INTEGRATION", None)
        if isinstance(info, Integration):
            _INTEGRATIONS[info.name] = info
            health = getattr(module, "health", None)
            if callable(health):
                _HEALTH[info.name] = health


def all_integrations() -> list[Integration]:
    _discover()
    return sorted(_INTEGRATIONS.values(), key=lambda i: (i.category, i.name))


def get(name: str) -> Optional[Integration]:
    _discover()
    return _INTEGRATIONS.get(name)


def enabled(name: str) -> bool:
    return config.load().integration_enabled(name)


def load_enabled() -> list[Integration]:
    """Import every integration (registers tools) and return the enabled ones."""
    _discover()
    return [i for i in all_integrations() if enabled(i.name)]


def missing_secrets(info: Integration) -> list[Secret]:
    return [s for s in info.secrets if not s.optional and not config.secret(s.env)]


def check(name: str) -> tuple[bool, str]:
    _discover()
    info = _INTEGRATIONS.get(name)
    if info is None:
        return False, "unknown integration"
    if config.load().demo:
        return True, "demo mode"
    missing = missing_secrets(info)
    if missing:
        return False, "missing " + ", ".join(s.env for s in missing)
    fn = _HEALTH.get(name)
    if fn is None:
        return True, "configured"
    try:
        return fn()
    except Exception as exc:
        return False, f"{exc.__class__.__name__}: {exc}"
