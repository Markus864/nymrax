"""Voice: speech-to-text, text-to-speech and an optional wake-word loop.

* Speech to text: faster-whisper, running on your own machine.
* Text to speech: ElevenLabs (cloud, your own key), Kokoro (local, free, you
  download two model files) or the system voice (pyttsx3, macOS ``say``,
  ``espeak-ng``) as the always-available fallback.
* ``run_voice_loop()``: listens on the microphone, waits for the wake word,
  sends what you said to the router and speaks the answer. Create the
  kill-switch file (default ``<data_dir>/voice.off``) to stop it at any time.

Everything optional is imported lazily, so this module loads without any of
the voice packages installed. In demo mode nothing touches the microphone,
the speaker or the network.
"""
from __future__ import annotations

import difflib
import importlib.util
import logging
import platform
import re
import shutil
import subprocess
import time
import wave
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from .. import config
from ..tools import tool
from .base import Integration, Secret

log = logging.getLogger("nymrax.voice")

INTEGRATION = Integration(
    name="voice",
    label="Voice (speech in, speech out)",
    category="voice",
    description=("Talk to Nymrax. Local speech-to-text with faster-whisper, spoken answers through "
                 "ElevenLabs, Kokoro or your system voice, and an optional wake-word loop."),
    secrets=(
        Secret("ELEVENLABS_API_KEY", "ElevenLabs API key (only for the elevenlabs voice)",
               "https://elevenlabs.io/app/settings/api-keys", optional=True),
    ),
    pip_extra="voice",
    software=("PortAudio (microphone and speaker)", "ffmpeg (optional, for odd audio formats)"),
    settings={
        "enabled": False,
        "stt_engine": "faster-whisper",
        "stt_model": "base",
        "stt_language": "en",
        "tts_engine": "system",          # elevenlabs | kokoro | system
        "elevenlabs_voice_id": "",
        "elevenlabs_model": "eleven_turbo_v2_5",
        "kokoro_model_path": "",         # path to kokoro-v1.0.onnx
        "kokoro_voices_path": "",        # path to voices-v1.0.bin
        "kokoro_voice": "af_heart",
        "kokoro_speed": 1.0,
        "play_audio": True,              # play the spoken audio on the local speaker
        "wake_word": "hey nymrax",
        "wake_aliases": [],              # extra spellings your speech-to-text tends to produce
        "kill_switch_file": "",          # empty = <data_dir>/voice.off
        "vad_energy": 0.01,              # loudness (RMS) that counts as speech
        "vad_silence_secs": 0.7,         # silence that ends an utterance
        "max_utterance_secs": 15.0,
        "command_wait_secs": 8.0,        # after only the wake word, how long to wait for the command
        "input_device": "",              # empty = system default microphone
    },
    docs="integrations/voice.md",
    paid=False,
)

SAMPLE_RATE = 16000
_CHUNK = 1280  # 80 ms at 16 kHz

# Whisper invents filler on near-silent audio. If that is all it returned, drop it.
_NOISE_HALLUCINATIONS = {
    "you", "thanks for watching", "thank you for watching", "thank you", "bye", ".", "...",
    "uh", "um", "uh huh", "okay", "yeah", "mmhm", "mmm", "hmm", "[music]", "[applause]", "[laughter]",
}

_EMOJI_RX = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF]+", re.UNICODE)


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


def kill_switch_path() -> Path:
    raw = str(_cfg().get("kill_switch_file") or "").strip()
    return Path(raw).expanduser() if raw else config.load().data_dir / "voice.off"


def kill_switch_on() -> bool:
    return kill_switch_path().exists()


def clean_for_speech(text: str) -> str:
    text = _EMOJI_RX.sub("", text or "")
    text = re.sub(r"[`*_#>]+", "", text)
    text = re.sub(r"https?://\S+", "a link", text)
    return re.sub(r"\s+", " ", text).strip()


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


