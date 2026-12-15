"""The post queue: posts written and reviewed ahead of time, one stream per platform.

Why: a post is only as late as its writer and reviewer. With a queue of pre-reviewed posts, a model
outage only delays the top-up; the next slot still has something real to publish.

* ``fill()`` asks the marketing department crew for posts, then passes EVERY draft through the
  second-model review (``nymrax.review.tech_review``). PASS enters the queue, FIXED enters with the
  corrected text, HOLD never enters. If the reviewer is down the draft does not enter either:
  nothing unreviewed ever sits in the queue.
* ``add()`` is the same door for posts that come from somewhere else (a video pipeline adding a
  reel with its media). Same lint, same review.
* ``take()`` hands the oldest ready post to the publisher, once.

The queue holds text and media arguments only. Publishing still goes through the gated platform
tools and the owner's approval (see ``publisher.py``).

Configuration::

    social:
      streams:
        x:       {per_day: 3, target_ready: 6}
        threads: {per_day: 2, target_ready: 4}
      banned_phrases: ["link in bio"]
      max_chars: {threads: 500, linkedin: 3000}
      queue_stale_days: 14
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any, Optional

from . import _db

log = logging.getLogger(__name__)

# platform -> (gated tool, the argument that carries the text)
PLATFORM_TOOLS: dict[str, tuple[str, str]] = {
    "x": ("x_post", "text"),
    "threads": ("threads_post", "text"),
    "facebook": ("facebook_post", "message"),
    "linkedin": ("linkedin_post", "text"),
    "instagram": ("instagram_post_image", "caption"),
    "tiktok": ("tiktok_post_video", "title"),
    "youtube": ("youtube_upload", "title"),
}
# The only tools the queue and publisher will ever call. Each is gated (``@requires_approval``).
# Text argument name per tool.
ALLOWED_TOOLS: dict[str, str] = {
    "x_post": "text", "threads_post": "text", "facebook_post": "message", "linkedin_post": "text",
    "instagram_post_image": "caption", "instagram_post_carousel": "caption", "instagram_post_reel": "caption",
    "facebook_post_video": "caption", "tiktok_post_video": "title", "youtube_upload": "title",
}
# Platforms whose posts are text-only, so the crew can write them with no media.
FILLABLE = ("x", "threads", "facebook", "linkedin")
DEFAULT_MAX_CHARS = {"x": 280, "threads": 500, "instagram": 2200, "linkedin": 3000, "facebook": 63000,
                     "tiktok": 2200, "youtube": 100}
_SECRET = re.compile(r"(api[_-]?key|secret|token|password)\s*[:=]\s*\S{8,}|sk-[A-Za-z0-9_-]{20,}", re.I)
_LEAD = re.compile(r"^\s*(?:post\s*)?\d+\s*[.):\-]\s*|^\s*post\s*\d*\s*:\s*", re.I)

READY, RESERVED, FILED, PUBLISHED = "ready", "reserved", "filed", "published"


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def text_hash(text: str) -> str:
    return hashlib.sha256(_norm(text).encode("utf-8")).hexdigest()[:24]


def _media_fingerprint(media: dict[str, Any]) -> list[Any]:
    """Media arguments plus, for local files, the file's own hash (so a swapped video changes the hash)."""
    from pathlib import Path

    out: list[Any] = []
    for key in sorted(media):
        val = media[key]
        entry: list[Any] = [key, val]
        for v in (val if isinstance(val, (list, tuple)) else [val]):
            if isinstance(v, str) and v and "://" not in v:
                p = Path(v).expanduser()
                if p.is_file():
                    h = hashlib.sha256()
                    with p.open("rb") as fh:
                        for chunk in iter(lambda: fh.read(1 << 20), b""):
                            h.update(chunk)
                    entry.append(h.hexdigest())
        out.append(entry)
    return out


def content_hash(item: dict[str, Any]) -> str:
    """What the owner approves: platform, tool, text and media (including local file bytes) together."""
    blob = json.dumps([item["platform"], item["tool"], item["text"], _media_fingerprint(item["media"])],
                      sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]


def _row(r: Any) -> dict[str, Any]:
    d = dict(r)
    d["media"] = json.loads(d.get("media") or "{}")
    d["review"] = json.loads(d.get("review") or "{}")
    return d


def lint(platform: str, text: str) -> list[str]:
    """Cheap checks before a model is asked anything. Returns a list of problems (empty = fine)."""
    problems = []
    flat = (text or "").strip()
    if len(flat) < 10:
        problems.append("too short")
    limits = dict(DEFAULT_MAX_CHARS)
    limits.update(_db.settings().get("max_chars") or {})
    limit = int(limits.get(platform, 5000))
    if len(flat) > limit:
        problems.append(f"{len(flat)} characters; {platform} limit is {limit}")
    if _SECRET.search(flat):
        problems.append("looks like it contains a key or password")
    if re.search(r"\{\{|\[(?:insert|your)[^\]]*\]|lorem ipsum", flat, re.I):
        problems.append("contains a placeholder")
    low = flat.lower()
    for phrase in _db.settings().get("banned_phrases") or []:
        if str(phrase).strip() and str(phrase).lower() in low:
            problems.append(f"banned phrase: {phrase}")
    return problems


