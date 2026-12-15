"""Voice: speech-to-text, text-to-speech and a hands-free wake-word conversation loop.

* Speech to text: faster-whisper, on your own machine. Two models: a tiny one
  (default ``tiny.en``) that only listens for the wake word, and a bigger one
  (default ``small.en``) that transcribes what you say.
* Text to speech: ElevenLabs (cloud, your own key, streamed as raw 24 kHz PCM
  so audio starts quickly), then Kokoro (local, free, you download two model
  files), then the system voice (pyttsx3, macOS ``say``, ``espeak-ng``) as the
  always-available fallback. Repeated ElevenLabs failures are logged and, after
  a streak, switch it off automatically until you delete a flag file.
* ``run_voice_loop()``: listens on the microphone for the wake word (or an
  optional double clap), says a short acknowledgement, then keeps the
  conversation going for about 30 seconds of silence. Replies are scrubbed so
  markdown, code, links, emoji and "computer-speak" are never read aloud, and
  the microphone is muted while Nymrax speaks so it never hears itself.
  Create the kill-switch file (default ``<data_dir>/voice.off``) to stop it.

Everything optional is imported lazily, so this module loads without any of
the voice packages installed. In demo mode nothing touches the microphone,
the speaker or the network.
"""
from __future__ import annotations

import collections
import contextlib
import difflib
import importlib.util
import logging
import math
import platform
import re
import shutil
import subprocess
import threading
import time
import wave
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional

from .. import config
from ..tools import tool
from .base import Integration, Secret

log = logging.getLogger("nymrax.voice")

INTEGRATION = Integration(
    name="voice",
    label="Voice (speech in, speech out)",
    category="voice",
    description=("Talk to Nymrax. Local speech-to-text with faster-whisper, a separate wake-word detector, "
                 "spoken answers through ElevenLabs, Kokoro or your system voice, and a hands-free "
                 "conversation loop."),
    secrets=(
        Secret("ELEVENLABS_API_KEY", "ElevenLabs API key (only for the elevenlabs voice)",
               "https://elevenlabs.io/app/settings/api-keys", optional=True),
    ),
    pip_extra="voice",
    software=("PortAudio (microphone and speaker)", "ffmpeg (optional, for odd audio formats)"),
    settings={
        "enabled": False,
        # speech to text
        "stt_engine": "faster-whisper",
        "stt_model": "small.en",         # model that transcribes your command
        "stt_language": "en",            # ".en" models are swapped for the multilingual one if this is not "en"
        # text to speech
        "tts_engine": "auto",            # auto | elevenlabs | kokoro | system
        "elevenlabs_voice_id": "",
        "elevenlabs_model": "eleven_turbo_v2_5",
        "elevenlabs_output_format": "pcm_24000",   # raw PCM is streamed to the speaker as it arrives
        "elevenlabs_stability": 0.5,
        "elevenlabs_similarity": 0.8,
        "kokoro_model_path": "",         # path to kokoro-v1.0.onnx
        "kokoro_voices_path": "",        # path to voices-v1.0.bin
        "kokoro_voice": "af_heart",
        "kokoro_speed": 1.0,
        "tts_failure_limit": 3,          # this many ElevenLabs failures in a row ...
        "tts_failure_window_secs": 900,  # ... inside this many seconds switch ElevenLabs off (flag file)
        "play_audio": True,              # play the spoken audio on the local speaker
        "speak_tail_secs": 0.4,          # keep the microphone muted this long after speaking (room echo)
        # wake word
        "wake_word": "hey nymrax",
        "wake_aliases": [],              # extra spellings your speech-to-text tends to produce
        "wake_engine": "whisper",        # whisper | openwakeword (needs wake_model_path, see the training guide)
        "wake_model": "tiny.en",         # small fast model that only listens for the wake word
        "wake_model_path": "",           # trained openWakeWord .onnx file (wake_engine: openwakeword)
        "wake_threshold": 0.8,           # whisper: spelling similarity needed (0-1). openwakeword: model score
        "wake_window_secs": 2.5,         # rolling audio window the wake model looks at
        "wake_hop_secs": 0.5,            # how often it looks
        "wake_cooldown_secs": 3.0,       # ignore wake words for this long after one fires
        "wake_rms_gate": 0.005,          # skip the wake model when the window is this quiet
        "wake_threaded": True,           # run the wake model on its own thread
        "wake_ack": "phrase",            # phrase | sound | none  (what you hear when it wakes)
        "wake_ack_phrase": "Yeah, go ahead.",
        "wake_ack_sound": "",            # path to a .wav; empty = a short built-in beep
        # optional double clap
        "clap_wake": False,
        "clap_threshold": 15000,         # loudest sample, on a 16-bit scale (0-32767)
        "clap_min_gap_secs": 0.15,
        "clap_max_gap_secs": 0.8,
        "clap_cooldown_secs": 2.0,
        # conversation
        "conversation_idle_secs": 30.0,  # keep listening this long after the last thing you said
        "conversation_max_empty_turns": 2,   # stop after this many silent follow-up turns in a row
        "followup_turn_secs": 15.0,      # how long one follow-up turn waits for you to start talking
        "command_wait_secs": 8.0,        # after the wake word, how long to wait for the first command
        "empty_reply_phrase": "Didn't catch that. Say it again?",
        "scrub_phrases": [],             # extra phrases that must never be spoken (the reply is replaced)
        # microphone and voice-activity detection
        "kill_switch_file": "",          # empty = <data_dir>/voice.off
        "vad_energy": 0.01,              # loudness (RMS) that counts as speech
        "vad_silence_secs": 1.5,         # silence that ends an utterance
        "max_utterance_secs": 15.0,
        "input_device": "",              # empty = system default microphone
    },
    docs="integrations/voice.md",
    paid=False,
)

SAMPLE_RATE = 16000
_CHUNK = 1280  # 80 ms at 16 kHz
_CHUNK_SECS = _CHUNK / SAMPLE_RATE

# Whisper invents filler on near-silent audio. If that is all it returned, drop it.
_NOISE_HALLUCINATIONS = {
    "you", "thanks for watching", "thank you for watching", "thank you", "bye", ".", "...",
    "uh", "um", "uh huh", "okay", "yeah", "mmhm", "mmm", "hmm", "[music]", "[applause]", "[laughter]",
}

_EMOJI_RX = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\U0000FE0F\U0000200D]+", re.UNICODE)


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _cfg() -> dict[str, Any]:
    merged = dict(INTEGRATION.settings)
    merged.update(config.load().integration("voice"))
    return merged


def _demo() -> bool:
    return config.load().demo


