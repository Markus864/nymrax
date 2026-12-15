"""Per-platform stats, collected daily.

Uses the read-only ``*_stats`` tools that already exist (``x_stats``, ``threads_stats``,
``facebook_stats``, ``instagram_stats``, ``linkedin_stats``, ``tiktok_stats``, and
``youtube_my_videos`` for YouTube). Each run stores one row per post per day in
``<data_dir>/social.db`` and writes a vault note, ``20-Output/social/Stats-<day>.md``.

A platform whose API fails (not connected, rate limited, token expired) is recorded as
``missing`` for the day, with the reason, and the run carries on. Nothing is guessed or carried
over. If you have a second source for a platform (a third-party analytics export, say), register a
fallback with ``register_fallback(platform, fn)``; it is tried only when the platform's own tool fails.

The best posts of each platform become ``engagement`` signals for the learned voice
(``voice_learning``).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Callable, Optional

from .. import config, tools
from ..memory import vault
from . import _db, voice_learning

log = logging.getLogger(__name__)

# platform -> (read tool, integration that must be enabled)
PLATFORM_TOOLS: dict[str, tuple[str, str]] = {
    "x": ("x_stats", "x"),
    "threads": ("threads_stats", "threads"),
    "facebook": ("facebook_stats", "meta"),
    "instagram": ("instagram_stats", "meta"),
    "linkedin": ("linkedin_stats", "linkedin"),
    "tiktok": ("tiktok_stats", "tiktok"),
    "youtube": ("youtube_my_videos", "youtube"),
}
WEIGHTS = {"likes": 1.0, "reactions": 1.0, "comments": 3.0, "replies": 3.0, "shares": 4.0, "reposts": 4.0,
           "views": 0.02, "impressions": 0.02}
_FALLBACKS: dict[str, Callable[[], dict[str, Any]]] = {}


def register_fallback(platform: str, fn: Callable[[], dict[str, Any]]) -> None:
    """``fn()`` must return the same shape as a ``*_stats`` tool: {"ok": True, "posts": [...]}."""
    _FALLBACKS[platform] = fn


def _num(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def engagement(metrics: dict[str, Any]) -> float:
    """One comparable number per post: weighted likes, comments, shares and (lightly) reach."""
    return round(sum(WEIGHTS.get(k, 0.0) * _num(v) for k, v in (metrics or {}).items()), 2)


def default_platforms() -> list[str]:
    s = config.load()
    configured = _db.settings().get("stats_platforms")
    if configured:
        return [p for p in configured if p in PLATFORM_TOOLS]
    return [p for p, (_, integ) in PLATFORM_TOOLS.items() if s.integration_enabled(integ)]


def _fetch(platform: str, limit: int) -> dict[str, Any]:
    tool_name = PLATFORM_TOOLS[platform][0]
    t = tools.get(tool_name)
    if t is None:
        from ..integrations import base

        base.all_integrations()
        t = tools.get(tool_name)
    if t is None:
        return {"ok": False, "error": f"{tool_name} is not installed"}
    try:
        res = t.func(limit) if limit else t.func()
    except Exception as exc:  # tokens never appear in these messages (see _social_common)
        return {"ok": False, "error": f"{exc.__class__.__name__}: {exc}"[:200]}
    return res if isinstance(res, dict) else {"ok": False, "error": "unexpected answer from the stats tool"}


def collect(day: Optional[str] = None, platforms: Optional[list[str]] = None, limit: int = 15) -> dict[str, Any]:
    """Collect today's stats for every platform. Returns {ok, day, platforms: {p: {...}}, missing: [...]}."""
    day = day or datetime.now().strftime("%Y-%m-%d")
    names = platforms if platforms is not None else default_platforms()
    report: dict[str, Any] = {}
    missing: list[str] = []
    now = _db.now()
    for p in names:
        if p not in PLATFORM_TOOLS:
            report[p] = {"ok": False, "error": "unknown platform"}
            missing.append(p)
            continue
        res = _fetch(p, limit)
        via = "tool"
        if not res.get("ok") and p in _FALLBACKS:
            try:
                alt = _FALLBACKS[p]()
                if alt.get("ok"):
                    res, via = alt, "fallback"
            except Exception as exc:
                log.warning("stats fallback for %s failed (%s)", p, exc.__class__.__name__)
        if not res.get("ok"):
            err = str(res.get("error") or "no answer")[:200]
            _db.execute("INSERT OR REPLACE INTO stats (day, platform, post_id, status, error, collected_at) "
                        "VALUES (?,?,?,?,?,?)", (day, p, "_platform", "missing", err, now))
            report[p] = {"ok": False, "status": "missing", "error": err}
            missing.append(p)
            continue
        posts = res.get("posts") or res.get("videos") or []
        _db.execute("DELETE FROM stats WHERE day = ? AND platform = ? AND post_id = '_platform'", (day, p))
        for post in posts:
            _db.execute("INSERT OR REPLACE INTO stats (day, platform, post_id, title, url, metrics, status, "
                        "collected_at) VALUES (?,?,?,?,?,?,'ok',?)",
                        (day, p, str(post.get("id")), str(post.get("title") or "")[:200], str(post.get("url") or ""),
                         json.dumps(post.get("metrics") or {}), now))
        _signal_best(p, day, posts)
        report[p] = {"ok": True, "posts": len(posts), "via": via}
    note = _write_note(day, report)
    return {"ok": True, "day": day, "platforms": report, "missing": missing, "note": note}


