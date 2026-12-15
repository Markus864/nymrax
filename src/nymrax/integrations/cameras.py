"""Cameras and vision: look through webcams / IP cameras, describe, remember, alert on change.

Each camera in config is ``{name, source}`` where source is a webcam index (``0``),
an RTSP URL, or an HTTP(S) snapshot URL. Passwords can stay out of config.yaml:
write ``rtsp://user:${CAM1_PASSWORD}@host/stream`` and put ``CAM1_PASSWORD`` in .env.

Only text descriptions are stored (never images), in ``<data_dir>/cameras.db``.

Safety rules for the tools in this file:

* Cameras are resolved ONLY by name from the owner's ``config.yaml``. A tool argument is never
  a source, URL, path or dict: an unknown name is an error that lists the known cameras.
* Every tool argument is type- and range-checked here, in addition to the schema check.
* Timed watches ("watch the kitchen for 10 minutes") start only when asked, stop by themselves,
  and use a cheap pixel-difference gate so the vision model is called only when the picture changed.
* Photos are sent from memory to the owner's alert channel and are never written to disk.

The 24/7 audio listener lives in ``camera_listener.py``.
"""
from __future__ import annotations

import difflib
import logging
import math
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any

from .. import config
from ..tools import tool
from .base import Integration

log = logging.getLogger("nymrax.cameras")

INTEGRATION = Integration(
    name="cameras",
    label="Cameras and vision",
    category="vision",
    description=("Look through webcams and IP cameras, describe what is seen with a vision model, "
                 "keep a history, make a daily digest and alert when something changes."),
    pip_extra="vision",
    software=("Optional: an RTSP bridge for cameras that don't speak RTSP",
              "Optional: Ollama with a vision model (moondream or llava) to keep images fully local",
              "Optional, for the audio listener: ffmpeg and the voice extra (faster-whisper)"),
    settings={
        "enabled": False,
        "cameras": [],            # [{"name": "front door", "source": "rtsp://user:${CAM1_PASSWORD}@192.0.2.10/stream"}]
        "vision_provider": "",    # empty = same provider as models.chat main
        "vision_model": "",       # richer model for single looks, e.g. llava
        "vision_provider_fast": "",   # empty = vision_provider
        "vision_model_fast": "",      # small, quick model for polling watchers, e.g. moondream; empty = vision_model
        "interval_seconds": 300,
        "history_days": 14,
        "alert_on_change": True,
        "alert_photo": True,      # attach the picture to alerts (sent from memory, never saved)
        # timed watchers ("watch the kitchen for 10 minutes")
        "watch_sample_seconds": 30,
        "watch_max_minutes": 120,
        "watch_max_concurrent": 4,
        "watch_diff_threshold": 8.0,          # mean pixel difference (0-255) that counts as "changed"
        "watch_alert_cooldown_seconds": 30,
        "watch_max_alerts": 20,               # a watch stops itself after this many alerts
        # 24/7 audio listener (see camera_listener.py); off unless you turn it on
        "listener_enabled": False,
        "listener_cameras": [],               # camera names to listen to; empty = every RTSP camera
        "listener_whisper_model": "base.en",
        "listener_language": "en",
        "listener_distress_phrases": ["help me", "somebody help", "call 911", "call nine one one",
                                      "there is a fire", "there's a fire", "i'm hurt", "i am hurt",
                                      "get out"],
        "listener_alarm_detection": True,
        "listener_alarm_band_hz": [2900, 3700],
        "listener_alarm_beeps": 3,
        "listener_alarm_window_seconds": 8,
        "listener_alert_cooldown_seconds": 600,
        "listener_log_days": 30,
        "listener_pause_phrase": "stop listening",
        "listener_resume_phrase": "start listening",
    },
    docs="integrations/cameras.md",
)

_DESCRIBE_PROMPT = ("Describe what you see in this camera image in one or two short sentences. "
                    "Mention people, pets, vehicles, activity and anything unusual. Be concrete.")
