"""Daily spend guard.

Every model call is recorded with a cost (an estimate from a price table, or the cost the provider
reported). Three things follow from the day's total, measured against ``cost.daily_cap_usd``:

* **Alerts** at 50, 80 and 100 percent of the cap (``cost.alert_levels``), each sent once a day through
  :mod:`nymrax.notify` (log, vault, Slack, Telegram).
* **A local fallback** from ``cost.fallback_threshold`` (default 80 percent): a paid main model is replaced
  by a local one (``cost.fallback_provider`` / ``cost.fallback_model``, default Ollama), so work carries on
  for free instead of stopping.
* **A stop** at 100 percent: paid calls are refused until tomorrow. Local Ollama and demo calls are never blocked.

Agents whose id matches a glob in ``cost.exempt_agents`` (for example ``security_*``) are never switched
to the local model and never stopped. Their spend still counts toward the total.

Prices are a starting table; override any of them under ``cost.pricing: {"provider/model": [input_per_1k,
output_per_1k]}``. A provider that reports its own cost (the ``claude_cli`` provider does) is recorded at that
cost unless you set a price for it.
"""
from __future__ import annotations

import fnmatch
import logging
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from .. import config

log = logging.getLogger("nymrax.cost")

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
DEFAULT_ALERT_LEVELS = (0.5, 0.8, 1.0)
DEFAULT_THRESHOLD = 0.8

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
CREATE TABLE IF NOT EXISTS alerts (
    day TEXT NOT NULL,
    level TEXT NOT NULL,
    ts REAL NOT NULL,
    PRIMARY KEY (day, level)
);
"""


@contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    """Open cost.db, commit on success, and always close it.

    `with sqlite3.connect(...)` alone commits but leaves the file open, and on Windows an open
    file cannot be deleted (the demo's temp folder stayed behind because of it).
    """
    conn = sqlite3.connect(str(config.load().data_dir / "cost.db"), timeout=10)
    try:
        conn.executescript(_SCHEMA)
        try:  # databases made before the local-fallback counter existed
            conn.execute("ALTER TABLE spend ADD COLUMN routed INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError:
            pass
        with conn:
            yield conn
    finally:
        conn.close()


def _today() -> str:
    tz = config.load().get("timezone") or "UTC"
    try:
        return datetime.now(ZoneInfo(tz)).strftime("%Y-%m-%d")
    except Exception:
        return datetime.utcnow().strftime("%Y-%m-%d")


def _num(value: Any, default: float) -> float:
    try:
        return float(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


def cap_usd() -> float:
    return _num(config.load().get("cost.daily_cap_usd"), 0.0)


def threshold() -> float:
    """The fraction of the cap where paid calls start going to the local model."""
    s = config.load()
    return _num(s.get("cost.fallback_threshold"), _num(s.get("cost.alert_threshold"), DEFAULT_THRESHOLD))


def alert_levels() -> list[float]:
    raw = config.load().get("cost.alert_levels")
    levels = sorted({_num(x, 0.0) for x in (raw if isinstance(raw, (list, tuple)) else DEFAULT_ALERT_LEVELS)})
    return [x for x in levels if x > 0]


def exempt_patterns() -> list[str]:
    raw = config.load().get("cost.exempt_agents") or []
    return [str(p).strip() for p in (raw if isinstance(raw, (list, tuple)) else [raw]) if str(p).strip()]


def is_exempt(agent_id: str) -> bool:
    return any(fnmatch.fnmatch(agent_id or "", p) for p in exempt_patterns())


def fallback_target() -> tuple[str, str, str]:
    """(provider, model, base_url) a paid agent is switched to at the threshold. Default: Ollama."""
    from ..models.providers import CATALOG

    s = config.load()
    p = str(s.get("cost.fallback_provider") or "ollama").strip()
    info = CATALOG.get(p, CATALOG["ollama"])
    if p not in CATALOG:
        p = "ollama"
    m = str(s.get("cost.fallback_model") or "").strip() or info.default_model
    base = str(s.get("cost.fallback_base_url") or "").strip() or info.default_base_url
    return p, m, base


def estimate(provider: str, model: str, tokens_in: int, tokens_out: int) -> float:
    if provider in FREE_PROVIDERS:
        return 0.0
    overrides = config.load().get("cost.pricing") or {}
    rates = overrides.get(f"{provider}/{model}") or PRICING.get(f"{provider}/{model}") or FALLBACK
    return round(tokens_in / 1000 * rates[0] + tokens_out / 1000 * rates[1], 6)


def record(*, agent_id: str, provider: str, model: str, tokens_in: int = 0,
           tokens_out: int = 0, seconds: float = 0.0, cost_usd: float | None = None,
           routed: bool = False) -> float:
    """Log one call and return its cost. ``cost_usd`` is a cost the provider reported itself; a price
    you set under ``cost.pricing`` for that provider/model wins over it. ``routed`` marks a call that was
    switched to the local model by the threshold."""
    own_price = (config.load().get("cost.pricing") or {}).get(f"{provider}/{model}")
    if provider in FREE_PROVIDERS:
        cost = 0.0
    elif cost_usd is not None and not own_price:
        cost = round(max(0.0, float(cost_usd)), 6)
    else:
        cost = estimate(provider, model, tokens_in, tokens_out)
    with _db() as conn:
        conn.execute(
            "INSERT INTO spend (ts, day, agent_id, provider, model, tokens_in, tokens_out, seconds, cost_usd, routed)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (time.time(), _today(), agent_id, provider, model, tokens_in, tokens_out, seconds, cost, int(routed)),
        )
    if cost > 0:
        try:
            check_alerts()
        except Exception:  # noqa: BLE001 - an alert problem must never break a model call
            log.exception("cost alert failed")
    return cost


def today_total() -> float:
    with _db() as conn:
        row = conn.execute("SELECT COALESCE(SUM(cost_usd),0) FROM spend WHERE day=?", (_today(),)).fetchone()
    return float(row[0])


def should_use_local(agent_id: str = "") -> bool:
    """True when today's spend has reached the fallback threshold and this agent is not exempt."""
    cap = cap_usd()
    return bool(cap) and not is_exempt(agent_id) and today_total() >= cap * threshold()


def is_suspended(agent_id: str = "") -> bool:
    """True when paid calls must stop: today's spend has reached the cap and the agent is not exempt."""
    cap = cap_usd()
    return bool(cap) and not is_exempt(agent_id) and today_total() >= cap


def _alert_text(level: float, total: float, cap: float) -> str:
    pct = int(round(level * 100))
    head = f"Model spend is at {pct}% of today's cap (${total:.2f} of ${cap:.2f})."
    if level >= 1.0:
        return head + " Paid model calls are paused until tomorrow; local models keep working."
    if level >= threshold():
        p, m, _ = fallback_target()
        return head + f" Paid agents now use {p}/{m} instead (agents in cost.exempt_agents keep their model)."
    return head


def check_alerts() -> list[str]:
    """Send the threshold alerts that were crossed and not yet sent today. Returns what was sent."""
    cap = cap_usd()
    if not cap:
        return []
    total, day, fresh = today_total(), _today(), []
    with _db() as conn:
        for level in alert_levels():
            if total >= cap * level:
                cur = conn.execute("INSERT OR IGNORE INTO alerts (day, level, ts) VALUES (?,?,?)",
                                   (day, f"{level:g}", time.time()))
                if cur.rowcount:
                    fresh.append(_alert_text(level, total, cap))
    if fresh:
        from .. import notify

        for text in fresh:
            notify.notify(text, level="warning")
    return fresh


def status() -> dict[str, Any]:
    cap = cap_usd()
    day = _today()
    with _db() as conn:
        rows = conn.execute(
            "SELECT provider, model, COUNT(*), SUM(cost_usd) FROM spend WHERE day=? GROUP BY provider, model",
            (day,)).fetchall()
        agents = conn.execute("SELECT agent_id, COUNT(*), SUM(cost_usd) FROM spend WHERE day=? GROUP BY agent_id",
                              (day,)).fetchall()
        providers = conn.execute("SELECT provider, COUNT(*), SUM(cost_usd) FROM spend WHERE day=? GROUP BY provider",
                                 (day,)).fetchall()
        routed = conn.execute("SELECT COUNT(*) FROM spend WHERE day=? AND routed=1", (day,)).fetchone()[0]
        sent = [r[0] for r in conn.execute("SELECT level FROM alerts WHERE day=? ORDER BY ts", (day,)).fetchall()]
    total = sum(r[3] or 0 for r in rows)
    fp, fm, _ = fallback_target()
    return {
        "day": day, "total_usd": round(total, 4), "cap_usd": cap,
        "used_fraction": round(total / cap, 3) if cap else 0.0,
        "by_model": [{"provider": r[0], "model": r[1], "calls": r[2], "usd": round(r[3] or 0, 4)} for r in rows],
        "by_agent": [{"agent": r[0], "calls": r[1], "usd": round(r[2] or 0, 4)} for r in agents],
        "by_provider": [{"provider": r[0], "calls": r[1], "usd": round(r[2] or 0, 4)} for r in providers],
        "threshold": threshold(), "fallback_active": bool(cap) and total >= cap * threshold(),
        "fallback": {"provider": fp, "model": fm}, "local_calls_routed": routed,
        "exempt_agents": exempt_patterns(), "alerts_sent": sent,
    }
