"""Live avatar: a talking video face you can have a real-time voice chat with.

How the pieces fit
------------------
* A **LiveKit room** carries the audio and video between everyone.
* **LiveAvatar** (HeyGen's real-time avatar service, LITE mode) joins that room as
  the avatar. It draws the face and moves the lips to whatever audio we send it.
* The **agent** (``run_avatar_agent``) is a small worker that also joins the room.
  It listens to YOU only, turns speech into text, asks Nymrax
  (``nymrax.router.core.handle(text, surface="avatar")``), turns the answer into
  speech and hands the audio to the avatar. It ignores the avatar's own audio,
  otherwise it would answer itself forever.
* Your phone or browser joins the same room with a token from ``start_avatar_session``.

Money safety (sessions are billed per minute)
---------------------------------------------
Every session has a hard cap (``max_session_minutes``), an idle stop
(``idle_stop_seconds``), a "you left the room" stop, and a "nobody ever joined"
stop. The cap is also sent to LiveAvatar, so even if this machine dies the
provider ends the session. ``stop_avatar_session`` always stops the upstream
session, and a reaper stops anything overdue each time a tool is called.

Optional third-party packages (``pip install "nymrax[avatar]"``) are imported
lazily inside functions, so this module imports fine without them.
"""
from __future__ import annotations

import array
import asyncio
import base64
import contextlib
import json
import logging
import math
import os
import re
import secrets
import signal
import subprocess
import sys
import time
import wave
import io
from pathlib import Path
from typing import Any, Iterator, Optional

import requests

from .. import config
from ..tools import tool
from .base import Integration, Secret

log = logging.getLogger("nymrax.avatar")

INTEGRATION = Integration(
    name="avatar",
    label="Live avatar (LiveKit + HeyGen LiveAvatar)",
    category="avatar",
    description=("A talking video avatar you can speak with in real time from a browser or phone. "
                 "Billed per minute by LiveAvatar; sessions are capped and always stopped."),
    secrets=(
        Secret("LIVEKIT_URL", "LiveKit server URL (wss://...)",
               "https://cloud.livekit.io (project settings) or your own LiveKit server"),
        Secret("LIVEKIT_API_KEY", "LiveKit API key", "LiveKit Cloud: Settings > Keys"),
        Secret("LIVEKIT_API_SECRET", "LiveKit API secret", "LiveKit Cloud: Settings > Keys"),
        Secret("LIVEAVATAR_API_KEY", "HeyGen LiveAvatar API key",
               "https://app.liveavatar.com/developers"),
        Secret("ELEVENLABS_API_KEY", "ElevenLabs key (the avatar's voice)",
               "https://elevenlabs.io/app/settings/api-keys", optional=True),
        Secret("OPENAI_API_KEY", "OpenAI key (only if tts_provider is openai)",
               "https://platform.openai.com/api-keys", optional=True),
    ),
    pip_extra="avatar",
    software=("faster-whisper (pip install faster-whisper) for local speech-to-text, "
              "or use stt_provider: elevenlabs",),
    settings={
        "enabled": False,
        "avatar_id": "",                 # pick one at https://app.liveavatar.com/avatars
        "video_quality": "medium",       # low | medium | high | very_high
        "max_session_minutes": 15,       # hard cap per session (also enforced by LiveAvatar)
        "idle_stop_seconds": 120,        # stop after this long with nobody speaking
        "join_timeout_seconds": 90,      # stop if you never join the room
        "leave_grace_seconds": 20,       # stop this long after you leave the room
        "max_concurrent_sessions": 1,
        "greeting": "Hi, I'm here. What can I help with?",
        "client_url": "",                # optional web page that joins a room (see docs)
        "liveavatar_base_url": "https://api.liveavatar.com",
        # voice (text-to-speech)
        "tts_provider": "elevenlabs",    # elevenlabs | openai
        "voice_id": "",                  # ElevenLabs voice id, or an OpenAI voice name
        "tts_model": "",                 # blank = sensible default for the provider
        "max_spoken_chars": 700,
        # hearing (speech-to-text)
        "stt_provider": "faster_whisper",  # faster_whisper | elevenlabs
        "stt_model": "base.en",
        "language": "en",
        "voice_threshold": 450,          # microphone loudness that counts as speech
        "end_of_speech_seconds": 0.8,
    },
    docs="integrations/avatar.md",
    paid=True,
)