def _have(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def _voice_dir() -> Path:
    d = config.load().data_dir / "voice"
    d.mkdir(parents=True, exist_ok=True)
    return d


def kill_switch_path() -> Path:
    raw = str(_cfg().get("kill_switch_file") or "").strip()
    return Path(raw).expanduser() if raw else config.load().data_dir / "voice.off"


def kill_switch_on() -> bool:
    return kill_switch_path().exists()


def _write_wav(path: Path, samples: Any, rate: int) -> Path:
    """Write mono audio (float -1..1 or int16, numpy array or bytes) as 16-bit WAV."""
    if isinstance(samples, (bytes, bytearray)):
        pcm = bytes(samples)
    else:
        import numpy as np
        arr = np.asarray(samples)
        if arr.dtype != np.int16:
            arr = (np.clip(arr, -1.0, 1.0) * 32767).astype(np.int16)
        pcm = arr.tobytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return path


def _silent_wav(path: Path, seconds: float = 0.3, rate: int = 16000) -> Path:
    return _write_wav(path, b"\x00\x00" * int(rate * seconds), rate)


def _beep_wav(path: Path, hz: float = 880.0, seconds: float = 0.12, rate: int = 16000) -> Path:
    """A short soft beep, made with the standard library so it needs no audio package."""
    n = int(rate * seconds)
    pcm = bytearray()
    for i in range(n):
        fade = min(1.0, i / (rate * 0.01), (n - i) / (rate * 0.02))   # 10 ms in, 20 ms out: no clicks
        v = int(9000 * fade * math.sin(2 * math.pi * hz * i / rate))
        pcm += v.to_bytes(2, "little", signed=True)
    return _write_wav(path, bytes(pcm), rate)


def _default_out_path(suffix: str = ".wav") -> Path:
    return _voice_dir() / f"say_{int(time.time() * 1000)}{suffix}"


# ---------------------------------------------------------------------------
# reply scrubber: make text fit for a speaker (or a subtitle) per channel
# ---------------------------------------------------------------------------
# Phrases that make an assistant sound like a manual or a call-centre script.
# When one slips through, the whole reply is replaced rather than half-edited.
_COMPUTER_SPEAK_RX = re.compile(
    r"(?:"
    r"\btype\s+[\"'‘“][^\"'’”]+[\"'’”]"
    r"|\bsay\s+[\"'‘“][^\"'’”]+[\"'’”]\s+to\b"
    r"|\bto\s+(?:check|route|trigger)\s+(?:your|the)\b"
    r"|\bre-?phrase\b|\bthat\s+routes\s+via\b|\bpredicate\s+missed\b|\bno\s+tool\s+routes\b"
    r"|\bhumming\s+along\b|\ball\s+systems\s+go\b|\bsmooth\s+sailing\b"
    r"|\bhow\s+can\s+i\s+(?:assist|help)\b|\bfeel\s+free\s+to\s+(?:ask|reach)\b"
    r"|\bhappy\s+to\s+help\b|\blet\s+me\s+know\s+if\b"
    r"|\bsure\s+thing\s*[!.]"
    r"|\bwhat\s+can\s+i\s+(?:assist|help|do\s+for)\s+you\b"
    r"|\bjust\s+here\s+to\s+help\b|\bhere\s+to\s+(?:help|assist)\s+you\b"
    r"|\bif\s+you\s+need\s+anything\b"
    r"|\banything\s+else\s+i\s+can\s+(?:help|assist|do)\b"
    r"|\bi(?:'|’)?m\s+(?:here|ready)\s+(?:to\s+)?(?:help|assist)\b|\bi\s+am\s+(?:here|ready)\s+(?:to\s+)?(?:help|assist)\b"
    r"|\bdon(?:'|’)?t\s+hesitate\s+to\s+ask\b"
    r"|\bis\s+there\s+anything\s+(?:else\s+)?(?:i\s+can|you\s+(?:need|want))\b"
    r"|\bas\s+an\s+ai\s+(?:language\s+)?model\b"
    r")",
    re.IGNORECASE,
)

# What each channel strips. "voice" is for a speaker, "subtitle" for on-screen captions (keeps links),
# "text" only removes computer-speak. Add your own with register_channel().
CHANNEL_RULES: dict[str, dict[str, bool]] = {
    "voice": {"markdown": True, "code": True, "urls": True, "emoji": True, "computer_speak": True},
    "subtitle": {"markdown": True, "code": True, "urls": False, "emoji": True, "computer_speak": True},
    "text": {"markdown": False, "code": False, "urls": False, "emoji": False, "computer_speak": True},
}


def register_channel(name: str, **rules: bool) -> None:
    """Add or change a scrubber channel. Rules: markdown, code, urls, emoji, computer_speak."""
    base = dict(CHANNEL_RULES["voice"])
    unknown = set(rules) - set(base)
    if unknown:
        raise ValueError(f"unknown scrub rule(s): {', '.join(sorted(unknown))}")
    base.update(rules)
    CHANNEL_RULES[name] = base


_FENCE_RX = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_TABLE_SEP_RX = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*$", re.MULTILINE)
_URL_RX = re.compile(r"(?:https?://|www\.)[^\s)>\]]+", re.IGNORECASE)


def _strip_markdown(text: str, *, keep_urls: bool) -> str:
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)                       # image -> alt text
    if keep_urls:
        text = re.sub(r"\[([^\]]+)\]\(([^)]*)\)", r"\1 (\2)", text)
    else:
        text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)                    # link -> its words
    text = _TABLE_SEP_RX.sub("", text)
    text = re.sub(r"^\s*\|", "", text, flags=re.MULTILINE).replace("|", ", ")
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)           # headings
    text = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", text, flags=re.MULTILINE)    # list markers
    text = re.sub(r"^\s*>+\s?", "", text, flags=re.MULTILINE)                   # quotes
    text = re.sub(r"`+", "", text)                                              # inline code keeps its words
    text = re.sub(r"~~", "", text)
    text = text.replace("*", "")
    text = re.sub(r"(?<=\w)_+(?=\w)", " ", text)                                # snake_case -> snake case
    text = re.sub(r"(?<!\w)_+|_+(?!\w)", "", text)
    text = re.sub(r"<[^>\s][^>]*>", " ", text)                                  # html tags
    return text


def scrub_reply(text: str, channel: str = "voice", *, extra_phrases: Iterable[str] = (),
                fallback: Optional[str] = None) -> str:
    """Make a reply fit for ``channel``.

    voice: no markdown, code blocks, links or emoji, and any "computer-speak" (``type 'x'``,
    "feel free to ask", "how can I help" ...) replaces the whole reply with ``fallback`` (default: the
    ``empty_reply_phrase`` setting). Better to ask again than to read a manual out loud.
    """
    rules = CHANNEL_RULES.get(channel) or CHANNEL_RULES["voice"]
    s = text or ""
    had_code = False
    if rules["code"] and "```" in s:
        had_code = True
        s = _FENCE_RX.sub(" ", s)
    if rules["emoji"]:
        s = _EMOJI_RX.sub("", s)
    if rules["urls"]:
        s = _URL_RX.sub("a link", s)
    if rules["markdown"]:
        s = _strip_markdown(s, keep_urls=not rules["urls"])
    s = re.sub(r"\s+", " ", s).strip()
    if not s and had_code:
        s = "The code is on your screen."
    if rules["computer_speak"] and s:
        phrases = [p for p in extra_phrases if str(p).strip()]
        if _COMPUTER_SPEAK_RX.search(s) or any(str(p).lower() in s.lower() for p in phrases):
            log.warning("computer-speak detected in reply, replacing: %r", text)
            return fallback if fallback is not None else str(_cfg().get("empty_reply_phrase") or "")
    return s


