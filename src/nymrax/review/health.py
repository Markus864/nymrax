"""Which reviewers are usable right now.

A reviewer that reports a usage limit (or a spend cap) is marked down until the limit lifts, so later reviews
skip it at once instead of waiting for it to fail. State lives in ``<data>/review_health.json``. The
``review_health`` job (``review/jobs.py``) re-probes a reviewer once its time is up.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from filelock import FileLock

from .. import config

LIMIT_WORDS = ("usage limit", "rate limit", "limit reached", "quota", "credit balance", "http 429",
               "too many requests", "spend cap", "resource_exhausted", "out of credits")


def _path() -> Path:
    return config.load().data_dir / "review_health.json"


def _lock() -> FileLock:
    return FileLock(str(_path()) + ".lock", timeout=10)


def entries() -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict[str, Any]) -> None:
    p = _path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8", newline="\n")
    tmp.replace(p)


def cooldown_s() -> float:
    try:
        return float(config.load().get("review.cooldown_minutes") or 45) * 60
    except (TypeError, ValueError):
        return 45 * 60


def looks_like_limit(text: str) -> bool:
    low = (text or "").lower()
    return any(w in low for w in LIMIT_WORDS)


def limit_wait(text: str, default: float | None = None) -> float:
    """Seconds until a limit lifts, read from 'resets in 2h 5m', 'try again at 10:27 AM' or 'retry after 90'.
    Falls back to the configured cooldown."""
    default = cooldown_s() if default is None else default
    t = text or ""
    r = re.search(r"resets? in\s*(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?", t, re.I)
    if r and (r.group(1) or r.group(2)):
        return min(7 * 86400, int(r.group(1) or 0) * 3600 + int(r.group(2) or 0) * 60 + 120)
    r = re.search(r"retry[- ]after:?\s*(\d+)", t, re.I)
    if r:
        return min(86400, max(60, int(r.group(1)) + 30))
    m = re.search(r"try again at (\d{1,2}):(\d{2})\s*([AP]M)", t, re.I)
    if m:
        h = int(m.group(1)) % 12 + (12 if m.group(3).upper() == "PM" else 0)
        now = time.localtime()
        wait = (h * 60 + int(m.group(2))) * 60 - (now.tm_hour * 3600 + now.tm_min * 60 + now.tm_sec)
        if 0 < wait < 12 * 3600:
            return wait + 120
    return default


def down_until(key: str) -> float:
    return float((entries().get(key) or {}).get("down_until") or 0)


def is_down(key: str, now: float | None = None) -> bool:
    return down_until(key) > (time.time() if now is None else now)


def mark_down(key: str, seconds: float, why: str = "") -> None:
    with _lock():
        data = entries()
        data[key] = {"down_until": time.time() + seconds, "why": why[:200], "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        _save(data)


def mark_up(key: str) -> None:
    with _lock():
        data = entries()
        if key in data:
            data[key] = {"down_until": 0, "why": "", "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            _save(data)


def due_for_probe(now: float | None = None) -> list[str]:
    """Reviewers that were marked down and whose time is up."""
    now = time.time() if now is None else now
    return [k for k, v in entries().items() if v.get("down_until") and float(v["down_until"]) <= now]