def _signal_best(platform: str, day: str, posts: list[dict[str, Any]]) -> None:
    scored = sorted(((engagement(p.get("metrics") or {}), p) for p in posts), key=lambda x: -x[0])
    for score, post in scored[: max(1, len(scored) // 4)] if scored else []:
        if score > 0:
            voice_learning.record("engagement", platform=platform, ref=f"{platform}:{post.get('id')}",
                                  text=str(post.get("title") or ""), score=score,
                                  meta={"day": day, "metrics": post.get("metrics") or {}})


def rows(day: Optional[str] = None, platform: Optional[str] = None) -> list[dict[str, Any]]:
    sql, params = "SELECT * FROM stats WHERE 1=1", []
    if day:
        sql += " AND day = ?"
        params.append(day)
    if platform:
        sql += " AND platform = ?"
        params.append(platform)
    out = []
    for r in _db.query(sql + " ORDER BY day DESC, platform, post_id", tuple(params)):
        d = dict(r)
        d["metrics"] = json.loads(d["metrics"] or "{}")
        out.append(d)
    return out


def _write_note(day: str, report: dict[str, Any]) -> str:
    lines = [f"---\ndate: {day}\nkind: social-stats\n---\n", f"# Social stats {day}\n"]
    missing = [p for p, v in report.items() if not v.get("ok")]
    for p, v in report.items():
        if not v.get("ok"):
            continue
        lines.append(f"## {p}\n")
        lines.append("| post | engagement | metrics |\n|---|---|---|")
        got = sorted(rows(day, p), key=lambda r: -engagement(r["metrics"]))
        for r in got[:10]:
            if r["post_id"] == "_platform":
                continue
            m = ", ".join(f"{k} {v}" for k, v in r["metrics"].items() if v not in (None, ""))
            title = (r["title"] or r["post_id"]).replace("|", "/")[:60]
            lines.append(f"| {title} | {engagement(r['metrics'])} | {m} |")
        lines.append("")
    if missing:
        lines.append("## Missing today\n")
        lines += [f"- {p}: {report[p].get('error', 'no data')}" for p in missing]
        lines.append("")
    rel = f"20-Output/social/Stats-{day}.md"
    try:
        vault.write(rel, "\n".join(lines))
    except Exception as exc:  # a vault problem must not lose the SQLite rows
        log.warning("could not write the stats note (%s)", exc.__class__.__name__)
        return ""
    return rel
