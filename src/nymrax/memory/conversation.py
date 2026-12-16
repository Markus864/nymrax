"""Persistent conversation memory: the assistant remembers talking to you.

Both sides of every exchange are appended to a dated vault note,
``<vault>/07-Agent-Memory/Conversations/<YYYY-MM-DD>.md``. The note is the single source of
truth (no sidecar database), so the neural index in :mod:`nymrax.memory.neural` picks it up
like any other note and you can read or edit it in Obsidian.

* :func:`log_turn` / :func:`log_turn_async` write one exchange. Best effort: they never raise,
  so a memory failure can never break a reply.
* :func:`build_recall_block` makes the text a surface injects at the start of a session or turn:
  the last conversation, the stored preferences that matter for the query, and (when a neural
  index exists) the most relevant vault passages.
* :func:`distill_profile` is the nightly job: it summarises recent conversations (mood trend,
  recurring topics, things you said to remember) into ``07-Agent-Memory/Learned-Profile.md``
  and never touches the text you wrote yourself inside ``<!-- owner -->`` blocks.

Turn blocks are the source of truth and the frontmatter is recomputed from them on every
write, so a hand edit of the body is never fought. Writes are UTF-8 without BOM, LF, atomic
(temp file + replace), serialised in-process and across processes by a lock file, with an
append-only fallback so a turn is never lost when the lock cannot be taken. Secret-shaped
tokens are redacted before anything reaches the vault.

Disable everything with ``NYMRAX_CONVERSATION_MEMORY_DISABLED=1``.
"""
from __future__ import annotations

import logging
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from .. import config
from . import vault

log = logging.getLogger("nymrax.memory.conversation")

CONV_SUBDIR = "07-Agent-Memory/Conversations"
LEARNED_PROFILE = "07-Agent-Memory/Learned-Profile.md"
_NOTE_TYPE = "conversation"
_MAX_TURN_CHARS = 2000

_SECRET_RX = re.compile(
    r"(sk-[A-Za-z0-9]{16,}|sk_live_[A-Za-z0-9]{8,}|xox[abprs]-[A-Za-z0-9-]{8,}|"
    r"ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(?i:(?:api[_-]?key|secret|token|password)\s*[:=]\s*\S{8,}))")
_DAY_NOTE = re.compile(r"\d{4}-\d{2}-\d{2}\.md$")


def disabled() -> bool:
    return os.environ.get("NYMRAX_CONVERSATION_MEMORY_DISABLED", "").strip().lower() in ("1", "true", "yes", "on")


def _owner() -> str:
    return str(config.load().get("owner_name") or "Operator")


def _assistant() -> str:
    return str(config.load().get("assistant_name") or "Nymrax")


# ---------------------------------------------------------------- locking

_PATH_LOCKS: dict[str, threading.Lock] = {}
_PATH_LOCKS_GUARD = threading.Lock()


def _path_lock(path: Path) -> threading.Lock:
    with _PATH_LOCKS_GUARD:
        return _PATH_LOCKS.setdefault(str(path), threading.Lock())