def clean_for_speech(text: str) -> str:
    """Strip markdown, code, emoji and links so text can be read aloud. Never rewrites the meaning:
    unlike ``scrub_reply`` it keeps the text even if it sounds like a manual."""
    s = text or ""
    s = _FENCE_RX.sub(" ", s)
    s = _EMOJI_RX.sub("", s)
    s = _URL_RX.sub("a link", s)
    s = _strip_markdown(s, keep_urls=False)
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------------------
# speech to text (command model and the small wake-word model)
# ---------------------------------------------------------------------------
_WHISPER_MODELS: dict[str, Any] = {}


def _resolve_model_size(size: str) -> str:
    """".en" models only know English. Use the multilingual sibling when another language is set."""
    lang = str(_cfg().get("stt_language") or "").strip().lower()
    if size.endswith(".en") and lang not in ("", "en"):
        log.info("stt_language is %r: using the multilingual model instead of %s", lang, size)
        return size[:-3]
    return size


def _whisper(size: str) -> Any:
    size = _resolve_model_size(size)
    if size not in _WHISPER_MODELS:
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError('faster-whisper is not installed. Run: pip install "nymrax[voice]"') from exc
        device = "cpu"
        try:  # use the GPU only when CUDA is really there
            import ctranslate2
            if ctranslate2.get_cuda_device_count() > 0:
                device = "cuda"
        except Exception:
            pass
        compute = "int8_float16" if device == "cuda" else "int8"
        try:
            _WHISPER_MODELS[size] = WhisperModel(size, device=device, compute_type=compute)
        except Exception:
            _WHISPER_MODELS[size] = WhisperModel(size, device="cpu", compute_type="int8")
    return _WHISPER_MODELS[size]


def _stt_model() -> Any:
    cfg = _cfg()
    engine = str(cfg.get("stt_engine") or "faster-whisper")
    if engine != "faster-whisper":
        raise ValueError(f"unsupported stt_engine '{engine}'; only 'faster-whisper' is built in")
    return _whisper(str(cfg.get("stt_model") or "small.en"))


def _filter_transcript(text: str) -> str:
    text = (text or "").strip()
    if text.lower().strip(" .,!?") in _NOISE_HALLUCINATIONS:
        return ""
    return text


def transcribe_samples(samples: Any) -> str:
    """Transcribe a float32 mono array at 16 kHz with the command model."""
    if len(samples) < SAMPLE_RATE * 0.3:
        return ""
    lang = str(_cfg().get("stt_language") or "") or None
    segments, _ = _stt_model().transcribe(samples, language=lang, beam_size=3)
    return _filter_transcript(" ".join(s.text.strip() for s in segments))


def transcribe(audio_path: str) -> str:
    """Turn an audio file (wav, mp3, m4a, ogg ...) into text."""
    if _demo():
        return "Hello Nymrax, what is on my list today? (demo transcript)"
    path = Path(audio_path).expanduser()
    if not path.exists():
        raise FileNotFoundError(f"audio file not found: {path}")
    lang = str(_cfg().get("stt_language") or "") or None
    segments, _ = _stt_model().transcribe(str(path), language=lang, beam_size=3)
    return _filter_transcript(" ".join(s.text.strip() for s in segments))


def wake_transcribe(samples: Any) -> str:
    """Quick low-accuracy transcript of a short window, used only to spot the wake word."""
    cfg = _cfg()
    lang = str(cfg.get("stt_language") or "") or None
    model = _whisper(str(cfg.get("wake_model") or "tiny.en"))
    segments, _ = model.transcribe(samples, language=lang, beam_size=1, no_speech_threshold=0.6,
                                   condition_on_previous_text=False)
    return " ".join(s.text for s in segments).strip().lower()