STT_RATE = 16000        # what we listen at
TTS_RATE = 24000        # what LiveAvatar wants (16-bit mono PCM)
CHUNK_BYTES = TTS_RATE * 2   # one second of audio per agent.speak message
_DEFAULT_ELEVEN_VOICE = "21m00Tcm4TlvDq8ikWAM"  # ElevenLabs public premade voice


def _cfg() -> dict[str, Any]:
    merged = dict(INTEGRATION.settings)
    merged.update(config.load().integration("avatar"))
    return merged


def _need(pkg_import: str) -> Any:
    try:
        return __import__(pkg_import, fromlist=["_"])
    except ImportError as exc:
        raise RuntimeError(f"missing package for the avatar ({exc.name}). "
                           'Install it with: pip install "nymrax[avatar]"') from exc


# --------------------------------------------------------------------------- state
# Sessions live in a small JSON file so the server, the agent process and the
# command line all see the same list. It holds the session token, so it is
# created owner-only where the operating system supports that.

def _state_path() -> Path:
    return config.load().data_dir / "avatar_sessions.json"


def _load_all() -> dict[str, dict[str, Any]]:
    p = _state_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("sessions", {})
    except (OSError, ValueError):
        return {}


def _save_all(sessions: dict[str, dict[str, Any]]) -> None:
    p = _state_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"sessions": sessions}, indent=2), encoding="utf-8", newline="\n")
    with contextlib.suppress(OSError):
        os.chmod(tmp, 0o600)
    os.replace(tmp, p)


def _put(session: dict[str, Any]) -> None:
    allsess = _load_all()
    allsess[session["session_id"]] = session
    _save_all(allsess)


def _drop(session_id: str) -> None:
    allsess = _load_all()
    if allsess.pop(session_id, None) is not None:
        _save_all(allsess)


# --------------------------------------------------------------------------- process helpers

def _pid_alive(pid: Optional[int]) -> bool:
    if not pid:
        return False
    if os.name == "nt":
        import ctypes
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _kill_pid(pid: Optional[int]) -> None:
    if not pid or int(pid) == os.getpid() or not _pid_alive(pid):
        return
    with contextlib.suppress(Exception):
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=10)
        else:
            os.kill(int(pid), signal.SIGTERM)


def _spawn_agent(session_id: str) -> int:
    """Start the agent worker for one session as its own process; return its pid."""
    logs = config.load().logs_dir
    log_file = open(logs / f"avatar_{session_id[:12]}.log", "ab")
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = 0x00000200 | 0x08000000  # new process group, no console window
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(
        [sys.executable, "-m", "nymrax.integrations.avatar", "--session", session_id],
        stdout=log_file, stderr=log_file, stdin=subprocess.DEVNULL, close_fds=True, **kwargs)
    return proc.pid


# --------------------------------------------------------------------------- LiveAvatar REST

def _la_url(path: str) -> str:
    return str(_cfg()["liveavatar_base_url"]).rstrip("/") + path


def _la_data(r: requests.Response, what: str) -> dict[str, Any]:
    if r.status_code >= 400:
        raise RuntimeError(f"LiveAvatar {what} failed (HTTP {r.status_code}): {r.text[:200]}")
    body = r.json()
    return body.get("data") or body