def _review(platform: str, text: str) -> dict[str, Any]:
    """Second-model review. Returns {verdict, notes, text}; an unavailable reviewer is a HOLD."""
    from ..review import tech_review

    if not tech_review.enabled():
        return {"verdict": "PASS", "notes": "review disabled in config", "text": text}
    try:
        return tech_review.review(text, kind=f"{platform} post").to_dict()
    except Exception as exc:  # reviewer down: nothing unreviewed enters the queue
        return {"verdict": "HOLD", "notes": f"reviewer unavailable: {exc.__class__.__name__}", "text": text}


def add(platform: str, text: str, *, media: Optional[dict[str, Any]] = None, tool: str = "",
        source: str = "manual") -> dict[str, Any]:
    """Lint, dedupe and review one post, then queue it. Returns {admitted, status, reason, id}."""
    platform = platform.strip().lower()
    default_tool, default_arg = PLATFORM_TOOLS.get(platform, ("", ""))
    tool = tool or default_tool
    if tool not in ALLOWED_TOOLS:
        return {"admitted": False, "status": "invalid", "reason": f"no publishing tool for {platform}/{tool or '?'}"}
    text = "\n".join(line.rstrip() for line in (text or "").strip().splitlines()).strip()
    problems = lint(platform, text)
    if problems:
        return {"admitted": False, "status": "invalid", "reason": "; ".join(problems)}
    if _db.query("SELECT 1 FROM queue WHERE platform = ? AND text_hash = ?", (platform, text_hash(text))):
        return {"admitted": False, "status": "duplicate", "reason": "the same post is already queued or was used"}
    verdict = _review(platform, text)
    if verdict["verdict"] == "HOLD":
        return {"admitted": False, "status": "held", "reason": verdict.get("notes", "held by the reviewer")}
    if verdict["verdict"] == "FIXED":
        text = (verdict.get("text") or text).strip()
        problems = lint(platform, text)
        if problems:
            return {"admitted": False, "status": "invalid", "reason": "after review: " + "; ".join(problems)}
        if _db.query("SELECT 1 FROM queue WHERE platform = ? AND text_hash = ?", (platform, text_hash(text))):
            return {"admitted": False, "status": "duplicate", "reason": "the corrected post is already queued"}
    now = _db.now()
    try:
        with _db.tx() as conn:
            cur = conn.execute(
                "INSERT INTO queue (platform, tool, text_arg, text, media, status, review, text_hash, source,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (platform, tool, ALLOWED_TOOLS[tool], text, json.dumps(media or {}), READY,
                 json.dumps({"verdict": verdict["verdict"], "notes": str(verdict.get("notes", ""))[:300]}),
                 text_hash(text), source, now, now))
            new_id = int(cur.lastrowid)
    except Exception as exc:  # unique constraint: lost a race with an identical post
        return {"admitted": False, "status": "duplicate", "reason": exc.__class__.__name__}
    return {"admitted": True, "status": READY, "reviewed": verdict["verdict"], "id": new_id}


# ---------------------------------------------------------------- reading

def get(item_id: int) -> Optional[dict[str, Any]]:
    rows = _db.query("SELECT * FROM queue WHERE id = ?", (item_id,))
    return _row(rows[0]) if rows else None