# ---------------------------------------------------------------------------
# half-duplex: do not listen while speaking
# ---------------------------------------------------------------------------
class HalfDuplex:
    """One mutex shared by everything that makes sound. While anything speaks (and for a short tail
    afterwards, for room echo) the microphone side must ignore its input."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._depth = 0
        self._quiet_until = 0.0
        self._idle = threading.Event()
        self._idle.set()

    @contextlib.contextmanager
    def speaking(self, tail_secs: Optional[float] = None) -> Iterator[None]:
        with self._lock:
            self._depth += 1
            self._idle.clear()
        try:
            yield
        finally:
            tail = float(_cfg().get("speak_tail_secs", 0.4)) if tail_secs is None else tail_secs
            with self._lock:
                self._depth -= 1
                self._quiet_until = max(self._quiet_until, self._clock() + max(0.0, tail))
                if self._depth == 0:
                    self._idle.set()

    def is_speaking(self) -> bool:
        return self._depth > 0

    def should_listen(self) -> bool:
        return self._depth == 0 and self._clock() >= self._quiet_until

    def wait_idle(self, timeout: float = 30.0) -> bool:
        return self._idle.wait(timeout)


GATE = HalfDuplex()


class _SpeakingFlag:
    """``threading.Event``-like view of the gate for other listeners (camera audio):
    set while the assistant speaks and during the echo tail."""

    def is_set(self) -> bool:
        return not GATE.should_listen()


SPEAKING = _SpeakingFlag()


# ---------------------------------------------------------------------------
# text to speech
# ---------------------------------------------------------------------------
class _NotConfigured(RuntimeError):
    """An engine that is simply not set up. Skipped quietly and never counted as a failure."""


def tts_force_kokoro_flag() -> Path:
    return _voice_dir() / "tts_force_kokoro.flag"


def tts_failure_log() -> Path:
    return _voice_dir() / "tts_failures.log"


def force_kokoro_active() -> bool:
    """True once ElevenLabs failed too often in a row. Delete the flag file (or call
    ``clear_force_kokoro()``) to try ElevenLabs again."""
    return tts_force_kokoro_flag().exists()


def clear_force_kokoro() -> None:
    tts_force_kokoro_flag().unlink(missing_ok=True)


def _record_tts_failure(engine: str, reason: str, now: Optional[float] = None) -> None:
    now = time.time() if now is None else now
    try:
        with open(tts_failure_log(), "a", encoding="utf-8", newline="\n") as f:
            f.write(f"{now:.0f}\t{engine}\t{reason.replace(chr(9), ' ').replace(chr(10), ' ')[:300]}\n")
    except OSError:
        pass


def _recent_tts_failures(engine: str, now: Optional[float] = None) -> int:
    cfg = _cfg()
    window = float(cfg.get("tts_failure_window_secs", 900))
    now = time.time() if now is None else now
    try:
        lines = tts_failure_log().read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    count = 0
    for line in lines:
        parts = line.split("\t")
        try:
            if len(parts) >= 2 and parts[1] == engine and now - float(parts[0]) <= window:
                count += 1
        except ValueError:
            continue
    return count


def _clear_tts_failures(engine: str) -> None:
    path = tts_failure_log()
    if not path.exists():
        return
    try:
        keep = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.split("\t")[1:2] != [engine]]
        if keep:
            path.write_text("\n".join(keep) + "\n", encoding="utf-8", newline="\n")
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass


def _tts_failed(engine: str, exc: Exception) -> None:
    """Log a failure. After a streak of ElevenLabs failures, force the local voice from now on."""
    _record_tts_failure(engine, f"{type(exc).__name__}: {exc}")
    if engine != "elevenlabs":
        return
    limit = int(_cfg().get("tts_failure_limit", 3))
    if limit > 0 and _recent_tts_failures("elevenlabs") >= limit and not force_kokoro_active():
        tts_force_kokoro_flag().write_text(
            f"ElevenLabs failed {limit} times in a row; delete this file to try it again.\n", encoding="utf-8")
        log.warning("ElevenLabs failed %d times in a row: using the local voice until %s is deleted",
                    limit, tts_force_kokoro_flag())


class _PcmSink:
    """Plays raw 16-bit mono PCM through the speaker while it is still arriving."""

    def __init__(self, rate: int) -> None:
        self.ok = False
        self._stream: Any = None
        try:
            import sounddevice as sd
            self._stream = sd.RawOutputStream(samplerate=rate, channels=1, dtype="int16")
            self._stream.start()
            self.ok = True
        except Exception as exc:
            log.warning("cannot stream to the speaker (%s); will play the file when it is complete", exc)

    def write(self, pcm: bytes) -> None:
        if not self.ok:
            return
        try:
            self._stream.write(pcm)
        except Exception as exc:
            log.warning("speaker stream failed: %s", exc)
            self.ok = False

    def close(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()   # blocks until queued audio has played
                self._stream.close()
            except Exception:
                pass


def _tts_elevenlabs(text: str, out: Path, live: bool = False) -> tuple[Path, bool]:
    """Stream from ElevenLabs. Returns (wav path, True if it was already played live)."""
    import requests

    cfg = _cfg()
    key = config.secret("ELEVENLABS_API_KEY")
    voice = str(cfg.get("elevenlabs_voice_id") or "").strip()
    if not key:
        raise _NotConfigured("ELEVENLABS_API_KEY is not set")
    if not voice:
        raise _NotConfigured("elevenlabs_voice_id is empty; pick a voice id in your ElevenLabs account")
    fmt = str(cfg.get("elevenlabs_output_format") or "pcm_24000")
    m = re.fullmatch(r"pcm_(\d{4,6})", fmt)
    if not m:
        log.warning("elevenlabs_output_format %r is not raw PCM; using pcm_24000", fmt)
        fmt, rate = "pcm_24000", 24000
    else:
        rate = int(m.group(1))
    r = requests.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice}/stream",
        params={"output_format": fmt},
        headers={"xi-api-key": key, "Content-Type": "application/json"},
        json={"text": text, "model_id": cfg.get("elevenlabs_model") or "eleven_turbo_v2_5",
              "voice_settings": {"stability": float(cfg.get("elevenlabs_stability", 0.5)),
                                 "similarity_boost": float(cfg.get("elevenlabs_similarity", 0.8)),
                                 "use_speaker_boost": True}},
        timeout=(10, 60),
        stream=True,
    )
    sink: Optional[_PcmSink] = None
    pcm = bytearray()
    try:
        r.raise_for_status()
        sink = _PcmSink(rate) if live else None
        carry = b""
        for chunk in r.iter_content(chunk_size=4096):
            if not chunk:
                continue
            data = carry + chunk
            usable = len(data) - (len(data) % 2)       # 16-bit samples: never split one
            carry, piece = data[usable:], data[:usable]
            if piece:
                pcm += piece
                if sink is not None:
                    sink.write(piece)
    finally:
        if sink is not None:
            sink.close()
        with contextlib.suppress(Exception):
            r.close()
    if not pcm:
        raise RuntimeError("ElevenLabs returned no audio")
    played = bool(sink is not None and sink.ok)
    return _write_wav(out, bytes(pcm), rate), played


_KOKORO: dict[tuple[str, str], Any] = {}


def _kokoro_ready() -> bool:
    cfg = _cfg()
    model = str(cfg.get("kokoro_model_path") or "").strip()
    voices = str(cfg.get("kokoro_voices_path") or "").strip()
    return bool(model and voices and Path(model).expanduser().exists() and Path(voices).expanduser().exists()
                and _have("kokoro_onnx"))


def _tts_kokoro(text: str, out: Path, live: bool = False) -> tuple[Path, bool]:
    cfg = _cfg()
    model = str(cfg.get("kokoro_model_path") or "").strip()
    voices = str(cfg.get("kokoro_voices_path") or "").strip()
    if not (model and voices and Path(model).expanduser().exists() and Path(voices).expanduser().exists()):
        raise _NotConfigured("Kokoro model files not found; set kokoro_model_path and kokoro_voices_path "
                             "(download kokoro-v1.0.onnx and voices-v1.0.bin from the kokoro-onnx GitHub releases)")
    try:
        from kokoro_onnx import Kokoro
    except ImportError as exc:
        raise _NotConfigured("kokoro-onnx is not installed. Run: pip install kokoro-onnx") from exc
    key = (model, voices)
    if key not in _KOKORO:
        _KOKORO[key] = Kokoro(str(Path(model).expanduser()), str(Path(voices).expanduser()))
    samples, rate = _KOKORO[key].create(text, voice=str(cfg.get("kokoro_voice") or "af_heart"),
                                        speed=float(cfg.get("kokoro_speed") or 1.0), lang="en-us")
    return _write_wav(out, samples, int(rate)), False


def _tts_system(text: str, out: Path, live: bool = False) -> tuple[Path, bool]:
    """pyttsx3 first (works on all three systems), then the OS command line voice."""
    errors: list[str] = []
    if _have("pyttsx3"):
        try:
            import pyttsx3
            engine = pyttsx3.init()
            engine.save_to_file(text, str(out))
            engine.runAndWait()
            if out.exists() and out.stat().st_size > 0:
                return out, False
            errors.append("pyttsx3 wrote no file")
        except Exception as exc:
            errors.append(f"pyttsx3: {exc}")
    system = platform.system()
    if system == "Darwin" and shutil.which("say"):
        aiff = out.with_suffix(".aiff")
        subprocess.run(["say", "-o", str(aiff), text], check=True, timeout=120)
        return aiff, False
    for exe in ("espeak-ng", "espeak"):
        if shutil.which(exe):
            subprocess.run([exe, "-w", str(out), text], check=True, timeout=120)
            return out, False
    raise RuntimeError("no system voice available (" + "; ".join(errors or ["install pyttsx3, or espeak-ng on Linux"]) + ")")


_ENGINES: dict[str, Callable[..., tuple[Path, bool]]] = {
    "elevenlabs": _tts_elevenlabs,
    "kokoro": _tts_kokoro,
    "system": _tts_system,
}


def tts_order(engine: str) -> list[str]:
    """The engines to try, best first. ``auto`` and ``elevenlabs`` start with ElevenLabs
    (unless the force flag is set), then Kokoro, and the system voice is always last."""
    engine = (engine or "auto").lower()
    if engine == "auto" or engine == "elevenlabs":
        order = ["elevenlabs", "kokoro", "system"]
    elif engine == "kokoro":
        order = ["kokoro", "system"]
    elif engine == "system":
        order = ["system"]
    else:
        raise ValueError(f"unknown tts_engine '{engine}'; use auto, elevenlabs, kokoro or system")
    if force_kokoro_active() and "elevenlabs" in order:
        order.remove("elevenlabs")
    return order


def play(path: str | Path) -> bool:
    """Play an audio file on the local speaker. Returns True if something played."""
    p = Path(path)
    if _have("sounddevice") and _have("soundfile"):
        try:
            import sounddevice as sd
            import soundfile as sf
            data, rate = sf.read(str(p), dtype="float32")
            sd.play(data, rate)
            sd.wait()
            return True
        except Exception as exc:
            log.warning("sounddevice playback failed: %s", exc)
    system = platform.system()
    try:
        if system == "Windows":
            if p.suffix.lower() == ".wav":
                import winsound  # type: ignore[import-not-found]
                winsound.PlaySound(str(p), winsound.SND_FILENAME)
                return True
        elif system == "Darwin" and shutil.which("afplay"):
            subprocess.run(["afplay", str(p)], check=True, timeout=300)
            return True
        else:
            for cmd in (["paplay"], ["aplay", "-q"], ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"]):
                if shutil.which(cmd[0]):
                    subprocess.run([*cmd, str(p)], check=True, timeout=300)
                    return True
    except Exception as exc:
        log.warning("playback failed: %s", exc)
    return False


def speak(text: str, out_path: Optional[str] = None) -> str:
    """Turn text into an audio file and return its path. Plays it if ``play_audio`` is on.

    Engine order: ElevenLabs (streamed while it arrives), then Kokoro, then the system voice. Engines that
    are not set up are skipped. Real failures are logged to ``<data_dir>/voice/tts_failures.log``; a streak of
    ElevenLabs failures switches it off (see ``tts_force_kokoro.flag``) so you stop waiting on a dead service.
    The microphone side is muted for the whole time (``GATE``).
    """
    spoken = clean_for_speech(text)
    if not spoken:
        raise ValueError("nothing to say")
    cfg = _cfg()
    if _demo():
        out = Path(out_path).expanduser() if out_path else _default_out_path()
        return str(_silent_wav(out))
    order = tts_order(str(cfg.get("tts_engine") or "auto"))
    explicit = str(cfg.get("tts_engine") or "auto").lower() != "auto"
    out = Path(out_path).expanduser() if out_path else _default_out_path()
    out.parent.mkdir(parents=True, exist_ok=True)
    live = bool(cfg.get("play_audio", True))
    last: Optional[Exception] = None
    result: Optional[Path] = None
    played = False
    with GATE.speaking():
        for name in order:
            try:
                result, played = _ENGINES[name](spoken, out, live)
                if name == "elevenlabs":
                    _clear_tts_failures("elevenlabs")
                break
            except _NotConfigured as exc:
                last = exc
                (log.warning if explicit and name == order[0] else log.debug)("tts engine %s skipped: %s", name, exc)
            except Exception as exc:
                last = exc
                log.warning("tts engine %s failed: %s", name, exc)
                _tts_failed(name, exc)
        if result is None:
            raise RuntimeError(f"could not speak: {last}")
        if live and not played:
            play(result)
    return str(result)


# ---------------------------------------------------------------------------
# tools
# ---------------------------------------------------------------------------
def _path_from_text(text: str, m: re.Match[str]) -> dict[str, Any]:
    return {"audio_path": (m.groupdict().get("path") or "").strip(" \"'")}


@tool("transcribe_audio", "Turn an audio file into text (local speech-to-text). Args: audio_path.",
      integration="voice",
      triggers=(r"\btranscribe\s+(?:the\s+)?(?:audio|recording|file)\s+(?P<path>\S.*)$",),
      args_from_text=_path_from_text)
def transcribe_audio(audio_path: str) -> str:
    return transcribe(audio_path)


def _say_from_text(text: str, m: re.Match[str]) -> dict[str, Any]:
    return {"text": (m.groupdict().get("what") or "").strip(" \"'")}


@tool("say_out_loud", "Speak text on this computer's speaker. Local only, nothing is sent anywhere. Args: text.",
      integration="voice",
      triggers=(r"^\s*(?:say|speak)\s+(?:out\s+loud|aloud)[:,]?\s+(?P<what>\S.*)$",),
      args_from_text=_say_from_text)
def say_out_loud(text: str) -> str:
    path = speak(text)
    return f"Spoke {len(text)} characters (audio saved at {path})."


# ---------------------------------------------------------------------------
# wake word matching
# ---------------------------------------------------------------------------
def _norm(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def _find_wake(words: list[str], candidates: Iterable[str], threshold: float, max_start: Optional[int]
               ) -> Optional[tuple[int, int]]:
    """Return (start, end) word positions of the first candidate that matches, or None."""
    for cand in candidates:
        target = _norm(cand)
        if not target:
            continue
        n = len(target)
        want = " ".join(target)
        last = len(words) - n
        for start in range(0, last + 1 if max_start is None else min(max_start, last + 1)):
            window = " ".join(words[start:start + n])
            if difflib.SequenceMatcher(None, window, want).ratio() >= threshold:
                return start, start + n
    return None


def strip_wake_word(transcript: str, wake_word: str, aliases: Iterable[str] = (),
                    threshold: float = 0.8) -> Optional[str]:
    """If the transcript starts with the wake word (or a close spelling), return the
    command that follows it ("" if there is none yet). Otherwise return None."""
    words = _norm(transcript)
    if not words:
        return None
    hit = _find_wake(words, [wake_word, *aliases], threshold, max_start=3)   # "um hey nymrax ..." still counts
    if hit is None:
        return None
    return " ".join(words[hit[1]:]).strip()


def contains_wake_word(transcript: str, wake_word: str, aliases: Iterable[str] = (),
                       threshold: float = 0.8) -> bool:
    """True if the wake word (or an alias) appears anywhere in the transcript."""
    words = _norm(transcript)
    return bool(words) and _find_wake(words, [wake_word, *aliases], threshold, max_start=None) is not None


class UtteranceDetector:
    """Energy-based voice activity detection. Feed it one loudness value per chunk."""

    def __init__(self, threshold: float = 0.01, silence_chunks: int = 9, max_chunks: int = 190) -> None:
        self.threshold = threshold
        self.silence_chunks = silence_chunks
        self.max_chunks = max_chunks
        self.reset()

    def reset(self) -> None:
        self.started = False
        self.silent = 0
        self.total = 0

    def feed(self, rms: float) -> bool:
        """Return True when the utterance is finished."""
        if rms > self.threshold:
            self.started = True
            self.silent = 0
        elif self.started:
            self.silent += 1
        if self.started:
            self.total += 1
        return self.started and (self.silent >= self.silence_chunks or self.total >= self.max_chunks)


class ClapDetector:
    """Double-clap wake. Feed it each chunk's loudest sample (16-bit scale) and a time in seconds.

    Two loud peaks between ``min_gap`` and ``max_gap`` seconds apart fire it, then it ignores
    claps for ``cooldown`` seconds."""

    def __init__(self, threshold: int = 15000, min_gap: float = 0.15, max_gap: float = 0.8,
                 dedupe: float = 0.05, cooldown: float = 2.0) -> None:
        self.threshold, self.min_gap, self.max_gap = threshold, min_gap, max_gap
        self.dedupe, self.cooldown = dedupe, cooldown
        self._peaks: list[float] = []
        self._last_fire = -1e9

    def reset(self) -> None:
        self._peaks.clear()

    def feed(self, peak: float, now: float) -> bool:
        if peak < self.threshold:
            return False
        self._peaks[:] = [t for t in self._peaks if now - t <= self.max_gap]
        if self._peaks and now - self._peaks[-1] <= self.dedupe:
            return False
        self._peaks.append(now)
        if len(self._peaks) >= 2:
            gap = self._peaks[-1] - self._peaks[-2]
            if self.min_gap <= gap <= self.max_gap and now - self._last_fire > self.cooldown:
                self._last_fire = now
                self._peaks.clear()
                return True
        return False


class WakeDetector:
    """Spots the wake word in a rolling window of microphone audio with a small, fast model.

    ``transcribe`` is any function that turns float32 samples (16 kHz mono) into text. It runs every
    ``hop_secs``, skips quiet windows, and goes quiet for ``cooldown_secs`` after it fires."""

    def __init__(self, wake_word: str, aliases: Iterable[str], transcribe: Callable[[Any], str], *,
                 window_secs: float = 2.5, hop_secs: float = 0.5, cooldown_secs: float = 3.0,
                 rms_gate: float = 0.005, min_secs: float = 1.2, threshold: float = 0.8,
                 rate: int = SAMPLE_RATE) -> None:
        self.wake_word, self.aliases = wake_word, list(aliases)
        self.transcribe = transcribe
        self.rate, self.threshold = rate, threshold
        self.window = int(window_secs * rate)
        self.hop, self.cooldown, self.rms_gate = hop_secs, cooldown_secs, rms_gate
        self.min_samples = int(min_secs * rate)
        self._chunks: collections.deque[Any] = collections.deque()
        self._size = 0
        self._lock = threading.Lock()
        self._last_check = -1e9
        self._last_fire = -1e9
        self.last_text = ""

    def push(self, chunk: Any) -> None:
        with self._lock:
            self._chunks.append(chunk)
            self._size += len(chunk)
            while self._chunks and self._size - len(self._chunks[0]) >= self.window:
                self._size -= len(self._chunks.popleft())

    def clear(self) -> None:
        with self._lock:
            self._chunks.clear()
            self._size = 0

    def poll(self, now: float, force: bool = False) -> Optional[str]:
        """Check the window if it is time. Returns the heard text when the wake word is in it."""
        if now - self._last_fire < self.cooldown:
            return None
        if not force and now - self._last_check < self.hop:
            return None
        import numpy as np
        with self._lock:
            if self._size < self.min_samples:
                return None
            samples = np.concatenate(list(self._chunks)).astype(np.float32)
        self._last_check = now
        if float(np.sqrt(np.mean(samples ** 2))) < self.rms_gate:
            return None
        try:
            text = self.transcribe(samples)
        except Exception as exc:
            log.debug("wake model error: %s", exc)
            return None
        self.last_text = text or ""
        if text and contains_wake_word(text, self.wake_word, self.aliases, self.threshold):
            self._last_fire = now
            self.clear()
            return text
        return None


class OpenWakeWordDetector:
    """Optional: a wake word model you trained yourself (see docs/integrations/voice-wake-word-training.md).

    Cheap enough to run on every 80 ms chunk, so it needs no separate thread."""

    def __init__(self, model_path: str, threshold: float = 0.5, cooldown_secs: float = 3.0) -> None:
        try:
            from openwakeword.model import Model
        except ImportError as exc:
            raise RuntimeError("openwakeword is not installed. Run: pip install openwakeword") from exc
        path = Path(model_path).expanduser()
        if not path.exists():
            raise FileNotFoundError(f"wake_model_path not found: {path}")
        try:
            self._model = Model(wakeword_models=[str(path)], inference_framework="onnx")
        except Exception:
            # first run: the shared feature models are not downloaded yet
            from openwakeword import utils
            utils.download_models()
            self._model = Model(wakeword_models=[str(path)], inference_framework="onnx")
        self.threshold, self.cooldown = threshold, cooldown_secs
        self._last_fire = -1e9
        self.last_score = 0.0

    def feed(self, chunk: Any, now: float) -> bool:
        import numpy as np
        pcm = (np.clip(np.asarray(chunk, dtype=np.float32), -1.0, 1.0) * 32767).astype(np.int16)
        scores = self._model.predict(pcm)
        self.last_score = max((float(v) for v in scores.values()), default=0.0)
        if self.last_score >= self.threshold and now - self._last_fire >= self.cooldown:
            self._last_fire = now
            self._model.reset() if hasattr(self._model, "reset") else None
            return True
        return False

    def reset(self) -> None:
        if hasattr(self._model, "reset"):
            self._model.reset()


# ---------------------------------------------------------------------------
# talking to the router
# ---------------------------------------------------------------------------
def _answer_text(result: Any) -> str:
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        for key in ("answer", "reply", "text", "message", "summary"):
            if result.get(key):
                return str(result[key])
        return ""
    for attr in ("answer", "reply", "text"):
        val = getattr(result, attr, None)
        if val:
            return str(val)
    return str(result)


def ask_router(text: str, session: str = "voice") -> str:
    """Send a spoken command to the router and return the words to speak back.

    ``session`` keeps the router's conversation memory together; the loop starts a new one on every wake."""
    try:
        from ..router import core  # lazy: the router imports tools, not the other way round
    except ImportError:
        from ..models import chat
        return chat(text, system="You are a voice assistant. Answer in one or two short sentences.")
    return _answer_text(core.handle(text, surface="voice", session=session))