def _default_out_path(suffix: str = ".wav") -> Path:
    d = config.load().data_dir / "voice"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"say_{int(time.time() * 1000)}{suffix}"


# ---------------------------------------------------------------------------
# speech to text
# ---------------------------------------------------------------------------
_STT_MODELS: dict[tuple[str, str], Any] = {}


def _stt_model() -> Any:
    cfg = _cfg()
    engine = str(cfg.get("stt_engine") or "faster-whisper")
    if engine != "faster-whisper":
        raise ValueError(f"unsupported stt_engine '{engine}'; only 'faster-whisper' is built in")
    size = str(cfg.get("stt_model") or "base")
    key = (engine, size)
    if key not in _STT_MODELS:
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
            _STT_MODELS[key] = WhisperModel(size, device=device, compute_type=compute)
        except Exception:
            _STT_MODELS[key] = WhisperModel(size, device="cpu", compute_type="int8")
    return _STT_MODELS[key]


def _filter_transcript(text: str) -> str:
    text = (text or "").strip()
    if text.lower().strip(" .,!?") in _NOISE_HALLUCINATIONS:
        return ""
    return text


def transcribe_samples(samples: Any) -> str:
    """Transcribe a float32 mono array at 16 kHz."""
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


# ---------------------------------------------------------------------------
# text to speech
# ---------------------------------------------------------------------------
def _tts_elevenlabs(text: str, out: Path) -> Path:
    import requests

    cfg = _cfg()
    key = config.secret("ELEVENLABS_API_KEY")
    voice = str(cfg.get("elevenlabs_voice_id") or "").strip()
    if not key:
        raise RuntimeError("ELEVENLABS_API_KEY is not set")
    if not voice:
        raise RuntimeError("elevenlabs_voice_id is empty; pick a voice id in your ElevenLabs account")
    # Raw 24 kHz 16-bit PCM: no MP3 decoder needed, we wrap it in a WAV ourselves.
    r = requests.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice}/stream",
        params={"output_format": "pcm_24000"},
        headers={"xi-api-key": key, "Content-Type": "application/json"},
        json={"text": text, "model_id": cfg.get("elevenlabs_model") or "eleven_turbo_v2_5",
              "voice_settings": {"stability": 0.5, "similarity_boost": 0.8}},
        timeout=60,
    )
    r.raise_for_status()
    if not r.content:
        raise RuntimeError("ElevenLabs returned no audio")
    return _write_wav(out, r.content, 24000)


_KOKORO: dict[tuple[str, str], Any] = {}


def _tts_kokoro(text: str, out: Path) -> Path:
    cfg = _cfg()
    model = str(cfg.get("kokoro_model_path") or "").strip()
    voices = str(cfg.get("kokoro_voices_path") or "").strip()
    if not (model and voices and Path(model).expanduser().exists() and Path(voices).expanduser().exists()):
        raise RuntimeError("Kokoro model files not found; set kokoro_model_path and kokoro_voices_path "
                           "(download kokoro-v1.0.onnx and voices-v1.0.bin from the kokoro-onnx GitHub releases)")
    try:
        from kokoro_onnx import Kokoro
    except ImportError as exc:
        raise RuntimeError("kokoro-onnx is not installed. Run: pip install kokoro-onnx") from exc
    key = (model, voices)
    if key not in _KOKORO:
        _KOKORO[key] = Kokoro(str(Path(model).expanduser()), str(Path(voices).expanduser()))
    samples, rate = _KOKORO[key].create(text, voice=str(cfg.get("kokoro_voice") or "af_heart"),
                                        speed=float(cfg.get("kokoro_speed") or 1.0), lang="en-us")
    return _write_wav(out, samples, int(rate))