def list_items(platform: Optional[str] = None, status: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
    sql, params = "SELECT * FROM queue WHERE 1=1", []
    if platform:
        sql += " AND platform = ?"
        params.append(platform)
    if status:
        sql += " AND status = ?"
        params.append(status)
    return [_row(r) for r in _db.query(sql + " ORDER BY id LIMIT ?", (*params, limit))]


def counts(platform: Optional[str] = None) -> dict[str, dict[str, int]]:
    sql = "SELECT platform, status, COUNT(*) c FROM queue"
    params: tuple[Any, ...] = ()
    if platform:
        sql, params = sql + " WHERE platform = ?", (platform,)
    out: dict[str, dict[str, int]] = {}
    for r in _db.query(sql + " GROUP BY platform, status", params):
        out.setdefault(r["platform"], {})[r["status"]] = r["c"]
    return out


def ready_count(platform: str) -> int:
    return counts(platform).get(platform, {}).get(READY, 0)


# ---------------------------------------------------------------- state changes

def set_status(item_id: int, status: str, *, expect: Optional[str] = None, note: str = "",
               approval_id: Optional[str] = None, pre_approval_id: Optional[str] = None,
               result: Any = None, bump_attempts: bool = False) -> bool:
    sql = ("UPDATE queue SET status = ?, updated_at = ?, note = ?, approval_id = COALESCE(?, approval_id),"
           " pre_approval_id = COALESCE(?, pre_approval_id), result = COALESCE(?, result),"
           " attempts = attempts + ? WHERE id = ?")
    params: list[Any] = [status, _db.now(), note[:300], approval_id, pre_approval_id,
                         json.dumps(result, default=str) if result is not None else None,
                         1 if bump_attempts else 0, item_id]
    if expect:
        sql += " AND status = ?"
        params.append(expect)
    return _db.execute(sql, tuple(params)) == 1


def take(platform: str) -> Optional[dict[str, Any]]:
    """Reserve the oldest ready post for ``platform`` (status ``reserved``); None when empty."""
    with _db.tx() as conn:
        row = conn.execute("SELECT * FROM queue WHERE platform = ? AND status = ? ORDER BY id LIMIT 1",
                           (platform, READY)).fetchone()
        if row is None:
            return None
        conn.execute("UPDATE queue SET status = ?, updated_at = ? WHERE id = ?", (RESERVED, _db.now(), row["id"]))
        out = _row(row)
        out["status"] = RESERVED
        return out


def sweep(now: Optional[float] = None) -> int:
    """Retire ready posts older than ``social.queue_stale_days`` (facts go out of date)."""
    now = _db.now() if now is None else now
    days = float(_db.settings().get("queue_stale_days", 14))
    # A post reserved by a run that died before filing it goes back (a duplicate filing is harmless:
    # the approval queue returns the identical pending request instead of a second one).
    _db.execute("UPDATE queue SET status = 'ready', updated_at = ?, note = 'reservation timed out' "
                "WHERE status = 'reserved' AND pre_approval_id IS NULL AND updated_at < ?", (now, now - 86400))
    return _db.execute("UPDATE queue SET status = 'stale', updated_at = ? WHERE status = 'ready' AND created_at < ?",
                       (now, now - days * 86400))


# ---------------------------------------------------------------- filling

def parse_drafts(answer: str, limit: int) -> list[str]:
    """Split a crew answer into separate posts: blocks divided by a line holding only ``---``."""
    blocks = re.split(r"(?m)^\s*(?:-{3,}|\*{3,}|={3,})\s*$", answer or "")
    out = []
    for b in blocks:
        text = _LEAD.sub("", b.strip(), count=1).strip().strip('"').strip()
        if len(text) >= 10:
            out.append(text)
    return out[:limit]


def _goal(platform: str, need: int, cfg: dict[str, Any]) -> str:
    recent = [r["text"][:100] for r in _db.query(
        "SELECT text FROM queue WHERE platform = ? ORDER BY id DESC LIMIT 8", (platform,))]
    avoid = ("\nDo not repeat or closely paraphrase these recent posts:\n" + "\n".join(f"- {t}" for t in recent)
             if recent else "")
    topics = f"\nTopics to draw from: {cfg['topics']}." if cfg.get("topics") else ""
    return (f"Write {need} separate, finished {platform} posts in the owner's voice, each ready to publish as it "
            f"stands. Each post must stand alone and be useful or interesting on its own.{topics}{avoid}\n"
            "Output ONLY the posts. Put a line containing only --- between posts. No numbering, no commentary, "
            "no headings.")


def fill(platform: Optional[str] = None, *, target: Optional[int] = None) -> dict[str, Any]:
    """Top up each configured text stream to its ``target_ready``.

    Returns {ok, platforms: {name: {need, admitted, held, invalid, duplicate, error?}}}. The crew
    runs once per platform that needs posts; every draft goes through lint, dedupe and the
    second-model review before it enters the queue.
    """
    from ..departments import crew

    streams = _db.settings().get("streams") or {}
    names = [platform] if platform else list(streams)
    report: dict[str, Any] = {}
    for name in names:
        cfg = dict(streams.get(name) or {})
        if name not in FILLABLE:
            report[name] = {"skipped": "text-only platforms are filled by the crew; add media posts with add()"}
            continue
        want = int(target if target is not None else cfg.get("target_ready", 0) or 0)
        need = want - ready_count(name)
        if need <= 0:
            report[name] = {"need": 0}
            continue
        try:
            res = crew.run_department("marketing", _goal(name, need, cfg), tier="execute",
                                      title=f"Post queue: {need} {name} posts", requested_by="social.post_queue")
        except Exception as exc:
            report[name] = {"need": need, "error": f"{exc.__class__.__name__}: {exc}"[:200]}
            continue
        if not res.get("ok"):
            report[name] = {"need": need, "error": str(res.get("error") or "the crew did not finish")[:200]}
            continue
        tally = {"need": need, "admitted": 0, "held": 0, "invalid": 0, "duplicate": 0, "notes": []}
        for draft in parse_drafts(str(res.get("answer") or ""), need):
            out = add(name, draft, source="fill")
            key = "admitted" if out["admitted"] else out["status"]
            tally[key] = tally.get(key, 0) + 1
            if not out["admitted"] and out["status"] == "held":
                tally["notes"].append(str(out["reason"])[:120])
        report[name] = tally
    return {"ok": all("error" not in v for v in report.values()), "platforms": report, "swept": sweep()}