class _FileLock:
    """Best-effort cross-process lock (atomic O_EXCL lock file). Never raises, never hangs."""

    def __init__(self, path: Path, retries: int = 12, delay: float = 0.05):
        self._lock_path = path.with_suffix(path.suffix + ".lock")
        self._retries, self._delay = retries, delay
        self.acquired = False

    def __enter__(self) -> "_FileLock":
        for _ in range(self._retries):
            try:
                os.close(os.open(str(self._lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                self.acquired = True
                return self
            except FileExistsError:
                time.sleep(self._delay)
            except OSError:
                return self
        # A stale lock from a crashed process must not block memory forever.
        try:
            if time.time() - self._lock_path.stat().st_mtime > 30:
                self._lock_path.unlink()
        except OSError:
            pass
        return self

    def __exit__(self, *exc: Any) -> None:
        if self.acquired:
            try:
                os.unlink(self._lock_path)
            except OSError:
                pass


# ---------------------------------------------------------------- paths

def _conv_dir(create: bool = False) -> Path:
    d = vault.root() / CONV_SUBDIR
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def _note_path(ts: float, create: bool = False) -> Path:
    return _conv_dir(create) / (time.strftime("%Y-%m-%d", time.localtime(ts)) + ".md")


def _day_notes() -> list[Path]:
    d = _conv_dir()
    return sorted((p for p in d.glob("*.md") if _DAY_NOTE.match(p.name)), key=lambda p: p.name) if d.exists() else []


# ---------------------------------------------------------------- text hygiene

def _clean(text: str) -> str:
    """One safe line: whitespace collapsed, secret-shaped tokens redacted, length capped."""
    if not text:
        return ""
    t = _SECRET_RX.sub("[REDACTED-SECRET]", " ".join(str(text).split()))
    if len(t) > _MAX_TURN_CHARS:
        t = t[:_MAX_TURN_CHARS] + " ..."
    return t.strip()


# ---------------------------------------------------------------- note (de)serialisation

_TURN_HEADER = re.compile(r"^##\s+(?P<time>\d{2}:\d{2})\s+·\s+(?P<mode>[\w-]+)(?:\s+·\s+sid:(?P<sid>\S+))?\s*$")
_SPEAKER_LINE = re.compile(r"^\*\*(?P<who>[^*]+)\*\*(?:\s+_\((?P<sent>[^)]+)\)_)?:\s?(?P<txt>.*)$")


def _split_frontmatter(text: str) -> str:
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            nl = text.find("\n", end + 1)
            return text[nl + 1:] if nl != -1 else ""
    return text


def _parse_turns(body: str) -> list[dict[str, Any]]:
    """Parse turn blocks. Within a block the first speaker line is the owner, the second the
    assistant, whatever their names are now, so renaming either never orphans old notes."""
    turns: list[dict[str, Any]] = []
    cur: Optional[dict[str, Any]] = None
    seen = 0
    for line in body.splitlines():
        m = _TURN_HEADER.match(line)
        if m:
            if cur:
                turns.append(cur)
            cur = {"time": m["time"], "mode": m["mode"], "sid": m["sid"] or "-",
                   "user": "", "assistant": "", "sentiment": None}
            seen = 0
            continue
        if cur is None:
            continue
        sm = _SPEAKER_LINE.match(line)
        if not sm:
            continue
        if seen == 0:
            cur["sentiment"], cur["user"] = sm["sent"], sm["txt"]
        elif seen == 1:
            cur["assistant"] = sm["txt"]
        seen += 1
    if cur:
        turns.append(cur)
    return turns


def _render_turn(t: dict[str, Any]) -> str:
    sent = f" _({t['sentiment']})_" if t.get("sentiment") else ""
    head = f"## {t['time']} · {t['mode']}"
    if t.get("sid") and t["sid"] != "-":
        head += f" · sid:{t['sid']}"
    return f"{head}\n**{_owner()}**{sent}: {t.get('user', '')}\n**{_assistant()}**: {t.get('assistant', '')}\n"


def _sentiment_counts(turns: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for t in turns:
        if t.get("sentiment"):
            counts[t["sentiment"]] = counts.get(t["sentiment"], 0) + 1
    return counts


def _render_note(day: str, turns: list[dict[str, Any]]) -> str:
    counts = _sentiment_counts(turns)
    dominant = max(counts, key=lambda k: counts[k]) if counts else "unknown"
    modes = sorted({t["mode"] for t in turns if t.get("mode")})
    sids = sorted({t["sid"] for t in turns if t.get("sid") and t["sid"] != "-"})
    fm = ["---", f"date: {day}", f"type: {_NOTE_TYPE}",
          f"updated_at: {time.strftime('%Y-%m-%dT%H:%M:%S%z')}", f"turn_count: {len(turns)}",
          f"modes: [{', '.join(modes)}]", f"sessions: [{', '.join(sids)}]",
          f"dominant_sentiment: {dominant}",
          "sentiment_counts: {" + ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())) + "}",
          "---", "", f"# {_assistant()} and {_owner()}: {day}", ""]
    return "\n".join(fm) + "\n" + "\n".join(_render_turn(t) for t in turns)


def _write_atomic(path: Path, content: str) -> bool:
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        os.replace(tmp, path)
        return True
    except OSError as exc:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        log.warning("conversation note write failed (%s): %s", path, exc)
        return False


def _append_only(path: Path, day: str, turn: dict[str, Any]) -> bool:
    """Lock unavailable: append just this block so the turn is never lost; the frontmatter
    self-heals on the next locked write."""
    try:
        new = not path.exists()
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            if new:
                f.write(f"# {_assistant()} and {_owner()}: {day}\n\n")
            f.write(_render_turn(turn))
        return True
    except OSError as exc:
        log.warning("append-only turn write failed: %s", exc)
        return False


# ---------------------------------------------------------------- capture

_NEGATIVE = re.compile(r"\b(frustrat\w*|annoy\w*|angry|furious|hate|useless|terrible|awful|wrong again|stop it|"
                       r"not working|broken|ridiculous)\b", re.I)
_POSITIVE = re.compile(r"\b(thanks|thank you|great|awesome|perfect|love it|nice|excellent|well done|amazing)\b", re.I)


def guess_sentiment(text: str) -> str:
    """Tiny lexicon tag (negative / positive / neutral) used when the caller supplies none."""
    neg, pos = len(_NEGATIVE.findall(text or "")), len(_POSITIVE.findall(text or ""))
    return "negative" if neg > pos else "positive" if pos > neg else "neutral"


def log_turn(user_text: str, assistant_text: str, *, mode: str = "chat", session_id: Optional[str] = None,
             user_sentiment: Optional[str] = None, ts: Optional[float] = None) -> bool:
    """Append one exchange to today's conversation note. Returns True when written; never raises."""
    if disabled():
        return False
    u, a = _clean(user_text), _clean(assistant_text)
    if not u and not a:
        return False
    ts = ts if ts is not None else time.time()
    turn = {"time": time.strftime("%H:%M", time.localtime(ts)), "mode": (mode or "chat").strip() or "chat",
            "sid": str(session_id)[:8] if session_id else "-", "user": u, "assistant": a,
            "sentiment": (user_sentiment or "").strip() or None}
    try:
        path = _note_path(ts, create=True)
        day = path.stem
        with _path_lock(path):
            with _FileLock(path) as flock:
                if not flock.acquired:
                    return _append_only(path, day, turn)
                existing = path.read_text(encoding="utf-8-sig", errors="replace") if path.exists() else ""
                turns = _parse_turns(_split_frontmatter(existing)) if existing else []
                turns.append(turn)
                return _write_atomic(path, _render_note(day, turns))
    except Exception as exc:  # noqa: BLE001 - memory must never break a reply
        log.warning("log_turn failed: %s", exc)
        return False


def log_turn_async(user_text: str, assistant_text: str, *, mode: str = "chat", session_id: Optional[str] = None,
                   user_sentiment: Optional[str] = None, ts: Optional[float] = None) -> None:
    """Fire and forget on a daemon thread, so a reply is never delayed by vault I/O."""
    if disabled():
        return
    ts = ts if ts is not None else time.time()

    def _work() -> None:
        log_turn(user_text, assistant_text, mode=mode, session_id=session_id,
                 user_sentiment=user_sentiment or guess_sentiment(user_text), ts=ts)

    try:
        _start_tracked(_work)
    except RuntimeError as exc:
        log.debug("could not start the memory thread; dropping this turn: %s", exc)


_PENDING: set[threading.Thread] = set()
_PENDING_LOCK = threading.Lock()


def _start_tracked(fn: Callable[[], None]) -> threading.Thread:
    """Start ``fn`` on a daemon thread that :func:`flush` can wait for."""
    def _run() -> None:
        try:
            fn()
        finally:
            with _PENDING_LOCK:
                _PENDING.discard(threading.current_thread())

    t = threading.Thread(target=_run, daemon=True, name="nymrax-memory")
    with _PENDING_LOCK:
        _PENDING.add(t)
    try:
        t.start()
    except RuntimeError:
        with _PENDING_LOCK:
            _PENDING.discard(t)
        raise
    return t


def flush(timeout: float = 10.0) -> bool:
    """Wait for memory threads still writing or reading. True when none are left.

    Call it before switching NYMRAX_HOME or deleting a data folder (the demo does both), or a
    late write lands in the wrong place or recreates a deleted folder.
    """
    deadline = time.time() + timeout
    while True:
        with _PENDING_LOCK:
            pending = list(_PENDING)
        if not pending:
            return True
        left = deadline - time.time()
        if left <= 0:
            return False
        pending[0].join(timeout=left)


# ---------------------------------------------------------------- recall

def recent_turns(limit: int = 24) -> list[dict[str, Any]]:
    """Latest turns from the newest conversation note, oldest first."""
    notes = _day_notes()
    if not notes:
        return []
    try:
        body = _split_frontmatter(notes[-1].read_text(encoding="utf-8-sig", errors="replace"))
        return _parse_turns(body)[-limit:]
    except OSError:
        return []


def _last_conversation_block(max_chars: int = 1100) -> str:
    turns = recent_turns(limit=12)
    if not turns:
        return ""
    day = _day_notes()[-1].stem
    owner = _owner()
    lines = [f"Your last conversation with {owner} ({day}):"]
    for t in turns:
        if t.get("user"):
            lines.append(f"  {owner}{' (' + t['sentiment'] + ')' if t.get('sentiment') else ''}: {t['user']}")
        if t.get("assistant"):
            lines.append(f"  You: {t['assistant']}")
    return "\n".join(lines)[:max_chars]


def build_recall_block(query: Optional[str] = None, max_chars: int = 1800) -> str:
    """Memory to inject at the start of a session or turn; "" when there is nothing to recall.

    Parts: the last conversation, stored preferences/corrections relevant to ``query`` (or the
    most recent ones), and, only when a neural index already exists, the best vault passages.
    The index is never built here; that is the scheduled job's work.
    """
    if disabled():
        return ""
    owner = _owner()
    parts: list[str] = []
    # Past conversations and vault passages are vault notes: withheld from a cloud model on request.
    withhold = vault.cloud_blocked()
    last = "" if withhold else _last_conversation_block()
    if last:
        parts.append(last)
    try:
        from . import preferences
        ents = preferences.recent_relevant(query, k=5) if query else preferences.recent(limit=5)
        lines = preferences.as_prompt_lines(ents, max_chars=600)
        if lines:
            parts.append(f"What you remember about {owner}:\n{lines}")
    except Exception as exc:  # noqa: BLE001
        log.debug("preference recall unavailable: %s", exc)
    if query and not withhold:
        try:
            from . import neural
            if neural.has_index():
                snippets = [f"  - ({h['path']}) {h['text'].strip()[:200]}" for h in neural.search(query, limit=3) if h["text"].strip()]
                if snippets:
                    parts.append("Relevant notes from your vault:\n" + "\n".join(snippets))
        except Exception as exc:  # noqa: BLE001
            log.debug("neural recall unavailable: %s", exc)
    if not parts:
        return ""
    head = (f"[Memory: you and {owner} have talked before; use this to stay continuous and grounded. "
            "Do not invent facts that are not here or confirmed by a tool.]\n\n")
    return (head + "\n\n".join(parts))[:max_chars]


def build_recall_block_bounded(query: Optional[str] = None, *, budget_s: float = 2.5, max_chars: int = 1800) -> str:
    """:func:`build_recall_block` under a wall-clock budget; "" if it does not finish in time."""
    if disabled():
        return ""
    box = {"v": ""}

    def _run() -> None:
        try:
            box["v"] = build_recall_block(query=query, max_chars=max_chars)
        except Exception:  # noqa: BLE001
            box["v"] = ""

    t = _start_tracked(_run)
    t.join(timeout=budget_s)
    return "" if t.is_alive() else box["v"]


# ---------------------------------------------------------------- nightly distillation

_STOPWORDS = frozenset(
    "the a an and or but to of in on for with is are was were be been it this that you i he she they we my your "
    "me him her them so do does did how what why when where can could would should will just like get got dont "
    "im yeah okay now then if not no yes about into out up down over there here also have has had want need make "
    "made go going".split())
_OWNER_BLOCK = re.compile(r"<!-- owner -->.*?<!-- /owner -->", re.S)
_CUE = re.compile(r"\b(remember|prefer|hate|always|never|don'?t|stop|i want|i like)\b", re.I)


def _turns_for_days(days: int) -> list[dict[str, Any]]:
    notes = _day_notes()
    notes = notes[-days:] if days > 0 else notes
    turns: list[dict[str, Any]] = []
    for p in notes:
        try:
            turns.extend(_parse_turns(_split_frontmatter(p.read_text(encoding="utf-8-sig", errors="replace"))))
        except OSError:
            continue
    return turns


def _top_topics(turns: list[dict[str, Any]], k: int = 8) -> list[tuple[str, int]]:
    freq: dict[str, int] = {}
    for t in turns:
        for w in re.findall(r"[a-zA-Z][a-zA-Z0-9_-]{2,}", (t.get("user") or "").lower()):
            if w not in _STOPWORDS:
                freq[w] = freq.get(w, 0) + 1
    return sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[:k]


def _salient(turns: list[dict[str, Any]], k: int = 6) -> list[str]:
    """Statements worth carrying forward: explicit preferences or strong negative sentiment."""
    out: list[str] = []
    for t in turns:
        u = t.get("user") or ""
        sent = (t.get("sentiment") or "").lower()
        if _CUE.search(u) or sent in ("frustrated", "angry", "annoyed", "upset", "negative"):
            out.append(f'- "{u[:160]}"' + (f" ({sent})" if sent and sent != "neutral" else ""))
    return list(dict.fromkeys(out))[:k]


def distill_profile(days: int = 1, *, narrator: Optional[Callable[[str, str], str]] = None) -> Optional[str]:
    """Nightly job: summarise the last ``days`` of conversations into ``Learned-Profile.md``.

    ``narrator(system_prompt, user_text) -> str`` is optional; give it a model call to add a short
    paragraph on top of the statistics (any failure is ignored). Text you wrote between
    ``<!-- owner -->`` and ``<!-- /owner -->`` is carried over untouched. Returns the vault
    path written, or None when there was nothing to summarise. Never raises.
    """
    if disabled():
        return None
    try:
        turns = _turns_for_days(days)
        if not turns:
            return None
        owner, assistant = _owner(), _assistant()
        counts = _sentiment_counts(turns)
        dominant = max(counts, key=lambda k: counts[k]) if counts else "unknown"
        topics, salient = _top_topics(turns), _salient(turns)
        body = [
            f"Over the last {days} day(s), {owner} and {assistant} exchanged {len(turns)} turn(s). "
            f"Dominant sentiment: **{dominant}** ({', '.join(f'{v} {k}' for k, v in sorted(counts.items())) or 'none tagged'}).",
            "", "**Recurring topics:** " + (", ".join(f"{w} x{n}" for w, n in topics) or "none"), "",
            "**Statements to carry forward:**", *(salient or ["- (none flagged this period)"]), "",
            "**How to use this:** open the next session by referencing the most recent thread, honour the "
            f"statements above as standing preferences, and match {owner}'s mood (de-escalate when the "
            "dominant sentiment is negative). Never invent status; ground every factual claim in a tool or "
            "a logged exchange.",
        ]
        if narrator:
            try:
                para = narrator(
                    "You distill an owner's recent conversations into a short profile paragraph for their AI "
                    "assistant. Be concrete and grounded in the exchanges given only. 3-5 sentences.",
                    "Recent exchanges:\n" + "\n".join(f"{owner}: {t.get('user', '')}" for t in turns[-20:]))
                if para and para.strip():
                    body.insert(0, para.strip() + "\n")
            except Exception as exc:  # noqa: BLE001
                log.debug("narrator unavailable: %s", exc)
        existing = vault.read(LEARNED_PROFILE)
        owner_blocks = _OWNER_BLOCK.findall(existing)
        owner_part = "\n\n".join(owner_blocks) if owner_blocks else (
            "<!-- owner -->\nWrite your own notes here. They are never overwritten.\n<!-- /owner -->")
        content = "\n".join([
            "---", "type: learned-profile", f"synthesized_at: {time.strftime('%Y-%m-%dT%H:%M:%S%z')}",
            f"conversation_turns: {len(turns)}", f"dominant_sentiment: {dominant}", "---", "",
            "# Learned profile", "", owner_part, "",
            "## Learned from recent conversations (rewritten by the nightly job)", "", *body, ""])
        vault.write(LEARNED_PROFILE, content)
        return LEARNED_PROFILE
    except Exception as exc:  # noqa: BLE001
        log.warning("distill_profile failed: %s", exc)
        return None


__all__ = ["flush", "log_turn", "log_turn_async", "recent_turns", "build_recall_block", "build_recall_block_bounded",
           "distill_profile", "guess_sentiment", "disabled"]