def _stop_upstream(session_id: str, session_token: str) -> bool:
    """Tell LiveAvatar to end the session (stops the meter). True when it is ended."""
    if not session_token:
        return True
    try:
        r = requests.post(_la_url("/v1/sessions/stop"), timeout=20,
                          headers={"Authorization": f"Bearer {session_token}"},
                          json={"session_id": session_id})
    except requests.RequestException as exc:
        log.warning("stop request failed for %s: %s", session_id[:8], exc)
        return False
    # 404/409/410 mean "already ended", which is the outcome we want.
    return r.status_code < 400 or r.status_code in (404, 409, 410)


# --------------------------------------------------------------------------- tokens

def _make_tokens(room: str, user_id: str, agent_id: str, avatar_id: str, ttl_minutes: int) -> dict[str, str]:
    """LiveKit join tokens for the three participants: you, the agent, the avatar."""
    from datetime import timedelta
    api = _need("livekit.api")
    key, secret = config.secret("LIVEKIT_API_KEY"), config.secret("LIVEKIT_API_SECRET")
    ttl = timedelta(minutes=ttl_minutes + 5)

    def mint(identity: str, name: str) -> str:
        grants = api.VideoGrants(room_join=True, room=room)
        return (api.AccessToken(key, secret).with_identity(identity).with_name(name)
                .with_grants(grants).with_ttl(ttl).to_jwt())

    return {"user": mint(user_id, "You"), "agent": mint(agent_id, "Nymrax agent"),
            "avatar": mint(avatar_id, "Nymrax avatar")}


def _join_url(cfg: dict[str, Any], livekit_url: str, token: str) -> str:
    base = str(cfg.get("client_url") or "").strip()
    if not base:
        return ""
    from urllib.parse import quote
    # In the fragment (#) so the token is not sent to the web server or its logs.
    return f"{base}#url={quote(livekit_url, safe='')}&token={quote(token, safe='')}"


# --------------------------------------------------------------------------- session lifecycle

def _reap() -> list[str]:
    """Stop sessions that are overdue or whose agent has died. Returns the ids stopped."""
    stopped = []
    now = time.time()
    for sid, s in list(_load_all().items()):
        overdue = now > s.get("deadline", 0) + 30
        agent_dead = (not s.get("demo") and now - s.get("started_at", now) > 30
                      and not _pid_alive(s.get("agent_pid")))
        if overdue or agent_dead:
            log.warning("reaping avatar session %s (%s)", sid[:8], "overdue" if overdue else "agent gone")
            if _end(sid).get("ok"):
                stopped.append(sid)
    return stopped


def _end(session_id: str) -> dict[str, Any]:
    s = _load_all().get(session_id)
    if s is None:
        return {"ok": True, "session_id": session_id, "note": "not running"}
    _kill_pid(s.get("agent_pid"))
    if s.get("demo") or _stop_upstream(session_id, s.get("session_token", "")):
        _drop(session_id)
        return {"ok": True, "session_id": session_id}
    # Keep the record: the provider may still be billing, so a retry must be possible.
    return {"ok": False, "session_id": session_id, "retryable": True,
            "error": "could not reach LiveAvatar to stop the session; call stop again"}


@tool("start_avatar_session",
      "Start a live talking-avatar session (billed per minute, auto-stops). "
      "Returns the room, a join token for your phone/browser and the session id.",
      integration="avatar", model_callable=False,
      triggers=(r"\b(?:start|open|launch)\s+(?:the\s+|my\s+|an?\s+)?avatar\s+(?:session|call|chat)\b",))