def _tts_system(text: str, out: Path) -> Path:
    """pyttsx3 first (works on all three systems), then the OS command line voice."""
    errors: list[str] = []
    if _have("pyttsx3"):
        try:
            import pyttsx3
            engine = pyttsx3.init()
            engine.save_to_file(text, str(out))
            engine.runAndWait()
            if out.exists() and out.stat().st_size > 0:
                return out
            errors.append("pyttsx3 wrote no file")
        except Exception as exc:
            errors.append(f"pyttsx3: {exc}")
    system = platform.system()
    if system == "Darwin" and shutil.which("say"):
        aiff = out.with_suffix(".aiff")
        subprocess.run(["say", "-o", str(aiff), text], check=True, timeout=120)
        return aiff
    for exe in ("espeak-ng", "espeak"):
        if shutil.which(exe):
            subprocess.run([exe, "-w", str(out), text], check=True, timeout=120)
            return out
    raise RuntimeError("no system voice available (" + "; ".join(errors or ["install pyttsx3, or espeak-ng on Linux"]) + ")")


_ENGINES: dict[str, Callable[[str, Path], Path]] = {
    "elevenlabs": _tts_elevenlabs,
    "kokoro": _tts_kokoro,
    "system": _tts_system,
}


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

    Tries the configured engine, then falls back to the system voice.
    """
    spoken = clean_for_speech(text)
    if not spoken:
        raise ValueError("nothing to say")
    cfg = _cfg()
    if _demo():
        out = Path(out_path).expanduser() if out_path else _default_out_path()
        return str(_silent_wav(out))
    engine = str(cfg.get("tts_engine") or "system").lower()
    if engine not in _ENGINES:
        raise ValueError(f"unknown tts_engine '{engine}'; use elevenlabs, kokoro or system")
    out = Path(out_path).expanduser() if out_path else _default_out_path()
    out.parent.mkdir(parents=True, exist_ok=True)
    order = [engine] + (["system"] if engine != "system" else [])
    last: Optional[Exception] = None
    result: Optional[Path] = None
    for name in order:
        try:
            result = _ENGINES[name](spoken, out)
            break
        except Exception as exc:
            last = exc
            log.warning("tts engine %s failed: %s", name, exc)
    if result is None:
        raise RuntimeError(f"could not speak: {last}")
    if cfg.get("play_audio", True):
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
# wake word
# ---------------------------------------------------------------------------
def _norm(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def strip_wake_word(transcript: str, wake_word: str, aliases: Iterable[str] = ()) -> Optional[str]:
    """If the transcript starts with the wake word (or a close spelling), return the
    command that follows it ("" if there is none yet). Otherwise return None."""
    words = _norm(transcript)
    if not words:
        return None
    candidates = [wake_word, *aliases]
    for cand in candidates:
        target = _norm(cand)
        if not target:
            continue
        n = len(target)
        # Look at the first few words so "um hey nymrax ..." still counts.
        for start in range(0, min(3, len(words))):
            window = words[start:start + n]
            if len(window) < n:
                break
            ratio = difflib.SequenceMatcher(None, " ".join(window), " ".join(target)).ratio()
            if ratio >= 0.8:
                return " ".join(words[start + n:]).strip()
    return None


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


def ask_router(text: str) -> str:
    """Send a spoken command to the router and return the words to speak back."""
    try:
        from ..router import core  # lazy: the router imports tools, not the other way round
    except ImportError:
        from ..models import chat
        return chat(text, system="You are a voice assistant. Answer in one or two short sentences.")
    return _answer_text(core.handle(text, surface="voice"))


def _record(stream: Any, detector: UtteranceDetector, max_wait_secs: float) -> Any:
    """Read the microphone until one utterance is complete. Returns float32 samples or None."""
    import numpy as np

    frames: list[Any] = []
    deadline = time.time() + max_wait_secs
    detector.reset()
    pre: list[Any] = []  # keep a little audio from before speech starts
    while time.time() < deadline and not kill_switch_on():
        data, _ = stream.read(_CHUNK)
        chunk = np.asarray(data[:, 0], dtype=np.float32)
        rms = float(np.sqrt(np.mean(chunk ** 2)))
        done = detector.feed(rms)
        if detector.started:
            frames.extend(pre)
            pre.clear()
            frames.append(chunk)
        else:
            pre.append(chunk)
            pre[:] = pre[-4:]
        if done:
            return np.concatenate(frames)
    return None


def run_voice_loop(max_commands: Optional[int] = None) -> int:
    """Listen for the wake word, run what you say, speak the answer. Blocks until the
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

    wake = str(cfg.get("wake_word") or "hey nymrax")
    aliases = [str(a) for a in (cfg.get("wake_aliases") or [])]
    per_second = SAMPLE_RATE / _CHUNK
    detector = UtteranceDetector(
        threshold=float(cfg.get("vad_energy", 0.01)),
        silence_chunks=max(1, int(float(cfg.get("vad_silence_secs", 0.7)) * per_second)),
        max_chunks=max(2, int(float(cfg.get("max_utterance_secs", 15.0)) * per_second)),
    )
    device = cfg.get("input_device") or None
    handled = 0
    log.info("voice loop listening for %r (create %s to stop)", wake, kill_switch_path())
    stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                            blocksize=_CHUNK, device=device)
    with stream:
        try:
            while not kill_switch_on():
                samples = _record(stream, detector, max_wait_secs=2.0)
                if samples is None:
                    continue
                heard = transcribe_samples(samples)
                command = strip_wake_word(heard, wake, aliases)
                if command is None:
                    continue
                if not command:  # only the wake word: wait for the command itself
                    samples = _record(stream, detector, float(cfg.get("command_wait_secs", 8.0)))
                    command = transcribe_samples(samples) if samples is not None else ""
                if not command:
                    continue
                log.info("voice command: %s", command)
                try:
                    answer = ask_router(command)
                except Exception as exc:
                    log.error("router failed: %s", exc)
                    answer = "Sorry, something went wrong with that."
                if answer and not kill_switch_on():
                    try:
                        speak(answer)
                    except Exception as exc:
                        log.error("could not speak: %s", exc)
                        print(f"Nymrax: {answer}")
                    # drop whatever the microphone heard while we were talking
                    try:
                        while stream.read_available > 0:
                            stream.read(min(stream.read_available, _CHUNK))
                    except Exception:
                        pass
                handled += 1
                if max_commands is not None and handled >= max_commands:
                    break
        except KeyboardInterrupt:
            pass
    return handled


