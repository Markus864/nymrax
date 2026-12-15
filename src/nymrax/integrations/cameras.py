"""Cameras and vision: look through webcams / IP cameras, describe, remember, alert on change.

Each camera in config is ``{name, source}`` where source is a webcam index (``0``),
an RTSP URL, or an HTTP(S) snapshot URL. Passwords can stay out of config.yaml:
write ``rtsp://user:${CAM1_PASSWORD}@host/stream`` and put ``CAM1_PASSWORD`` in .env.

Only text descriptions are stored (never images), in ``<data_dir>/cameras.db``.
"""
from __future__ import annotations

import difflib
import logging
import re
import sqlite3
import threading
import time
from typing import Any, Callable, Optional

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
              "Optional: Ollama with a vision model (moondream or llava) to keep images fully local"),
    settings={
        "enabled": False,
        "cameras": [],            # [{"name": "front door", "source": "rtsp://user:${CAM1_PASSWORD}@host/stream"}]
        "vision_provider": "",    # empty = same provider as models.chat main
        "vision_model": "",       # e.g. moondream or llava when vision_provider is ollama
        "interval_seconds": 300,
        "history_days": 14,
        "alert_on_change": True,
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


def _find(camera: Any) -> dict[str, Any]:
    if isinstance(camera, dict):
        return camera
    cams = cameras()
    if not camera and len(cams) == 1:
        return cams[0]
    want = str(camera).strip().lower()
    for c in cams:
        if c["name"].lower() == want:
            return c
    for c in cams:
        if want and (want in c["name"].lower() or c["name"].lower() in want):
            return c
    names = ", ".join(c["name"] for c in cams) or "none configured"
    raise ValueError(f"unknown camera '{camera}'. Known cameras: {names}")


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
    return "other"  # file path or anything else OpenCV can open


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


def snapshot(camera: Any) -> bytes:
    """Grab one frame from a camera and return JPEG bytes."""
    cam = _find(camera)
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


# ---------------------------------------------------------------- vision

def _vision_kwargs() -> dict[str, Any]:
    cfg = _cfg()
    kw: dict[str, Any] = {}
    provider = (cfg.get("vision_provider") or "").strip()
    model = (cfg.get("vision_model") or "").strip()
    if provider:
        kw["provider"] = provider
        if not model:
            from ..models.providers import CATALOG
            model = CATALOG[provider].default_model if provider in CATALOG else ""
    if model:
        kw["model"] = model
    return kw


def describe(camera: Any, prompt: str = "", image: Optional[bytes] = None) -> str:
    """Take a snapshot (or use ``image``) and describe it with the vision model."""
    cam = _find(camera)
    if config.load().demo:
        return _DEMO_TEXT.get(cam["name"].lower(), "A room with ordinary furniture. Nothing unusual (demo data).")
    from ..models import chat
    img = image if image is not None else snapshot(cam)
    return chat(prompt.strip() or _DESCRIBE_PROMPT, images=[img], agent_id="cameras", **_vision_kwargs())


# ---------------------------------------------------------------- history

def _db() -> sqlite3.Connection:
    con = sqlite3.connect(str(config.load().data_dir / "cameras.db"))
    con.execute("CREATE TABLE IF NOT EXISTS captures ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, camera TEXT NOT NULL, "
                "description TEXT NOT NULL, changed INTEGER NOT NULL DEFAULT 0, kind TEXT NOT NULL DEFAULT 'look')")
    con.execute("CREATE INDEX IF NOT EXISTS idx_captures_ts ON captures(ts)")
    return con


def record(camera: str, description: str, changed: bool = False, kind: str = "look",
           ts: Optional[float] = None) -> None:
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
    since = time.time() - float(hours) * 3600
    sql, args = "SELECT ts, camera, description, changed, kind FROM captures WHERE ts >= ?", [since]
    if camera:
        sql += " AND lower(camera) = ?"
        args.append(camera.strip().lower())
    sql += " ORDER BY ts DESC LIMIT ?"
    args.append(int(limit))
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


# ---------------------------------------------------------------- change detection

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


def _alert(text: str) -> None:
    try:
        from .. import notify  # type: ignore
        notify.notify(text)
    except Exception as exc:  # no notify module or no channel configured: log only
        log.info("alert (not delivered: %s): %s", exc.__class__.__name__, text)


# ---------------------------------------------------------------- tools

def _camera_from_text(text: str, m: re.Match[str]) -> dict[str, Any]:
    low = text.lower()
    for c in cameras():
        if c["name"].lower() in low:
            return {"camera": c["name"]}
    return {}


def _look_one(cam: dict[str, Any]) -> str:
    try:
        text = describe(cam)
    except Exception as exc:
        return f"{cam['name']}: could not look ({redact(str(exc))})"
    record(cam["name"], text, kind="look")
    return f"{cam['name']}: {text}"


@tool("look", "Look through a camera and say what is there. Args: camera (name; empty = every camera).",
      integration="cameras",
      triggers=(r"\bwhat (?:do|can) you see\b", r"\b(?:check|look at|show me)\b.{0,20}\bcameras?\b",
                r"\blook at the (?:webcam|camera)\b"),
      args_from_text=_camera_from_text)
def look(camera: str = "") -> str:
    cams = cameras()
    if not cams:
        return "No cameras are configured. Add them under integrations.cameras in config.yaml."
    if camera:
        return _look_one(_find(camera))
    return "\n".join(_look_one(c) for c in cams)


@tool("camera_history", "What a camera saw recently. Args: camera, hours (default 24).",
      integration="cameras",
      triggers=(r"\bwhat did (?:the )?(?:camera|you) (?:see|catch)\b", r"\bcamera (?:history|log)\b"),
      args_from_text=_camera_from_text)
def camera_history(camera: str = "", hours: float = 24) -> str:
    rows = history(camera, hours, limit=30)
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


# ---------------------------------------------------------------- watch loop

def watch_once(last: dict[str, str]) -> list[str]:
    """One pass over every camera. Returns the alerts raised. ``last`` is updated in place."""
    cfg = _cfg()
    alerts: list[str] = []
    for cam in cameras():
        name = cam["name"]
        try:
            text = describe(cam)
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
            _alert(msg)
    return alerts


def run_camera_watch(max_cycles: Optional[int] = None,
                     sleep: Callable[[float], None] = time.sleep) -> None:
    """Blocking loop: look at every camera each interval until interrupted."""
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
    return True, f"{len(cams)} camera(s) configured"