def start_avatar_session() -> dict[str, Any]:
    # Not approval-gated: it is the owner starting their own session from their own app.
    # The cost is bounded by max_session_minutes, idle stop and max_concurrent_sessions.
    settings = config.load()
    cfg = _cfg()
    minutes = max(1, int(cfg["max_session_minutes"]))
    _reap()
    running = _load_all()
    if len(running) >= int(cfg["max_concurrent_sessions"]):
        first = next(iter(running.values()))
        return {"ok": False, "error": "an avatar session is already running; stop it first",
                "session_id": first["session_id"]}

    session_id = ("demo-" if settings.demo else "") + secrets.token_hex(8)
    room = f"nymrax-{secrets.token_hex(4)}"
    user_id, agent_id, avatar_ident = f"user-{secrets.token_hex(3)}", "nymrax-agent", "avatar-liveavatar"
    now = time.time()
    record: dict[str, Any] = {
        "session_id": session_id, "room": room, "started_at": now, "deadline": now + minutes * 60,
        "max_minutes": minutes, "user_identity": user_id, "agent_identity": agent_id,
        "avatar_identity": avatar_ident, "demo": settings.demo, "agent_pid": None,
        "session_token": "", "ws_url": "", "agent_token": "", "livekit_url": "",
    }

    if settings.demo:
        record["livekit_url"] = "wss://demo.livekit.invalid"
        _put(record)
        return _public_start(cfg, record, "demo-user-token")

    avatar = str(cfg["avatar_id"]).strip()
    if not avatar:
        return {"ok": False, "error": "set integrations.avatar.avatar_id in config.yaml "
                                      "(choose one at https://app.liveavatar.com/avatars)"}
    missing = [s.env for s in INTEGRATION.secrets if not s.optional and not config.secret(s.env)]
    if missing:
        return {"ok": False, "error": "missing " + ", ".join(missing)}
    livekit_url = config.secret("LIVEKIT_URL")

    try:
        tokens = _make_tokens(room, user_id, agent_id, avatar_ident, minutes)
        token_data = _la_data(requests.post(
            _la_url("/v1/sessions/token"), timeout=30,
            headers={"X-API-KEY": config.secret("LIVEAVATAR_API_KEY")},
            json={"mode": "LITE", "avatar_id": avatar, "is_sandbox": False,
                  "max_session_duration": minutes * 60,
                  "video_settings": {"quality": cfg["video_quality"]},
                  # Use OUR room, so the avatar, the agent and you all meet in it.
                  "livekit_config": {"livekit_url": livekit_url, "livekit_room": room,
                                     "livekit_client_token": tokens["avatar"]}}), "token request")
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    session_token = token_data.get("session_token", "")
    real_id = token_data.get("session_id") or session_id
    record.update(session_id=real_id, session_token=session_token, livekit_url=livekit_url,
                  agent_token=tokens["agent"])
    _put(record)  # saved BEFORE start, so a crash can never leave an unstoppable session
    try:
        started = _la_data(requests.post(_la_url("/v1/sessions/start"), timeout=30,
                                         headers={"Authorization": f"Bearer {session_token}"},
                                         json={"session_id": real_id}), "start")
        record["ws_url"] = started.get("ws_url", "")
        if not record["ws_url"]:
            raise RuntimeError("LiveAvatar returned no control websocket (is the avatar LITE-capable?)")
        record["deadline"] = time.time() + minutes * 60
        _put(record)
        record["agent_pid"] = _spawn_agent(real_id)
        _put(record)
    except Exception as exc:
        _end(real_id)
        return {"ok": False, "error": str(exc)}
    return _public_start(cfg, record, tokens["user"])


def _public_start(cfg: dict[str, Any], rec: dict[str, Any], user_token: str) -> dict[str, Any]:
    return {
        "ok": True, "session_id": rec["session_id"], "room": rec["room"], "token": user_token,
        "livekit_url": rec["livekit_url"], "join_url": _join_url(cfg, rec["livekit_url"], user_token),
        "max_minutes": rec["max_minutes"], "stops_at": rec["deadline"],
        "note": (f"Billed per minute until stopped; auto-stops after {rec['max_minutes']} min "
                 f"or {cfg['idle_stop_seconds']} s of silence."),
        **({"demo": True} if rec.get("demo") else {}),
    }