# ---------------------------------------------------------------------------
# the microphone loop
# ---------------------------------------------------------------------------
def _mono(data: Any) -> Any:
    import numpy as np
    arr = np.asarray(data, dtype=np.float32)
    return arr[:, 0] if arr.ndim == 2 else arr


def _rms(chunk: Any) -> float:
    import numpy as np
    return float(np.sqrt(np.mean(chunk ** 2))) if len(chunk) else 0.0


class VoiceAssistant:
    """The hands-free loop. Everything that touches hardware or models can be replaced
    (``stream``, ``transcribe_fn``, ``wake_fn``, ``ask_fn``, ``speak_fn``), which is how the tests run it
    without a microphone. ``settings`` overrides the config for this run."""

    def __init__(self, stream: Any = None, *, settings: Optional[dict[str, Any]] = None,
                 transcribe_fn: Optional[Callable[[Any], str]] = None,
                 wake_fn: Optional[Callable[[Any], str]] = None,
                 ask_fn: Optional[Callable[[str, str], str]] = None,
                 speak_fn: Optional[Callable[[str], Any]] = None,
                 on_turn: Optional[Callable[[str, str], None]] = None,
                 threaded: Optional[bool] = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.cfg = _cfg()
        if settings:
            self.cfg.update(settings)
        c = self.cfg
        self.stream = stream
        self.transcribe_fn = transcribe_fn or transcribe_samples
        self.ask_fn = ask_fn or ask_router
        self.speak_fn = speak_fn or speak
        self.on_turn = on_turn
        self._sleep = sleep
        self.wake_word = str(c.get("wake_word") or "hey nymrax")
        self.aliases = [str(a) for a in (c.get("wake_aliases") or [])]
        self.threshold = float(c.get("wake_threshold", 0.8))
        self.engine = str(c.get("wake_engine") or "whisper").lower()
        self.history: list[dict[str, str]] = []
        self.handled = 0
        self.max_commands: Optional[int] = None
        self.session_no = 0
        self._t = 0.0                          # stream time in seconds: counts audio read, not wall clock
        self._stop = threading.Event()
        self._busy = threading.Event()         # set while a conversation runs (the wake thread pauses)
        self._hit: Optional[str] = None
        self._hit_lock = threading.Lock()
        self.threaded = bool(c.get("wake_threaded", True)) if threaded is None else threaded
        self.tail = float(c.get("speak_tail_secs", 0.4))

        self.wake: Optional[WakeDetector] = None
        self.oww: Optional[OpenWakeWordDetector] = None
        if self.engine == "openwakeword":
            self.oww = OpenWakeWordDetector(str(c.get("wake_model_path") or ""),
                                            threshold=float(c.get("wake_threshold", 0.5)),
                                            cooldown_secs=float(c.get("wake_cooldown_secs", 3.0)))
            self.threaded = False
        elif self.engine == "whisper":
            self.wake = WakeDetector(
                self.wake_word, self.aliases, wake_fn or wake_transcribe,
                window_secs=float(c.get("wake_window_secs", 2.5)), hop_secs=float(c.get("wake_hop_secs", 0.5)),
                cooldown_secs=float(c.get("wake_cooldown_secs", 3.0)), rms_gate=float(c.get("wake_rms_gate", 0.005)),
                threshold=self.threshold)
        else:
            raise ValueError(f"unknown wake_engine '{self.engine}'; use whisper or openwakeword")
        self.clap: Optional[ClapDetector] = None
        if c.get("clap_wake"):
            self.clap = ClapDetector(
                threshold=int(c.get("clap_threshold", 15000)), min_gap=float(c.get("clap_min_gap_secs", 0.15)),
                max_gap=float(c.get("clap_max_gap_secs", 0.8)), cooldown=float(c.get("clap_cooldown_secs", 2.0)))

        per_second = SAMPLE_RATE / _CHUNK
        self.detector = UtteranceDetector(
            threshold=float(c.get("vad_energy", 0.01)),
            silence_chunks=max(1, int(float(c.get("vad_silence_secs", 1.5)) * per_second)),
            max_chunks=max(2, int(float(c.get("max_utterance_secs", 15.0)) * per_second)))

    # -- microphone ---------------------------------------------------------
    def stop(self) -> None:
        self._stop.set()

    def _should_stop(self) -> bool:
        return self._stop.is_set() or kill_switch_on()

    def _read(self) -> Any:
        data, _ = self.stream.read(_CHUNK)
        chunk = _mono(data)
        self._t += len(chunk) / SAMPLE_RATE
        return chunk

    def _flush(self) -> None:
        """Throw away whatever the microphone heard while Nymrax was talking."""
        try:
            while self.stream.read_available > 0:
                self.stream.read(min(int(self.stream.read_available), _CHUNK))
        except Exception:
            pass
        if self.tail > 0:
            self._sleep(self.tail)
        try:
            while self.stream.read_available > 0:
                self.stream.read(min(int(self.stream.read_available), _CHUNK))
        except Exception:
            pass

    def _capture(self, wait_secs: float) -> tuple[Any, float]:
        """Wait up to ``wait_secs`` for speech to start, then record until you pause.
        Returns (float32 samples or None, seconds of audio consumed)."""
        import numpy as np

        self.detector.reset()
        wait_chunks = max(1, int(wait_secs / _CHUNK_SECS))
        frames: list[Any] = []
        pre: list[Any] = []                    # keep a little audio from before speech starts
        used = 0
        while not self._should_stop():
            if not self.detector.started and used >= wait_chunks:
                break
            try:
                chunk = self._read()
            except EOFError:                   # the audio source ended (tests, or a file stream)
                self._stop.set()
                break
            used += 1
            done = self.detector.feed(_rms(chunk))
            if self.detector.started:
                frames.extend(pre)
                pre.clear()
                frames.append(chunk)
            else:
                pre.append(chunk)
                pre[:] = pre[-4:]
            if done:
                return np.concatenate(frames), used * _CHUNK_SECS
        return None, used * _CHUNK_SECS

    # -- speaking -----------------------------------------------------------
    def _say(self, text: str) -> None:
        try:
            self.speak_fn(text)
        except Exception as exc:
            log.error("could not speak: %s", exc)
            print(f"Nymrax: {text}")
        self._flush()

    def _ack(self) -> None:
        mode = str(self.cfg.get("wake_ack") or "phrase").lower()
        if mode == "phrase":
            phrase = str(self.cfg.get("wake_ack_phrase") or "").strip()
            if phrase:
                self._say(phrase)
        elif mode == "sound":
            path = Path(str(self.cfg.get("wake_ack_sound") or "")).expanduser() if self.cfg.get("wake_ack_sound") \
                else _voice_dir() / "ack.wav"
            try:
                if not path.exists():
                    _beep_wav(path)
                with GATE.speaking():
                    play(path)
            except Exception as exc:
                log.warning("wake sound failed: %s", exc)
            self._flush()

    # -- one conversation ---------------------------------------------------
    def _answer(self, text: str, session: str) -> str:
        try:
            raw = self.ask_fn(text, session)
        except Exception as exc:
            log.error("router failed: %s", exc)
            raw = "Sorry, something went wrong with that."
        fallback = str(self.cfg.get("empty_reply_phrase") or "")
        reply = scrub_reply(_answer_text(raw), "voice", extra_phrases=self.cfg.get("scrub_phrases") or (),
                            fallback=fallback)
        if not reply.strip():
            log.warning("empty reply for %r", text)
            reply = fallback
        self.history += [{"role": "user", "content": text}, {"role": "assistant", "content": reply}]
        if self.on_turn:
            try:
                self.on_turn(text, reply)
            except Exception as exc:
                log.warning("on_turn hook failed: %s", exc)
        return reply

    def converse(self, reason: str = "wake") -> int:
        """Run one wake-to-silence conversation. Returns how many commands were handled."""
        c = self.cfg
        idle_total = float(c.get("conversation_idle_secs", 30.0))
        max_empty = max(1, int(c.get("conversation_max_empty_turns", 2)))
        first_wait = float(c.get("command_wait_secs", 8.0))
        turn_wait = float(c.get("followup_turn_secs", 15.0))
        self.history = []                      # every wake starts a fresh conversation
        self.session_no += 1
        session = f"voice-{self.session_no}"
        log.info("voice: woke (%s), new conversation %s", reason, session)
        self._busy.set()
        handled = 0
        try:
            self._ack()
            idle_left, empty, first = idle_total, 0, True
            while not self._should_stop():
                wait = first_wait if first else min(turn_wait, idle_left)
                if wait <= 0:
                    break
                samples, waited = self._capture(wait)
                text = self.transcribe_fn(samples).strip() if samples is not None else ""
                if text:
                    rest = strip_wake_word(text, self.wake_word, self.aliases, self.threshold)
                    if rest is not None:       # you said the wake word again: keep what follows it
                        text = rest
                        if not text:
                            idle_left = idle_total
                            continue
                if not text:
                    if first:
                        log.info("voice: nothing heard after the wake word, back to listening")
                        break
                    empty += 1
                    idle_left -= waited
                    if empty >= max_empty:
                        log.info("voice: %d silent turns in a row, conversation over", empty)
                        break
                    continue
                first, empty, idle_left = False, 0, idle_total
                log.info("voice command: %s", text)
                reply = self._answer(text, session)
                handled += 1
                self.handled += 1
                if kill_switch_on():
                    break
                self._say(reply)
                if self.max_commands is not None and self.handled >= self.max_commands:
                    self._stop.set()
                    break
        finally:
            self._busy.clear()
            if self.wake is not None:
                self.wake.clear()
            if self.oww is not None:
                self.oww.reset()
            if self.clap is not None:
                self.clap.reset()
        log.info("voice: conversation ended, back to the wake word")
        return handled

    # -- the main loop ------------------------------------------------------
    def _wake_worker(self) -> None:
        hop = max(0.1, float(self.cfg.get("wake_hop_secs", 0.5)))
        while not self._stop.is_set():
            self._stop.wait(hop)
            if self._busy.is_set() or not GATE.should_listen() or self.wake is None:
                continue
            with self._hit_lock:
                if self._hit is not None:
                    continue
            heard = self.wake.poll(self._t, force=True)
            if heard:
                with self._hit_lock:
                    self._hit = f"wake word: {heard!r}"

    def run(self, max_commands: Optional[int] = None) -> int:
        """Listen until the kill switch appears, ``stop()`` is called or the stream ends."""
        self.max_commands = max_commands
        worker: Optional[threading.Thread] = None
        if self.wake is not None and self.threaded:
            worker = threading.Thread(target=self._wake_worker, name="nymrax-wake", daemon=True)
            worker.start()
        try:
            while not self._should_stop():
                try:
                    chunk = self._read()
                except EOFError:
                    break
                if not GATE.should_listen():          # half-duplex: never listen to ourselves
                    continue
                trigger: Optional[str] = None
                if self.oww is not None:
                    if self.oww.feed(chunk, self._t):
                        trigger = f"trained wake word (score {self.oww.last_score:.2f})"
                elif self.wake is not None:
                    self.wake.push(chunk)
                if trigger is None and self.clap is not None:
                    import numpy as np
                    if self.clap.feed(float(np.max(np.abs(chunk))) * 32767 if len(chunk) else 0.0, self._t):
                        trigger = "double clap"
                if trigger is None and self.wake is not None:
                    if self.threaded:
                        with self._hit_lock:
                            trigger, self._hit = self._hit, None
                    else:
                        heard = self.wake.poll(self._t)
                        if heard:
                            trigger = f"wake word: {heard!r}"
                if trigger:
                    self.converse(trigger)
                    if self.max_commands is not None and self.handled >= self.max_commands:
                        break
        except KeyboardInterrupt:
            pass
        finally:
            self._stop.set()
            if worker is not None:
                worker.join(timeout=2.0)
        return self.handled


def run_voice_loop(max_commands: Optional[int] = None) -> int:
    """Listen for the wake word (or a double clap), talk with you, speak the answers. Blocks until the
    kill-switch file appears (or Ctrl+C). Returns the number of commands handled."""
    cfg = _cfg()
    if _demo():
        log.info("voice loop: demo mode, not opening the microphone")
        return 0
    if kill_switch_on():
        log.warning("voice loop not started: kill switch file exists (%s)", kill_switch_path())
        return 0
    try:
        import numpy as np  # noqa: F401  (checks the dependency is installed)
        import sounddevice as sd
    except ImportError as exc:
        raise RuntimeError('The voice loop needs sounddevice and numpy. Run: pip install "nymrax[voice]"') from exc

    assistant_kwargs: dict[str, Any] = {}
    device = cfg.get("input_device") or None
    stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=_CHUNK, device=device)
    assistant = VoiceAssistant(stream, **assistant_kwargs)
    log.info("voice loop listening for %r%s (create %s to stop)", assistant.wake_word,
             " or a double clap" if assistant.clap else "", kill_switch_path())
    with stream:
        return assistant.run(max_commands)


