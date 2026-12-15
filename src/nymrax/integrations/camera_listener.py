"""24/7 camera audio listener: hears what the cameras hear, alerts on alarms and distress.

For every RTSP camera it reads the audio track with ffmpeg and runs, on this computer only:

* a smoke / carbon-monoxide alarm detector (loud, mostly in a ~3 kHz band, sustained, and three
  beeps within 8 seconds);
* a speech detector that cuts the audio into utterances, transcribes them with faster-whisper
  and checks the words against a list of distress phrases (``listener_distress_phrases``).

An alert carries a photo (one frame from the camera, described by the fast vision model) and goes
through the same channel as the other camera alerts (``cameras._alert``: Slack photo, else notify).

Privacy contract:

* Nothing but TEXT is kept: transcripts and short notes in the vault under
  ``11-Logs/cameras/<date>.md``, pruned after ``listener_log_days``. No audio and no pictures
  are written to disk. Audio never leaves this computer (whisper runs locally).
* It only runs when ``integrations.cameras.listener_enabled`` is true.
* Saying the pause phrase ("stop listening") or ``camera_listening pause`` stops all logging and
  distress alerts until the resume phrase. The smoke-alarm detector stays on while paused because
  it keeps no words, only a beep pattern.
* While the assistant itself is speaking (or for a moment after) the audio is thrown away, so it
  never transcribes its own voice.

Run it with ``nymrax run cameras`` (starts it next to the picture watcher) or call
``run_camera_listener()``.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import math
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .. import config
from . import cameras as cams

log = logging.getLogger("nymrax.camera_listener")

SR = 16000
FRAME = 320                      # 20 ms at 16 kHz
LOG_DIR = "11-Logs/cameras"
JUNK = {"you", "thank you.", "thanks for watching!", "thank you for watching.", ".", "bye.", "so", "uh", "um",
        "thank you", "thanks for watching", "bye"}
SPEAKING_HOLD_SECONDS = 1.5      # keep ignoring audio this long after the assistant stops talking


# ---------------------------------------------------------------- settings

def _as_str_list(value: Any, limit: int = 50, max_len: int = 60) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for v in value:
        if isinstance(v, str) and v.strip() and len(v.strip()) <= max_len:
            out.append(v.strip())
    return out[:limit]


@dataclass
class ListenerSettings:
    cameras: list[str] = field(default_factory=list)
    whisper_model: str = "base.en"
    language: str = "en"
    distress_phrases: list[str] = field(default_factory=list)
    alarm_detection: bool = True
    band_hz: tuple[float, float] = (2900.0, 3700.0)
    beeps: int = 3
    window_s: float = 8.0
    cooldown_s: float = 600.0
    log_days: int = 30
    pause_phrase: str = "stop listening"
    resume_phrase: str = "start listening"

    @classmethod
    def from_config(cls) -> ListenerSettings:
        cfg = cams._cfg()
        band = cfg.get("listener_alarm_band_hz") or [2900, 3700]
        try:
            lo, hi = sorted(float(b) for b in band[:2])
            if not (100 <= lo < hi <= SR / 2):
                raise ValueError
        except (TypeError, ValueError):
            lo, hi = 2900.0, 3700.0
        return cls(
            cameras=_as_str_list(cfg.get("listener_cameras")),
            whisper_model=str(cfg.get("listener_whisper_model") or "base.en")[:40],
            language=str(cfg.get("listener_language") or "en")[:8],
            distress_phrases=_as_str_list(cfg.get("listener_distress_phrases")),
            alarm_detection=bool(cfg.get("listener_alarm_detection", True)),
            band_hz=(lo, hi),
            beeps=int(cams._cfg_num("listener_alarm_beeps", 3, 2, 10)),
            window_s=cams._cfg_num("listener_alarm_window_seconds", 8, 2, 60),
            cooldown_s=cams._cfg_num("listener_alert_cooldown_seconds", 600, 0, 86400),
            log_days=int(cams._cfg_num("listener_log_days", 30, 1, 3650)),
            pause_phrase=str(cfg.get("listener_pause_phrase") or "stop listening")[:40],
            resume_phrase=str(cfg.get("listener_resume_phrase") or "start listening")[:40],
        )


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("’", "'").lower()).strip()


def compile_phrases(phrases: list[str]) -> re.Pattern[str] | None:
    """Plain phrases (not regexes) to one pattern. Whole words only, any spacing."""
    parts = []
    for p in phrases:
        words = _norm(p).split()
        if words:
            parts.append(r"\s+".join(re.escape(w) for w in words))
    if not parts:
        return None
    return re.compile(r"(?<![\w'])(?:" + "|".join(parts) + r")(?![\w'])", re.IGNORECASE)


def match_distress(text: str, phrases: list[str]) -> str | None:
    """The distress phrase found in ``text`` (as written in the transcript), or None."""
    rx = compile_phrases(phrases)
    if rx is None:
        return None
    m = rx.search(_norm(text).replace("!", " ").replace(",", " "))
    return m.group(0) if m else None


# ---------------------------------------------------------------- pause state

_STATE_LOCK = threading.Lock()
_PAUSED = False
_PAUSED_LOADED = False


def _state_path():
    return config.load().data_dir / "camera_listener.json"


def is_paused() -> bool:
    global _PAUSED, _PAUSED_LOADED
    with _STATE_LOCK:
        if not _PAUSED_LOADED:
            try:
                _PAUSED = bool(json.loads(_state_path().read_text(encoding="utf-8")).get("paused", False))
            except (OSError, ValueError):
                _PAUSED = False
            _PAUSED_LOADED = True
        return _PAUSED


def set_paused(value: bool) -> None:
    global _PAUSED, _PAUSED_LOADED
    with _STATE_LOCK:
        _PAUSED, _PAUSED_LOADED = bool(value), True
        try:
            _state_path().write_text(json.dumps({"paused": _PAUSED, "changed": datetime.now().isoformat(
                timespec="seconds")}), encoding="utf-8")
        except OSError as exc:
            log.warning("could not save the listener state: %s", exc)


def reset_state_cache() -> None:
    """Forget the in-memory pause flag (tests, config reloads)."""
    global _PAUSED_LOADED
    with _STATE_LOCK:
        _PAUSED_LOADED = False


# ---------------------------------------------------------------- the assistant's own voice

_MUTE_UNTIL = 0.0


def mute_for(seconds: float) -> None:
    """Ignore camera audio for a while (call this when the assistant starts to speak)."""
    global _MUTE_UNTIL
    _MUTE_UNTIL = max(_MUTE_UNTIL, time.time() + max(0.0, float(seconds)))


def assistant_speaking() -> bool:
    """True while the assistant is speaking, or just after.

    Uses ``voice.SPEAKING`` (a ``threading.Event``) when the voice module provides one, and
    ``mute_for()`` otherwise."""
    if time.time() < _MUTE_UNTIL:
        return True
    voice = sys.modules.get("nymrax.integrations.voice")
    ev = getattr(voice, "SPEAKING", None) if voice else None
    try:
        return bool(ev is not None and ev.is_set())
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------- audio analysis (pure numpy)

def band_ratio(x: Any, sr: int = SR, lo: float = 2900.0, hi: float = 3700.0) -> float:
    """Share of the (150 Hz and up) energy of a frame that sits in the lo-hi band."""
    import numpy as np
    x = np.asarray(x, dtype=np.float32)
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    freqs = np.fft.rfftfreq(len(x), 1.0 / sr)
    total = float(spec[freqs > 150].sum()) + 1e-9
    return float(spec[(freqs >= lo) & (freqs <= hi)].sum() / total)


def frame_rms(x: Any) -> float:
    import numpy as np
    x = np.asarray(x, dtype=np.float32)
    return float(math.sqrt(float(np.mean(x * x)) + 1e-9))


class AudioProcessor:
    """Turns a stream of 16 kHz mono int16 audio into events.

    Feed raw bytes with :meth:`feed_bytes`. ``on_alarm()`` is called when the beep pattern of a
    smoke or CO alarm is heard. ``on_utterance(audio)`` gets a float32 array (-1..1) for every
    stretch of speech. Time is counted in audio samples, so it works faster than real time too.
    """

    def __init__(self, settings: ListenerSettings, on_alarm: Callable[[], None],
                 on_utterance: Callable[[Any], None]) -> None:
        self.s = settings
        self.on_alarm = on_alarm
        self.on_utterance = on_utterance
        self._buf = b""
        self.reset()

    def reset(self) -> None:
        self._buf = b""
        self.floor = 150.0
        self.t = 0.0
        self.speech: list[Any] = []
        self.pre: list[Any] = []
        self.in_speech = False
        self.quiet = 0
        self.beeps: list[float] = []
        self.beep_run = 0

    def feed_bytes(self, raw: bytes) -> None:
        import numpy as np
        self._buf += raw
        n = FRAME * 2
        while len(self._buf) >= n:
            chunk, self._buf = self._buf[:n], self._buf[n:]
            self.feed_frame(np.frombuffer(chunk, dtype=np.int16).astype(np.float32))

    def feed_frame(self, x: Any) -> None:
        import numpy as np
        self.t += FRAME / SR
        rms = frame_rms(x)
        # --- smoke / CO alarm: loud, mostly in the band, sustained 0.3 s, N beeps within the window
        if self.s.alarm_detection:
            if rms > max(400.0, self.floor * 4) and band_ratio(x, SR, *self.s.band_hz) > 0.5:
                self.beep_run += 1
            else:
                if self.beep_run >= 15:
                    self.beeps = [b for b in self.beeps if self.t - b < self.s.window_s] + [self.t]
                    if len(self.beeps) >= self.s.beeps:
                        self.beeps = []
                        self.on_alarm()
                self.beep_run = 0
        # --- speech: energy VAD with an adaptive noise floor
        if not self.in_speech:
            self.floor = 0.995 * self.floor + 0.005 * min(rms, self.floor * 2)
            self.pre = (self.pre + [x])[-15:]                    # 300 ms of pre-roll
            if rms > max(300.0, self.floor * 3):
                self.in_speech, self.quiet, self.speech = True, 0, list(self.pre)
        else:
            self.speech.append(x)
            self.quiet = self.quiet + 1 if rms < max(250.0, self.floor * 2) else 0
            if self.quiet >= 50 or len(self.speech) >= 1250:     # 1 s of quiet, or 25 s at most
                if len(self.speech) >= 30:                        # at least 0.6 s
                    audio = np.concatenate(self.speech) / 32768.0
                    self.on_utterance(audio.astype(np.float32))
                self.in_speech, self.speech, self.pre, self.quiet = False, [], [], 0


# ---------------------------------------------------------------- text logs (the only thing kept)

_LOG_LOCK = threading.Lock()


def vault_log(camera: str, kind: str, text: str) -> None:
    """Append one text line to today's camera log in the vault. Never raises."""
    from ..memory import vault
    now = datetime.now()
    rel = f"{LOG_DIR}/{now:%Y-%m-%d}.md"
    line = f"- {now:%H:%M:%S} **{camera}** {kind}: {text.strip()[:600]}"
    try:
        with _LOG_LOCK:
            if not vault.read(rel):
                line = (f"# Camera log {now:%Y-%m-%d}\n\nTranscripts and notes from the cameras. "
                        f"Text only: no audio or pictures are stored.\n\n" + line)
            vault.append(rel, line)
    except Exception as exc:  # noqa: BLE001 - a log problem must not stop the listener
        log.warning("could not write the camera log: %s", exc)