@tool("stop_avatar_session",
      "Stop the live avatar session (stops the billing). Args: session_id (blank = stop all).",
      integration="avatar",
      triggers=(r"\b(?:stop|end|close|kill)\s+(?:the\s+|my\s+)?avatar\b",))
def stop_avatar_session(session_id: str = "") -> dict[str, Any]:
    ids = [session_id] if session_id else list(_load_all())
    if not ids:
        return {"ok": True, "stopped": [], "note": "no avatar session running"}
    results = [_end(i) for i in ids]
    return {"ok": all(r["ok"] for r in results), "stopped": [r["session_id"] for r in results if r["ok"]],
            "failed": [r for r in results if not r["ok"]]}


@tool("active_sessions", "List running avatar sessions and how long they have left.",
      integration="avatar",
      triggers=(r"\b(?:avatar)\s+sessions?\b", r"\bis\s+(?:the\s+|my\s+)?avatar\s+(?:running|on)\b"))
def active_sessions() -> list[dict[str, Any]]:
    _reap()
    now = time.time()
    return [{"session_id": s["session_id"], "room": s["room"],
             "minutes_running": round((now - s["started_at"]) / 60, 1),
             "minutes_left": max(0.0, round((s["deadline"] - now) / 60, 1)),
             "agent_running": bool(s.get("demo")) or _pid_alive(s.get("agent_pid")),
             **({"demo": True} if s.get("demo") else {})}
            for s in _load_all().values()]


def health() -> tuple[bool, str]:
    cfg = _cfg()
    if not str(cfg["avatar_id"]).strip():
        return False, "avatar_id is not set"
    http = config.secret("LIVEKIT_URL").replace("wss://", "https://").replace("ws://", "http://")
    try:
        lk = requests.get(http, timeout=8)
    except requests.RequestException as exc:
        return False, f"LiveKit not reachable: {exc.__class__.__name__}"
    if lk.status_code >= 500:
        return False, f"LiveKit answered HTTP {lk.status_code}"
    try:
        la = requests.get(_la_url("/v1/avatars/public"), params={"limit": 1}, timeout=10,
                          headers={"X-API-KEY": config.secret("LIVEAVATAR_API_KEY")})
    except requests.RequestException as exc:
        return False, f"LiveAvatar not reachable: {exc.__class__.__name__}"
    if la.status_code in (401, 403):
        return False, "LiveAvatar rejected the API key"
    return la.ok, f"LiveKit ok, LiveAvatar HTTP {la.status_code}"


# --------------------------------------------------------------------------- the agent (pure helpers)