# ---------------------------------------------------------------------------
# health
# ---------------------------------------------------------------------------
def health() -> tuple[bool, str]:
    cfg = _cfg()
    parts: list[str] = []
    ok = True
    if _have("faster_whisper"):
        parts.append(f"stt ok ({cfg.get('stt_model')})")
    else:
        ok = False
        parts.append('stt missing (pip install "nymrax[voice]")')
    engine = str(cfg.get("tts_engine") or "system")
    if engine == "elevenlabs":
        if config.secret("ELEVENLABS_API_KEY") and cfg.get("elevenlabs_voice_id"):
            parts.append("tts elevenlabs key and voice id present")
        else:
            ok = False
            parts.append("tts elevenlabs needs ELEVENLABS_API_KEY and elevenlabs_voice_id")
    elif engine == "kokoro":
        m, v = str(cfg.get("kokoro_model_path") or ""), str(cfg.get("kokoro_voices_path") or "")
        if _have("kokoro_onnx") and m and v and Path(m).expanduser().exists() and Path(v).expanduser().exists():
            parts.append("tts kokoro ok")
        else:
            ok = False
            parts.append("tts kokoro needs kokoro-onnx plus the two model files")
    else:
        if _have("pyttsx3") or shutil.which("say") or shutil.which("espeak-ng") or shutil.which("espeak"):
            parts.append("tts system ok")
        else:
            ok = False
            parts.append("tts system missing (pip install pyttsx3, or install espeak-ng)")
    parts.append("microphone libs ok" if _have("sounddevice") else "sounddevice missing (needed for the voice loop)")
    return ok, "; ".join(parts)