def prune_logs(days: int) -> int:
    """Delete camera log files older than ``days``. Returns how many were removed."""
    from ..memory import vault
    folder = vault.root() / LOG_DIR
    if not folder.is_dir():
        return 0
    cutoff = datetime.now().date() - timedelta(days=days)
    removed = 0
    for f in folder.glob("*.md"):
        try:
            if datetime.strptime(f.stem, "%Y-%m-%d").date() < cutoff:
                f.unlink()
                removed += 1
        except ValueError:
            continue
    return removed


# ---------------------------------------------------------------- the listener

def _ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("ffmpeg is not installed (needed to read camera audio). Install it and retry")
    return exe


class CameraListener:
    """Owns the per-camera audio threads and the transcriber. Everything that touches hardware
    or a model is injectable (``transcribe``, ``grab``, ``describe``, ``notify``) so the logic
    can be tested with synthetic audio."""

    def __init__(self, settings: ListenerSettings | None = None, *,
                 transcribe: Callable[[Any], str] | None = None,
                 grab: Callable[[str], bytes] | None = None,
                 describe: Callable[[str, bytes], str] | None = None,
                 notify: Callable[[str, bytes | None], None] | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.s = settings or ListenerSettings.from_config()
        self._transcribe = transcribe or self._whisper_transcribe
        self._grab = grab or (lambda name: cams.snapshot(name))
        self._describe = describe or (lambda name, jpeg: cams.describe(name, image=jpeg, fast=True))
        self._notify = notify or cams._emit
        self._clock = clock
        self._distress = compile_phrases(self.s.distress_phrases)
        self._last_alert: dict[str, float] = {}
        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=50)
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._model: Any = None

    # ---- alerts
    def raise_alert(self, camera: str, key: str, text: str) -> bool:
        """Alert once per cooldown per (camera, kind). Includes a described photo when possible."""
        now = self._clock()
        k = f"{camera}:{key}"
        if now - self._last_alert.get(k, -1e12) < self.s.cooldown_s:
            return False
        self._last_alert[k] = now
        jpeg: bytes | None = None
        scene = ""
        try:
            jpeg = self._grab(camera)
            scene = self._describe(camera, jpeg).strip()
        except Exception as exc:  # noqa: BLE001 - the alert still goes out, without a picture
            log.warning("no picture for the %s alert on %s: %s", key, camera, cams.redact(str(exc)))
        msg = f"ALERT on '{camera}': {text}" + (f"\nScene: {scene}" if scene else "")
        try:
            self._notify(msg, jpeg)
        except Exception as exc:  # noqa: BLE001
            log.error("alert not delivered: %s", cams.redact(str(exc)))
        vault_log(camera, "ALERT", text)
        return True

    def _async(self, fn: Callable[..., Any], *args: Any) -> None:
        threading.Thread(target=fn, args=args, daemon=True).start()

    def on_alarm(self, camera: str) -> None:
        self._async(self.raise_alert, camera, "alarm", "sounds like a smoke or CO alarm beeping")

    # ---- text
    def handle_text(self, camera: str, text: str) -> str:
        """Process one transcript. Returns what happened: ignored, paused, resumed, logged, distress."""
        t = text.strip()
        if not t or _norm(t).strip(".!? ") in {_norm(j).strip(".!? ") for j in JUNK}:
            return "ignored"
        low = _norm(t)
        words = len(low.split())
        pause_p, resume_p = _norm(self.s.pause_phrase), _norm(self.s.resume_phrase)
        if pause_p and pause_p in low and words <= len(pause_p.split()) + 3:
            if not is_paused():
                set_paused(True)
                self._notify(f"Camera listening paused (heard on '{camera}'). "
                             f"Say \"{self.s.resume_phrase}\" to resume.", None)
            return "paused"
        if resume_p and resume_p in low and words <= len(resume_p.split()) + 3:
            if is_paused():
                set_paused(False)
                self._notify(f"Camera listening resumed (heard on '{camera}').", None)
                vault_log(camera, "note", "listening resumed")
            return "resumed"
        if is_paused():
            return "paused"
        vault_log(camera, "heard", t)
        hit = match_distress(t, self.s.distress_phrases) if self._distress else None
        if hit:
            self._async(self.raise_alert, camera, "distress", f'heard "{t[:200]}"')
            return "distress"
        return "logged"

    # ---- transcription
    def _whisper_transcribe(self, audio: Any) -> str:
        if self._model is None:
            try:
                from faster_whisper import WhisperModel  # type: ignore
            except ImportError as exc:
                raise RuntimeError('faster-whisper is not installed. Run: pip install "nymrax[voice]"') from exc
            self._model = WhisperModel(self.s.whisper_model, device="auto", compute_type="auto")
        segs, _ = self._model.transcribe(audio, language=self.s.language or None, vad_filter=True,
                                         beam_size=1, condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segs if getattr(s, "no_speech_prob", 0.0) < 0.6).strip()

    def process_audio(self, camera: str, audio: Any) -> str:
        """Transcribe one utterance and handle the text. Errors are logged, never raised."""
        try:
            text = self._transcribe(audio)
        except Exception as exc:  # noqa: BLE001
            log.error("transcription failed: %s", cams.redact(str(exc)))
            return "error"
        return self.handle_text(camera, text) if text else "silence"

    # ---- threads
    def _stream_once(self, name: str, url: str) -> None:
        cmd = [_ffmpeg(), "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", url,
               "-vn", "-ac", "1", "-ar", str(SR), "-f", "s16le", "pipe:1"]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=flags)
        log.info("listening to '%s'", name)
        ap = AudioProcessor(self.s, lambda: self.on_alarm(name),
                            lambda audio: self._offer(name, audio))
        try:
            while not self._stop.is_set():
                raw = proc.stdout.read(FRAME * 2 * 5) if proc.stdout else b""
                if not raw:
                    raise RuntimeError("the audio stream ended")
                if assistant_speaking():
                    ap.reset()              # never transcribe the assistant's own voice
                    continue
                ap.feed_bytes(raw)
        finally:
            proc.kill()

    def _offer(self, name: str, audio: Any) -> None:
        try:
            self._queue.put_nowait((name, audio))
        except queue.Full:
            log.warning("transcriber is behind; dropped one utterance")

    def _stream_loop(self, name: str, url: str) -> None:
        backoff = 5.0
        while not self._stop.is_set():
            try:
                self._stream_once(name, url)
                backoff = 5.0
            except Exception as exc:  # noqa: BLE001
                log.warning("audio from '%s' stopped: %s", name, cams.redact(str(exc)))
            if self._stop.wait(backoff):
                return
            backoff = min(backoff * 2, 300.0)

    def _transcriber_loop(self) -> None:
        last_prune = 0.0
        while not self._stop.is_set():
            if time.time() - last_prune > 86400:
                prune_logs(self.s.log_days)
                last_prune = time.time()
            try:
                name, audio = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue
            self.process_audio(name, audio)

    def targets(self) -> list[tuple[str, str]]:
        """(name, rtsp url) of the cameras to listen to. Names come only from the owner's config."""
        wanted = [cams._find(n)["name"] for n in self.s.cameras]
        out = []
        for c in cams.cameras():
            if wanted and c["name"] not in wanted:
                continue
            if cams._kind(c["source"]) == "rtsp":
                out.append((c["name"], cams.expand_env(str(c["source"]))))
        return out

    def start(self) -> list[str]:
        if config.load().demo:
            raise RuntimeError("the audio listener needs real cameras and does not run in demo mode")
        targets = self.targets()
        if not targets:
            raise RuntimeError("no RTSP cameras to listen to. Add one under integrations.cameras.cameras")
        _ffmpeg()
        self._threads = [threading.Thread(target=self._transcriber_loop, daemon=True, name="listener-stt")]
        self._threads += [threading.Thread(target=self._stream_loop, args=(n, u), daemon=True,
                                           name=f"listener-{n}") for n, u in targets]
        for t in self._threads:
            t.start()
        return [n for n, _ in targets]

    def stop(self) -> None:
        self._stop.set()


_LISTENER: CameraListener | None = None


def start_background() -> list[str]:
    """Start the listener threads in this process (used next to the picture watcher)."""
    global _LISTENER
    if _LISTENER is not None:
        return []
    _LISTENER = CameraListener()
    names = _LISTENER.start()
    log.info("camera listener started on: %s", ", ".join(names))
    return names


def run_camera_listener() -> None:
    """Blocking entry point: listen until interrupted."""
    names = start_background()
    log.info("listening on %s (Ctrl+C to stop)", ", ".join(names))
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        if _LISTENER:
            _LISTENER.stop()


def health() -> tuple[bool, str]:
    problems = []
    if not shutil.which("ffmpeg"):
        problems.append("ffmpeg is not installed")
    if importlib.util.find_spec("faster_whisper") is None:
        problems.append('faster-whisper is missing (pip install "nymrax[voice]")')
    if importlib.util.find_spec("numpy") is None:
        problems.append("numpy is missing")
    if not any(cams._kind(c["source"]) == "rtsp" for c in cams.cameras()) and not config.load().demo:
        problems.append("no RTSP camera to listen to")
    return (False, "audio listener: " + "; ".join(problems)) if problems else (True, "audio listener ready")
