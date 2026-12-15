"""Daily spend guard.

Every model call is recorded with an estimated cost. When the day's total
crosses ``cost.daily_cap_usd`` paid calls stop until the next day (local
Ollama and demo calls are always free and never blocked). Prices are a
starting table; override any of them in ``config.yaml`` under
``cost.pricing: {"provider/model": [input_per_1k, output_per_1k]}``.
"""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from .. import config

PRICING: dict[str, tuple[float, float]] = {
    "anthropic/claude-opus-5-5": (0.015, 0.075),
    "anthropic/claude-sonnet-5-5": (0.003, 0.015),
    "anthropic/claude-haiku-5-5": (0.001, 0.005),
    "openai/gpt-4o": (0.005, 0.015),
    "openai/gpt-4o-mini": (0.00015, 0.0006),
    "gemini/gemini-2.0-flash": (0.0001, 0.0004),
    "gemini/gemini-1.5-pro": (0.00125, 0.005),
}
FALLBACK = (0.01, 0.03)
FREE_PROVIDERS = {"ollama", "demo"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS spend (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    day TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    tokens_in INTEGER NOT NULL,
    tokens_out INTEGER NOT NULL,
    seconds REAL NOT NULL,
    cost_usd REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_spend_day ON spend(day);
"""


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(config.load().data_dir / "cost.db"), timeout=10)
    conn.executescript(_SCHEMA)
    return conn


def _today() -> str:
    tz = config.load().get("timezone") or "UTC"
    try:
        return datetime.now(ZoneInfo(tz)).strftime("%Y-%m-%d")
    except Exception:
        return datetime.utcnow().strftime("%Y-%m-%d")


def estimate(provider: str, model: str, tokens_in: int, tokens_out: int) -> float:
    if provider in FREE_PROVIDERS:
        return 0.0
    overrides = config.load().get("cost.pricing") or {}
    rates = overrides.get(f"{provider}/{model}") or PRICING.get(f"{provider}/{model}") or FALLBACK
    return round(tokens_in / 1000 * rates[0] + tokens_out / 1000 * rates[1], 6)


def record(*, agent_id: str, provider: str, model: str, tokens_in: int = 0,
           tokens_out: int = 0, seconds: float = 0.0) -> float:
    cost = estimate(provider, model, tokens_in, tokens_out)
    with _db() as conn:
        conn.execute(
            "INSERT INTO spend (ts, day, agent_id, provider, model, tokens_in, tokens_out, seconds, cost_usd)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (time.time(), _today(), agent_id, provider, model, tokens_in, tokens_out, seconds, cost),
        )
    return cost


def today_total() -> float:
    with _db() as conn:
        row = conn.execute("SELECT COALESCE(SUM(cost_usd),0) FROM spend WHERE day=?", (_today(),)).fetchone()
    return float(row[0])


def status() -> dict[str, Any]:
    cap = float(config.load().get("cost.daily_cap_usd") or 0)
    with _db() as conn:
        rows = conn.execute(
            "SELECT provider, model, COUNT(*), SUM(cost_usd) FROM spend WHERE day=? GROUP BY provider, model",
            (_today(),),
        ).fetchall()
    total = sum(r[3] or 0 for r in rows)
    return {
        "day": _today(), "total_usd": round(total, 4), "cap_usd": cap,
        "used_fraction": round(total / cap, 3) if cap else 0.0,
        "by_model": [{"provider": r[0], "model": r[1], "calls": r[2], "usd": round(r[3] or 0, 4)} for r in rows],
    }


def is_suspended(agent_id: str = "") -> bool:
    cap = float(config.load().get("cost.daily_cap_usd") or 0)
    return bool(cap) and today_total() >= cap