_ENV_RX = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_DB_LOCK = threading.Lock()
_DEMO_NAMES = ("front door", "living room")
_DEMO_TEXT = {
    "front door": "A quiet porch with a doormat and a parked bicycle. No people in view.",
    "living room": "A tidy living room with a sofa and a lamp on. A cat is asleep on the sofa.",
}
# 1x1 white JPEG, used as the demo "snapshot".
_DEMO_JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909080a0c140d0c0b0b0c"
    "1912130f141d1a1f1e1d1a1c1c20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc000"
    "0b080001000101011100ffc4001f0000010501010101010100000000000000000102030405060708090a0bffc400"
    "b5100002010303020403050504040000017d01020300041105122131410613516107227114328191a1082342b1c1"
    "1552d1f02433627282090a161718191a25262728292a3435363738393a434445464748494a535455565758595a63"
    "6465666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6"
    "b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9faffda0008"
    "010100003f00fbfcffd9")


# ---------------------------------------------------------------- config

def _cfg() -> dict[str, Any]:
    return config.load().integration("cameras")


def _cfg_num(key: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(_cfg().get(key, default))
    except (TypeError, ValueError):
        return default
    if not math.isfinite(v):
        return default
    return min(max(v, lo), hi)


def expand_env(value: str) -> str:
    """Replace ${NAME} with config.secret(NAME). Unset names become empty."""
    return _ENV_RX.sub(lambda m: config.secret(m.group(1)), value)


def redact(text: str) -> str:
    """Hide passwords in a URL (user:pass@host -> user:***@host) for logs and errors."""
    return re.sub(r"(://[^/:@\s]*):[^@\s/]*@", r"\1:***@", text)


def cameras() -> list[dict[str, Any]]:
    """Configured cameras as [{name, source}]. In demo mode with none set, two fake ones."""
    out: list[dict[str, Any]] = []
    for item in _cfg().get("cameras") or []:
        if isinstance(item, dict) and item.get("name") and item.get("source") is not None:
            out.append({"name": str(item["name"]), "source": item["source"]})
    if not out and config.load().demo:
        out = [{"name": n, "source": "demo"} for n in _DEMO_NAMES]
    return out


# ---------------------------------------------------------------- argument checks

def _check_text(value: Any, what: str, max_len: int) -> str:
    """A short plain string. Anything else (dict, list, number) is refused; None means empty."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{what} must be text, got {type(value).__name__}")
    value = value.strip()
    if len(value) > max_len:
        raise ValueError(f"{what} is too long (max {max_len} characters)")
    if any(ord(ch) < 32 for ch in value):
        raise ValueError(f"{what} must not contain control characters")
    return value


def _check_number(value: Any, what: str, lo: float, hi: float, integer: bool = False) -> Any:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{what} must be a number, got {type(value).__name__}")
    if not math.isfinite(value):
        raise ValueError(f"{what} must be a finite number")
    if integer and float(value) != int(value):
        raise ValueError(f"{what} must be a whole number")
    if not lo <= value <= hi:
        raise ValueError(f"{what} must be between {lo:g} and {hi:g}")
    return int(value) if integer else float(value)


def _find(camera: Any) -> dict[str, Any]:
    """Resolve a camera NAME to the owner-configured definition. Nothing else is accepted:
    a dict, URL, path or webcam number from a model or a client is refused, never opened."""
    name = _check_text(camera, "camera", 80)
    cams = cameras()
    if not cams:
        raise ValueError("no cameras are configured. Add them under integrations.cameras in config.yaml")
    names = ", ".join(c["name"] for c in cams)
    if not name:
        if len(cams) == 1:
            return cams[0]
        raise ValueError(f"which camera? Known cameras: {names}")
    want = name.lower()
    for c in cams:
        if c["name"].lower() == want:
            return c
    partial = [c for c in cams if len(want) >= 3 and (want in c["name"].lower() or c["name"].lower() in want)]
    if len(partial) == 1:
        return partial[0]
    if len(partial) > 1:
        raise ValueError(f"'{name}' matches more than one camera. Known cameras: {names}")
    raise ValueError(f"unknown camera '{name}'. Known cameras: {names}")


# ---------------------------------------------------------------- capture

def _kind(source: Any) -> str:
    s = str(source).strip().lower()
    if s.isdigit():
        return "webcam"
    if s.startswith(("http://", "https://")):
        return "http"
    if s.startswith(("rtsp://", "rtsps://", "rtmp://")):
        return "rtsp"
    if s == "demo":
        return "demo"
    return "other"  # file path or anything else OpenCV can open (owner config only)


def _cv2() -> Any:
    try:
        import cv2  # type: ignore
    except ImportError as exc:
        raise RuntimeError('OpenCV is not installed. Run: pip install "nymrax[vision]"') from exc
    return cv2


def _encode(cv2: Any, frame: Any) -> bytes:
    h, w = frame.shape[:2]
    if max(w, h) > 1024:  # smaller frames are faster to send and describe just as well
        scale = 1024 / max(w, h)
        frame = cv2.resize(frame, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise RuntimeError("could not encode the frame as JPEG")
    return buf.tobytes()


def _snapshot_cam(cam: dict[str, Any]) -> bytes:
    """Grab one frame from an already-resolved, owner-configured camera."""
    source = cam["source"]
    if config.load().demo or str(source) == "demo":
        return _DEMO_JPEG
    kind = _kind(source)
    if kind == "http":
        import requests
        url = expand_env(str(source))
        try:
            r = requests.get(url, timeout=15)
            r.raise_for_status()
        except Exception as exc:  # the URL may hold a password: never leak it
            raise RuntimeError(f"snapshot request failed for '{cam['name']}': "
                               f"{redact(str(exc))}") from None
        return r.content
    cv2 = _cv2()
    if kind == "webcam":
        cap = cv2.VideoCapture(int(str(source)))
        warmups = 3  # the first frames of many webcams are black
    else:
        cap = cv2.VideoCapture(expand_env(str(source)))
        warmups = 0
    try:
        for prop in ("CAP_PROP_OPEN_TIMEOUT_MSEC", "CAP_PROP_READ_TIMEOUT_MSEC"):
            if hasattr(cv2, prop):
                cap.set(getattr(cv2, prop), 8000)
        if not cap.isOpened():
            raise RuntimeError(f"camera '{cam['name']}' did not open (check the source and password)")
        for _ in range(warmups):
            cap.read()
        frame = None
        for _ in range(8):
            ok, frame = cap.read()
            if ok and frame is not None:
                break
            time.sleep(0.3)
        else:
            raise RuntimeError(f"camera '{cam['name']}' gave no frame")
        return _encode(cv2, frame)
    finally:
        cap.release()


def snapshot(camera: str) -> bytes:
    """Grab one frame from a configured camera (by name) and return JPEG bytes."""
    return _snapshot_cam(_find(camera))


# ---------------------------------------------------------------- change gate (no model call)

GATE_SIZE = (160, 90)


def gate_frame(jpeg: bytes) -> Any:
    """A small grayscale copy of a JPEG for the pixel-difference gate, or None when no image
    decoder is installed (then the gate is open and every tick is looked at)."""
    try:
        import numpy as np
    except ImportError:
        return None
    try:
        import cv2  # type: ignore
        img = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        if img is None:
            return None
        return cv2.resize(img, GATE_SIZE, interpolation=cv2.INTER_AREA).astype("int16")
    except ImportError:
        pass
    try:
        import io

        from PIL import Image  # type: ignore
        im = Image.open(io.BytesIO(jpeg)).convert("L").resize(GATE_SIZE)
        return np.asarray(im).astype("int16")
    except Exception:  # noqa: BLE001 - no decoder or a bad picture: the gate stays open
        return None


def pixel_diff(a: Any, b: Any) -> float:
    """Mean absolute difference (0-255) between two gate frames. Different shapes count as 255."""
    import numpy as np
    if a is None or b is None or getattr(a, "shape", None) != getattr(b, "shape", None):
        return 255.0
    return float(np.mean(np.abs(np.asarray(a, dtype="int16") - np.asarray(b, dtype="int16"))))


# ---------------------------------------------------------------- vision

def _vision_kwargs(fast: bool = False) -> dict[str, Any]:
    """Model settings for a look. ``fast`` picks the small polling model (falls back to the rich one)."""
    cfg = _cfg()
    kw: dict[str, Any] = {}
    provider = (cfg.get("vision_provider") or "").strip()
    model = (cfg.get("vision_model") or "").strip()
    if fast:
        fast_provider = (cfg.get("vision_provider_fast") or "").strip()
        fast_model = (cfg.get("vision_model_fast") or "").strip()
        if fast_provider:
            provider, model = fast_provider, fast_model   # a different provider never reuses the rich model name
        elif fast_model:
            model = fast_model
    if provider:
        kw["provider"] = provider
        if not model:
            from ..models.providers import CATALOG
            model = CATALOG[provider].default_model if provider in CATALOG else ""
    if model:
        kw["model"] = model
    return kw


def _describe_cam(cam: dict[str, Any], prompt: str = "", image: bytes | None = None,
                  fast: bool = False) -> str:
    if config.load().demo:
        return _DEMO_TEXT.get(cam["name"].lower(), "A room with ordinary furniture. Nothing unusual (demo data).")
    from ..models import chat
    img = image if image is not None else _snapshot_cam(cam)
    return chat(prompt.strip() or _DESCRIBE_PROMPT, images=[img], agent_id="cameras",
                **_vision_kwargs(fast))


def describe(camera: str, prompt: str = "", image: bytes | None = None, fast: bool = False) -> str:
    """Take a snapshot (or use ``image``) and describe it with the vision model."""
    return _describe_cam(_find(camera), _check_text(prompt, "prompt", 400), image, fast)


# ---------------------------------------------------------------- history

def _db() -> sqlite3.Connection:
    con = sqlite3.connect(str(config.load().data_dir / "cameras.db"))
    con.execute("CREATE TABLE IF NOT EXISTS captures ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, camera TEXT NOT NULL, "
                "description TEXT NOT NULL, changed INTEGER NOT NULL DEFAULT 0, kind TEXT NOT NULL DEFAULT 'look')")
    con.execute("CREATE INDEX IF NOT EXISTS idx_captures_ts ON captures(ts)")
    return con


def record(camera: str, description: str, changed: bool = False, kind: str = "look",
           ts: float | None = None) -> None:
    """Save one description and drop rows older than history_days."""
    days = float(_cfg().get("history_days", 14) or 14)
    with _DB_LOCK:
        con = _db()
        try:
            now = ts if ts is not None else time.time()
            con.execute("INSERT INTO captures (ts, camera, description, changed, kind) VALUES (?,?,?,?,?)",
                        (now, camera, description, int(changed), kind))
            con.execute("DELETE FROM captures WHERE ts < ?", (time.time() - days * 86400,))
            con.commit()
        finally:
            con.close()


def history(camera: str = "", hours: float = 24, limit: int = 200) -> list[dict[str, Any]]:
    camera = _check_text(camera, "camera", 80)
    hours = _check_number(hours, "hours", 0.01, 24 * 365)
    limit = _check_number(limit, "limit", 1, 1000, integer=True)
    since = time.time() - hours * 3600
    sql, args = "SELECT ts, camera, description, changed, kind FROM captures WHERE ts >= ?", [since]
    if camera:
        sql += " AND lower(camera) = ?"
        args.append(camera.lower())
    sql += " ORDER BY ts DESC LIMIT ?"
    args.append(limit)
    with _DB_LOCK:
        con = _db()
        try:
            rows = con.execute(sql, args).fetchall()
        finally:
            con.close()
    return [{"ts": r[0], "camera": r[1], "description": r[2], "changed": bool(r[3]), "kind": r[4]}
            for r in rows]


def _fmt_rows(rows: list[dict[str, Any]]) -> str:
    return "\n".join(f"[{time.strftime('%m-%d %H:%M', time.localtime(r['ts']))}] {r['camera']}: "
                     f"{r['description'][:300]}" for r in rows)


# ---------------------------------------------------------------- change detection and alerts

def significant_change(old: str, new: str) -> bool:
    """True when the new description differs meaningfully from the old one."""
    ratio = difflib.SequenceMatcher(None, old.lower(), new.lower()).ratio()
    if ratio >= 0.85:
        return False
    if config.load().demo:
        return ratio < 0.6
    try:
        from ..models import chat
        verdict = chat(f"Old description: {old}\nNew description: {new}\n"
                       "Do these describe meaningfully different situations (a person, animal or "
                       "vehicle appeared or left, an object moved, a light or door changed)? "
                       "Ignore wording differences. Answer only SAME or DIFFERENT.",
                       purpose="crew", agent_id="cameras")
        return "DIFFERENT" in verdict.upper()
    except Exception as exc:
        log.warning("change check failed, using text similarity: %s", redact(str(exc)))
        return ratio < 0.6


_SLACK_ID = re.compile(r"^[CGD][A-Z0-9]{6,}$")
_CHANNEL_IDS: dict[str, str] = {}


def _slack_channel_id(client: Any, channel: str) -> str:
    channel = channel.strip().lstrip("#")
    if _SLACK_ID.match(channel):
        return channel
    if channel in _CHANNEL_IDS:
        return _CHANNEL_IDS[channel]
    cursor = None
    while True:
        resp = client.conversations_list(types="public_channel,private_channel", limit=200,
                                         **({"cursor": cursor} if cursor else {}))
        for ch in resp.get("channels", []):
            _CHANNEL_IDS[ch.get("name", "")] = ch.get("id", "")
        if channel in _CHANNEL_IDS:
            return _CHANNEL_IDS[channel]
        cursor = (resp.get("response_metadata") or {}).get("next_cursor")
        if not cursor:
            break
    raise RuntimeError(f"Slack channel '{channel}' not found for the camera photo")


def _send_photo(text: str, jpeg: bytes) -> bool:
    """Upload the picture to the owner's Slack notify channel, with ``text`` as its comment.
    The picture goes from memory; nothing is written to disk. False means it was not sent
    (Slack off, demo mode, missing files:write scope ...) and the caller falls back to text."""
    s = config.load()
    if s.demo or not s.integration_enabled("slack"):
        return False
    try:
        from . import slack
        cfg = s.integration("slack")
        channel = cfg.get("notify_channel") or cfg.get("approvals_channel") or "approvals"
        client = slack._client()
        client.files_upload_v2(channel=_slack_channel_id(client, str(channel)), content=jpeg,
                               filename="camera.jpg", title="camera", initial_comment=text[:2500])
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("could not send the camera photo (%s); sending text only", redact(str(exc)))
        return False


def _alert(text: str, jpeg: bytes | None = None) -> None:
    """Tell the owner. With a picture it goes to Slack as a photo when possible; otherwise
    (or on failure) as a normal text notification through ``notify``."""
    if jpeg and _cfg().get("alert_photo", True) and _send_photo(text, jpeg):
        return
    try:
        from .. import notify  # type: ignore
        notify.notify(text)
    except Exception as exc:  # no notify module or no channel configured: log only
        log.info("alert (not delivered: %s): %s", exc.__class__.__name__, text)


def _emit(text: str, jpeg: bytes | None = None) -> None:
    if jpeg:
        _alert(text, jpeg)
    else:
        _alert(text)


# ---------------------------------------------------------------- timed watchers

_WATCHERS: dict[str, Watcher] = {}
_WATCH_LOCK = threading.Lock()


class Watcher:
    """Watch one camera for a fixed time. Each tick: grab a frame, compare it with the last one
    (cheap pixel difference) and only when it changed ask the fast vision model what it sees;
    if the description is meaningfully different, alert with the photo."""

    def __init__(self, cam: dict[str, Any], minutes: float, focus: str = "", *,
                 sample_seconds: float | None = None, threshold: float | None = None,
                 max_alerts: int | None = None, cooldown: float | None = None,
                 grab: Callable[[], tuple[bytes, Any]] | None = None,
                 describe_fn: Callable[[bytes, str], str] | None = None,
                 alert_fn: Callable[[str, bytes | None], None] | None = None,
                 clock: Callable[[], float] = time.time,
                 wait: Callable[[float], bool] | None = None) -> None:
        self.cam = cam
        self.name = cam["name"]
        self.minutes = minutes
        self.focus = focus
        self.sample_seconds = sample_seconds if sample_seconds is not None else _cfg_num(
            "watch_sample_seconds", 30, 5, 3600)
        self.threshold = threshold if threshold is not None else _cfg_num("watch_diff_threshold", 8.0, 0.1, 255)
        self.max_alerts = max_alerts if max_alerts is not None else int(_cfg_num("watch_max_alerts", 20, 1, 500))
        self.cooldown = cooldown if cooldown is not None else _cfg_num("watch_alert_cooldown_seconds", 30, 0, 3600)
        self._grab = grab or self._default_grab
        self._describe = describe_fn or self._default_describe
        self._alert_fn = alert_fn or _emit
        self._clock = clock
        self.stop_evt = threading.Event()
        self._wait = wait or self.stop_evt.wait
        self.thread: threading.Thread | None = None
        self.started = clock()
        self.ticks = self.skipped = self.described = self.alerts = 0
        self.stopped_reason = ""

    def _default_grab(self) -> tuple[bytes, Any]:
        jpeg = _snapshot_cam(self.cam)
        return jpeg, gate_frame(jpeg)

    def _default_describe(self, jpeg: bytes, prompt: str) -> str:
        return _describe_cam(self.cam, prompt, jpeg, fast=True)

    def _prompt(self) -> str:
        if self.focus:
            return f"{_DESCRIBE_PROMPT} Pay special attention to: {self.focus}."
        return _DESCRIBE_PROMPT

    def stop(self) -> None:
        self.stop_evt.set()

    def start(self) -> None:
        self.thread = threading.Thread(target=self.run, daemon=True, name=f"camera-watch-{self.name}")
        self.thread.start()

    def run(self) -> None:
        end = self.started + self.minutes * 60
        prev_gate: Any = None
        prev_desc: str | None = None
        last_alert = -1e12
        errors = 0
        try:
            while not self.stop_evt.is_set() and self._clock() < end:
                try:
                    jpeg, gate = self._grab()
                    self.ticks += 1
                    baseline = prev_desc is None
                    moved = (baseline or gate is None or prev_gate is None
                             or pixel_diff(gate, prev_gate) > self.threshold)
                    if gate is not None:
                        prev_gate = gate
                    if not moved:
                        self.skipped += 1          # quiet picture: no model call at all
                    else:
                        desc = self._describe(jpeg, self._prompt()).strip()
                        self.described += 1
                        changed = (not baseline) and significant_change(prev_desc or "", desc)
                        record(self.name, desc, changed=changed, kind="watch")
                        prev_desc = desc
                        now = self._clock()
                        if baseline:
                            self._alert_fn(f"Watching '{self.name}' for {self.minutes:g} min. "
                                           f"Right now: {desc}", jpeg)
                        elif changed and now - last_alert >= self.cooldown:
                            last_alert = now
                            self.alerts += 1
                            self._alert_fn(f"Camera '{self.name}': {desc}", jpeg)
                            if self.alerts >= self.max_alerts:
                                self.stopped_reason = "alert limit reached"
                                break
                    errors = 0
                except Exception as exc:  # noqa: BLE001
                    errors += 1
                    log.warning("watch %s tick failed: %s", self.name, redact(str(exc)))
                    if errors >= 5:
                        self.stopped_reason = "repeated errors"
                        break
                if self._wait(self.sample_seconds):
                    break
        finally:
            elapsed = (self._clock() - self.started) / 60
            why = self.stopped_reason or ("stopped on request" if self.stop_evt.is_set() else "time is up")
            try:
                self._alert_fn(f"Stopped watching '{self.name}' ({why}) after {elapsed:.1f} min: "
                               f"{self.alerts} alert(s), {self.described} look(s), "
                               f"{self.skipped} quiet tick(s) skipped.", None)
            except Exception as exc:  # noqa: BLE001
                log.warning("watch end notice failed: %s", redact(str(exc)))
            with _WATCH_LOCK:
                if _WATCHERS.get(self.name) is self:
                    _WATCHERS.pop(self.name, None)


def start_watch(camera: str, minutes: int = 10, focus: str = "") -> dict[str, Any]:
    """Start a timed watch on one configured camera. Replaces a watch already running on it."""
    cam = _find(camera)
    cap = int(_cfg_num("watch_max_minutes", 120, 1, 1440))
    mins = _check_number(minutes, "minutes", 1, cap, integer=True)
    focus = _check_text(focus, "focus", 200)
    limit = int(_cfg_num("watch_max_concurrent", 4, 1, 16))
    with _WATCH_LOCK:
        old = _WATCHERS.pop(cam["name"], None)
        if old:
            old.stop()
        if len(_WATCHERS) >= limit:
            raise ValueError(f"{len(_WATCHERS)} watches are already running (limit {limit}). "
                             "Stop one first.")
        w = Watcher(cam, mins, focus)
        _WATCHERS[cam["name"]] = w
    w.start()
    return {"camera": cam["name"], "minutes": mins, "focus": focus,
            "sample_seconds": w.sample_seconds, "threshold": w.threshold}


def stop_watch(camera: str = "") -> list[str]:
    """Stop the watch on one camera, or all watches when ``camera`` is empty."""
    name = _check_text(camera, "camera", 80)
    target = _find(name)["name"] if name else ""
    with _WATCH_LOCK:
        names = [target] if target else list(_WATCHERS)
        stopped = []
        for n in names:
            w = _WATCHERS.pop(n, None)
            if w:
                w.stop()
                stopped.append(n)
    return stopped


def watch_status() -> list[dict[str, Any]]:
    with _WATCH_LOCK:
        items = list(_WATCHERS.values())
    return [{"camera": w.name, "minutes": w.minutes, "elapsed_s": int(time.time() - w.started),
             "looks": w.described, "skipped": w.skipped, "alerts": w.alerts} for w in items]


# ---------------------------------------------------------------- tools

_MINUTES_RX = re.compile(r"\bfor\s+(?:about\s+)?(\d{1,4})\s*(h(?:ours?|rs?)?|m(?:in(?:ute)?s?)?)\b", re.IGNORECASE)


def _camera_from_text(text: str, m: re.Match[str]) -> dict[str, Any]:
    low = text.lower()
    for c in cameras():
        if c["name"].lower() in low:
            return {"camera": c["name"]}
    return {}


def _watch_args_from_text(text: str, m: re.Match[str]) -> dict[str, Any]:
    args = _camera_from_text(text, m)
    t = _MINUTES_RX.search(text)
    if t:
        n = int(t.group(1))
        args["minutes"] = n * 60 if t.group(2).lower().startswith("h") else n
    return args


def _listening_args(text: str, m: re.Match[str]) -> dict[str, Any]:
    if re.search(r"\b(?:pause|stop)\b", text, re.IGNORECASE):
        return {"action": "pause"}
    if re.search(r"\b(?:resume|start)\b", text, re.IGNORECASE):
        return {"action": "resume"}
    return {"action": "status"}


def _look_one(cam: dict[str, Any]) -> str:
    try:
        text = _describe_cam(cam)
    except Exception as exc:
        return f"{cam['name']}: could not look ({redact(str(exc))})"
    record(cam["name"], text, kind="look")
    return f"{cam['name']}: {text}"


@tool("look", "Look through a camera and say what is there. "
              "Args: camera (a configured camera name; empty = every camera).",
      integration="cameras",
      triggers=(r"\bwhat (?:do|can) you see\b", r"\b(?:check|look at|show me)\b.{0,20}\bcameras?\b",
                r"\blook at the (?:webcam|camera)\b"),
      args_from_text=_camera_from_text)
def look(camera: str = "") -> str:
    name = _check_text(camera, "camera", 80)
    cams = cameras()
    if not cams:
        return "No cameras are configured. Add them under integrations.cameras in config.yaml."
    if name:
        return _look_one(_find(name))
    return "\n".join(_look_one(c) for c in cams)


@tool("camera_history", "What a camera saw recently. Args: camera (configured name, empty = all), hours (default 24).",
      integration="cameras",
      triggers=(r"\bwhat did (?:the )?(?:camera|you) (?:see|catch)\b", r"\bcamera (?:history|log)\b"),
      args_from_text=_camera_from_text)
def camera_history(camera: str = "", hours: float = 24) -> str:
    name = _check_text(camera, "camera", 80)
    if name:
        name = _find(name)["name"]
    rows = history(name, hours, limit=30)
    if not rows:
        return "No camera history in that time window."
    return f"Camera history, last {hours:g} hours ({len(rows)} entries):\n" + _fmt_rows(rows)


@tool("camera_digest", "Summarize everything the cameras saw. Args: hours (default 24).",
      integration="cameras", triggers=(r"\bcamera digest\b", r"\bsummar\w+ (?:of )?(?:the )?cameras?\b"))
def camera_digest(hours: float = 24) -> str:
    rows = history("", hours, limit=300)
    if not rows:
        return "The cameras have nothing recorded in that time window."
    changes = [r for r in rows if r["changed"]]
    if config.load().demo:
        return (f"Camera digest, last {hours:g} hours (demo data): {len(rows)} looks, "
                f"{len(changes)} changes. Mostly quiet.")
    from ..models import chat
    log_text = _fmt_rows(list(reversed(rows)))
    return chat(f"Camera log for the last {hours:g} hours (oldest first):\n{log_text}\n\n"
                "Write a short digest: what happened, anything unusual, and when. "
                "Skip repeated 'nothing changed' entries. Use plain sentences.",
                purpose="crew", agent_id="cameras")


@tool("watch_camera",
      "Watch a camera for a set time and alert, with a photo, when something changes. "
      "Args: camera (configured name), minutes (whole number, 1 up to the configured maximum, default 10), "
      "focus (optional short text: what to look out for).",
      integration="cameras", writes=True,
      triggers=(r"\bwatch (?:the )?[\w' -]{2,40}?(?: camera| cam)? for \d+\s*(?:m|h)",),
      args_from_text=_watch_args_from_text)
def watch_camera(camera: str, minutes: int = 10, focus: str = "") -> str:
    info = start_watch(camera, minutes, focus)
    extra = f", looking out for: {info['focus']}" if info["focus"] else ""
    return (f"Watching '{info['camera']}' for {info['minutes']} min{extra}. I check every "
            f"{info['sample_seconds']:g} s and only send an alert, with a photo, when it changes.")


@tool("stop_watching_camera", "Stop a timed camera watch. Args: camera (configured name; empty = all watches).",
      integration="cameras", writes=True,
      triggers=(r"\bstop watching\b",), args_from_text=_camera_from_text)
def stop_watching_camera(camera: str = "") -> str:
    stopped = stop_watch(camera)
    return ("Stopped watching: " + ", ".join(stopped)) if stopped else "No camera watch was running."


@tool("camera_watches", "List the camera watches that are running.",
      integration="cameras", triggers=(r"\bwhich cameras (?:are you|am i) watching\b", r"\bcamera watches\b"))
def camera_watches() -> str:
    rows = watch_status()
    if not rows:
        return "No camera watches are running."
    return "\n".join(f"{r['camera']}: {r['minutes']} min watch, {r['elapsed_s'] // 60} min in, "
                     f"{r['looks']} look(s), {r['alerts']} alert(s)" for r in rows)


@tool("camera_listening",
      "Pause, resume or check the camera audio listener. Args: action ('pause', 'resume' or 'status').",
      integration="cameras", writes=True, model_callable=False,
      triggers=(r"\b(?:pause|stop|resume|start)\s+(?:the\s+)?camera (?:listening|audio)\b",
                r"\bis the camera listener (?:on|running|paused)\b"),
      args_from_text=_listening_args)
def camera_listening(action: str = "status") -> str:
    from . import camera_listener
    act = _check_text(action, "action", 10).lower()
    if act not in {"pause", "resume", "status"}:
        raise ValueError("action must be 'pause', 'resume' or 'status'")
    if act == "pause":
        camera_listener.set_paused(True)
    elif act == "resume":
        camera_listener.set_paused(False)
    on = bool(_cfg().get("listener_enabled"))
    state = "paused" if camera_listener.is_paused() else "listening"
    return f"Camera listener: {state} ({'enabled' if on else 'not enabled in config'})."


# ---------------------------------------------------------------- watch loop

def watch_once(last: dict[str, str]) -> list[str]:
    """One pass over every camera. Returns the alerts raised. ``last`` is updated in place."""
    cfg = _cfg()
    alerts: list[str] = []
    for cam in cameras():
        name = cam["name"]
        try:
            jpeg = _snapshot_cam(cam)
            text = _describe_cam(cam, image=jpeg, fast=True)
        except Exception as exc:
            log.warning("camera %s failed: %s", name, redact(str(exc)))
            continue
        prev = last.get(name)
        changed = prev is not None and significant_change(prev, text)
        record(name, text, changed=changed, kind="watch")
        last[name] = text
        if changed and cfg.get("alert_on_change", True):
            msg = f"Camera '{name}' changed: {text}"
            alerts.append(msg)
            _emit(msg, jpeg)
    return alerts


def run_camera_watch(max_cycles: int | None = None,
                     sleep: Callable[[float], None] = time.sleep) -> None:
    """Blocking loop: look at every camera each interval until interrupted.
    With ``listener_enabled`` the 24/7 audio listener runs alongside it."""
    if _cfg().get("listener_enabled") and max_cycles is None:
        from . import camera_listener
        try:
            camera_listener.start_background()
        except Exception as exc:  # noqa: BLE001 - the picture loop must keep running
            log.error("camera listener did not start: %s", redact(str(exc)))
    last: dict[str, str] = {}
    cycles = 0
    while max_cycles is None or cycles < max_cycles:
        watch_once(last)
        cycles += 1
        if max_cycles is not None and cycles >= max_cycles:
            break
        sleep(max(5.0, float(_cfg().get("interval_seconds", 300) or 300)))


def health() -> tuple[bool, str]:
    cams = cameras()
    if not cams:
        return False, "no cameras configured"
    if any(_kind(c["source"]) not in {"http", "demo"} for c in cams):
        try:
            _cv2()
        except RuntimeError as exc:
            return False, str(exc)
    if _cfg().get("listener_enabled"):
        from . import camera_listener
        ok, why = camera_listener.health()
        if not ok:
            return False, why
    return True, f"{len(cams)} camera(s) configured"