# ---------------------------------------------------------------------------
# health
# ---------------------------------------------------------------------------
def health() -> tuple[bool, str]:
    cfg = _cfg()
    parts: list[str] = []
    ok = True
    if _have("faster_whisper"):
        parts.append(f"stt ok ({cfg.get('stt_model')}, wake {cfg.get('wake_model')})")
    else:
        ok = False
        parts.append('stt missing (pip install "nymrax[voice]")')
    engine = str(cfg.get("tts_engine") or "auto").lower()
    el_ready = bool(config.secret("ELEVENLABS_API_KEY") and cfg.get("elevenlabs_voice_id"))
    if engine in ("auto", "elevenlabs"):
        if el_ready and force_kokoro_active():
            parts.append(f"tts elevenlabs switched off after repeated failures (delete {tts_force_kokoro_flag().name})")
        elif el_ready:
            parts.append("tts elevenlabs key and voice id present")
        elif engine == "elevenlabs":
            ok = False
            parts.append("tts elevenlabs needs ELEVENLABS_API_KEY and elevenlabs_voice_id")
    if engine in ("auto", "elevenlabs", "kokoro"):
        if _kokoro_ready():
            parts.append("tts kokoro ok")
        elif engine == "kokoro":
            ok = False
            parts.append("tts kokoro needs kokoro-onnx plus the two model files")
    if engine in ("auto", "elevenlabs", "kokoro", "system"):
        if _have("pyttsx3") or shutil.which("say") or shutil.which("espeak-ng") or shutil.which("espeak"):
            parts.append("tts system ok")
        elif engine == "system" or not (el_ready or _kokoro_ready()):
            ok = False
            parts.append("tts system missing (pip install pyttsx3, or install espeak-ng)")
    if str(cfg.get("wake_engine") or "whisper").lower() == "openwakeword":
        path = str(cfg.get("wake_model_path") or "")
        if _have("openwakeword") and path and Path(path).expanduser().exists():
            parts.append("wake openwakeword ok")
        else:
            ok = False
            parts.append("wake openwakeword needs the openwakeword package and wake_model_path")
    parts.append("microphone libs ok" if _have("sounddevice") else "sounddevice missing (needed for the voice loop)")
    return ok, "; ".join(parts)