class Endpointer:
    """Cuts a stream of microphone audio into spoken utterances (simple loudness gate)."""

    def __init__(self, sample_rate: int = STT_RATE, threshold: float = 450.0,
                 silence_s: float = 0.8, min_s: float = 0.4, max_s: float = 30.0) -> None:
        self.sr, self.threshold, self.silence_s, self.min_s, self.max_s = sample_rate, threshold, silence_s, min_s, max_s
        self._buf = bytearray()
        self._preroll: list[bytes] = []
        self._speaking = False
        self._quiet = 0.0
        self._len = 0.0

    @staticmethod
    def rms(pcm: bytes) -> float:
        samples = array.array("h")
        samples.frombytes(pcm[: len(pcm) // 2 * 2])
        return math.sqrt(sum(x * x for x in samples) / len(samples)) if samples else 0.0

    def push(self, pcm: bytes) -> Optional[bytes]:
        """Feed 16-bit mono PCM. Returns a finished utterance, or None."""
        dur = len(pcm) / 2 / self.sr
        voiced = self.rms(pcm) >= self.threshold
        if not self._speaking:
            self._preroll = (self._preroll + [pcm])[-3:]
            if not voiced:
                return None
            self._speaking, self._quiet, self._len = True, 0.0, 0.0
            self._buf = bytearray(b"".join(self._preroll))
            self._len = len(self._buf) / 2 / self.sr
            self._preroll = []
            return None
        self._buf += pcm
        self._len += dur
        self._quiet = 0.0 if voiced else self._quiet + dur
        if self._quiet >= self.silence_s or self._len >= self.max_s:
            out, long_enough = bytes(self._buf), (self._len - self._quiet) >= self.min_s
            self.reset()
            return out if long_enough else None
        return None

    def reset(self) -> None:
        self._buf, self._preroll, self._speaking, self._quiet, self._len = bytearray(), [], False, 0.0, 0.0


def stop_reason(now: float, *, deadline: float, last_activity: float, idle_s: float,
                joined_at: Optional[float], started_at: float, join_timeout_s: float,
                left_at: Optional[float], leave_grace_s: float) -> Optional[str]:
    """Decide whether the session must end. Pure, so it is easy to test."""
    if now >= deadline:
        return "time limit reached"
    if joined_at is None and now - started_at >= join_timeout_s:
        return "nobody joined the room"
    if left_at is not None and now - left_at >= leave_grace_s:
        return "you left the room"
    if joined_at is not None and now - last_activity >= idle_s:
        return "idle"
    return None


def reply_text(result: Any) -> str:
    """Turn whatever the router returns into plain text."""
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        for key in ("text", "reply", "answer", "message", "summary"):
            if isinstance(result.get(key), str):
                return result[key]
        return json.dumps(result, default=str)
    for attr in ("text", "reply", "answer"):
        if isinstance(getattr(result, attr, None), str):
            return getattr(result, attr)
    return str(result)


def speakable(text: str, limit: int = 700) -> str:
    """Strip markdown and cut to a length that sounds fine out loud."""
    text = re.sub(r"```.*?```", " (code omitted) ", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "a link", text)
    text = re.sub(r"[*_`#>|~]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return (cut[: end + 1] if end > limit // 3 else cut).strip()


def _wav_bytes(pcm: bytes, rate: int = STT_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


_WHISPER: dict[str, Any] = {}   # the speech model loads once per process


def transcribe(pcm: bytes, cfg: dict[str, Any]) -> str:
    """Speech to text. Runs in a worker thread (blocking)."""
    if cfg["stt_provider"] == "elevenlabs":
        r = requests.post("https://api.elevenlabs.io/v1/speech-to-text", timeout=60,
                          headers={"xi-api-key": config.secret("ELEVENLABS_API_KEY")},
                          data={"model_id": "scribe_v1", "language_code": cfg["language"]},
                          files={"file": ("speech.wav", _wav_bytes(pcm), "audio/wav")})
        r.raise_for_status()
        return str(r.json().get("text", "")).strip()
    if "model" not in _WHISPER:
        fw = _need("faster_whisper")
        _WHISPER["model"] = fw.WhisperModel(cfg["stt_model"], compute_type="int8")
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    audio = [x / 32768.0 for x in samples]
    try:
        import numpy as np  # faster-whisper depends on numpy
        audio = np.asarray(audio, dtype="float32")
    except ImportError:  # pragma: no cover
        pass
    segments, _ = _WHISPER["model"].transcribe(audio, language=cfg["language"] or None, vad_filter=True)
    return " ".join(s.text.strip() for s in segments).strip()


def tts_stream(text: str, cfg: dict[str, Any]) -> Iterator[bytes]:
    """Yield 16-bit 24 kHz mono PCM (about one second at a time). Blocking generator."""
    voice = str(cfg["voice_id"]).strip()
    if cfg["tts_provider"] == "openai":
        r = requests.post("https://api.openai.com/v1/audio/speech", stream=True, timeout=60,
                          headers={"Authorization": f"Bearer {config.secret('OPENAI_API_KEY')}"},
                          json={"model": cfg["tts_model"] or "gpt-4o-mini-tts", "voice": voice or "alloy",
                                "input": text, "response_format": "pcm"})
    else:
        r = requests.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice or _DEFAULT_ELEVEN_VOICE}/stream",
            params={"output_format": "pcm_24000", "optimize_streaming_latency": 3},
            headers={"xi-api-key": config.secret("ELEVENLABS_API_KEY")}, stream=True, timeout=60,
            json={"text": text, "model_id": cfg["tts_model"] or "eleven_turbo_v2_5"})
    if r.status_code >= 400:
        raise RuntimeError(f"text-to-speech failed (HTTP {r.status_code}): {r.text[:160]}")
    buf = bytearray()
    for raw in r.iter_content(chunk_size=8192):
        buf += raw
        while len(buf) >= CHUNK_BYTES:
            yield bytes(buf[:CHUNK_BYTES])
            del buf[:CHUNK_BYTES]
    if len(buf) >= 2:
        yield bytes(buf[: len(buf) // 2 * 2])


# --------------------------------------------------------------------------- the agent (worker)

class _Agent:
    def __init__(self, rec: dict[str, Any], cfg: dict[str, Any]) -> None:
        self.rec, self.cfg = rec, cfg
        self.sid = rec["session_id"]
        self.stop = asyncio.Event()
        self.reason = ""
        self.joined_at: Optional[float] = None
        self.left_at: Optional[float] = None
        self.last_activity = time.time()
        self.deaf_until = 0.0          # do not listen while the avatar is talking (stops echo loops)
        self.busy = False
        self.endpoint = Endpointer(threshold=float(cfg["voice_threshold"]),
                                   silence_s=float(cfg["end_of_speech_seconds"]))
        self.tasks: set[asyncio.Task[Any]] = set()

    # -- room events
    def _is_user(self, participant: Any) -> bool:
        ident = (getattr(participant, "identity", "") or "")
        return ident == self.rec["user_identity"]       # ignores the avatar and anyone else

    def on_track(self, rtc: Any, track: Any, _pub: Any, participant: Any) -> None:
        if not self._is_user(participant):
            log.info("ignoring track from %s", getattr(participant, "identity", "?"))
            return
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            self.joined_at, self.left_at = self.joined_at or time.time(), None
            self.last_activity = time.time()
            self._spawn(self._listen(rtc, track))

    def on_left(self, participant: Any) -> None:
        if self._is_user(participant):
            self.left_at = time.time()

    def _spawn(self, coro: Any) -> None:
        t = asyncio.ensure_future(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    # -- hearing
    async def _listen(self, rtc: Any, track: Any) -> None:
        stream = rtc.AudioStream(track, sample_rate=STT_RATE, num_channels=1)
        async for event in stream:
            if self.stop.is_set():
                break
            if self.busy or time.time() < self.deaf_until:
                self.endpoint.reset()
                continue
            utterance = self.endpoint.push(bytes(event.frame.data))
            if utterance:
                self.busy = True
                self._spawn(self._turn(utterance))

    async def _turn(self, pcm: bytes) -> None:
        loop = asyncio.get_running_loop()
        try:
            text = await loop.run_in_executor(None, transcribe, pcm, self.cfg)
            if not text:
                return
            self.last_activity = time.time()
            log.info("heard: %s", text[:120])
            answer = await loop.run_in_executor(None, self._ask, text)
            await self.say(speakable(answer, int(self.cfg["max_spoken_chars"])))
        except Exception as exc:
            log.warning("turn failed: %s", exc)
            with contextlib.suppress(Exception):
                await self.say("Sorry, something went wrong on my side.")
        finally:
            self.busy = False
            self.last_activity = time.time()

    @staticmethod
    def _ask(text: str) -> str:
        from ..router import core  # imported late: it loads every enabled tool
        result = core.handle(text, surface="avatar")
        if asyncio.iscoroutine(result):
            result = asyncio.run(result)
        return reply_text(result) or "I have nothing to say to that."

    # -- speaking: audio goes to LiveAvatar, which plays it and moves the lips
    async def say(self, text: str) -> None:
        if not text:
            return
        aiohttp = _need("aiohttp")
        loop = asyncio.get_running_loop()
        self.deaf_until = float("inf")
        total, started = 0, time.time()
        try:
            gen = tts_stream(text, self.cfg)
            async with aiohttp.ClientSession() as http:
                async with http.ws_connect(self.rec["ws_url"], max_msg_size=4 * 1024 * 1024) as ws:
                    while True:
                        chunk = await loop.run_in_executor(None, next, gen, None)
                        if chunk is None:
                            break
                        await ws.send_json({"type": "agent.speak", "audio": base64.b64encode(chunk).decode()})
                        total += len(chunk)
                    await ws.send_json({"type": "agent.speak_end"})
        finally:
            self.deaf_until = started + total / (TTS_RATE * 2) + 0.6   # until the avatar finishes

    async def keep_alive(self) -> None:
        aiohttp = _need("aiohttp")
        while not self.stop.is_set():
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.stop.wait(), timeout=120)
            if self.stop.is_set():
                break
            try:
                async with aiohttp.ClientSession() as http:
                    async with http.ws_connect(self.rec["ws_url"]) as ws:
                        await ws.send_json({"type": "session.keep_alive"})
            except Exception as exc:
                log.warning("keep-alive failed: %s", exc)

    async def watchdog(self) -> None:
        c = self.cfg
        while not self.stop.is_set():
            why = stop_reason(time.time(), deadline=self.rec["deadline"], last_activity=self.last_activity,
                              idle_s=float(c["idle_stop_seconds"]), joined_at=self.joined_at,
                              started_at=self.rec["started_at"], join_timeout_s=float(c["join_timeout_seconds"]),
                              left_at=self.left_at, leave_grace_s=float(c["leave_grace_seconds"]))
            if why and not self.busy:
                self.reason = why
                self.stop.set()
                return
            await asyncio.sleep(2)

    async def run(self) -> None:
        rtc = _need("livekit.rtc")
        room = rtc.Room()
        room.on("track_subscribed", lambda t, p, part: self.on_track(rtc, t, p, part))
        room.on("participant_disconnected", self.on_left)
        room.on("disconnected", lambda *_: self.stop.set())
        await room.connect(self.rec["livekit_url"], self.rec["agent_token"],
                           rtc.RoomOptions(auto_subscribe=True))
        log.info("agent in room %s", self.rec["room"])
        self._spawn(self.keep_alive())
        self._spawn(self.watchdog())
        greeting = str(self.cfg.get("greeting") or "").strip()
        if greeting:
            self._spawn(self.say(greeting))
        await self.stop.wait()
        log.info("stopping: %s", self.reason or "disconnected")
        for t in list(self.tasks):
            t.cancel()
        with contextlib.suppress(Exception):
            await room.disconnect()


def run_avatar_agent(session_id: str = "") -> None:
    """Run the agent for one session until it ends. Blocks.

    ``start_avatar_session`` launches this for you in its own process
    (``python -m nymrax.integrations.avatar --session <id>``). Run it by hand only to
    debug. With no id it takes the newest running session.
    """
    sessions = _load_all()
    rec = sessions.get(session_id) if session_id else (
        max(sessions.values(), key=lambda s: s["started_at"]) if sessions else None)
    if rec is None:
        raise SystemExit("no avatar session found; start one with start_avatar_session")
    if rec.get("demo"):
        raise SystemExit("this is a demo session; there is nothing to run")
    agent = _Agent(rec, _cfg())
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        asyncio.run(agent.run())
    finally:
        # Whatever happened, make sure the paid session is stopped.
        _end(rec["session_id"])


if __name__ == "__main__":  # python -m nymrax.integrations.avatar --session <id>
    import argparse
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description="Nymrax live avatar agent worker")
    ap.add_argument("--session", default="")
    run_avatar_agent(ap.parse_args().session)
