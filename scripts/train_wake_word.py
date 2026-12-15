#!/usr/bin/env python3
"""Train your own wake word model with openWakeWord.

Works for any phrase ("hey nymrax", "ok computer", "hey assistant"). Nothing here is tied to one name.
Full walkthrough: docs/integrations/voice-wake-word-training.md

Steps (run them in order, each is safe to repeat):

  python scripts/train_wake_word.py samples --wake "hey nymrax" --out work/wake --engine edge-tts
  python scripts/train_wake_word.py config  --wake "hey nymrax" --out work/wake
  python scripts/train_wake_word.py features --out work/wake            # big download, once
  python scripts/train_wake_word.py train   --out work/wake --openwakeword /path/to/openwakeword

``samples``  makes spoken clips of your phrase (positives) and of look-alike phrases (negatives) with
             a text-to-speech voice. Engines: ``edge-tts`` (many voices, needs internet and ffmpeg) or
             ``piper`` (offline; give --piper-voices a folder of .onnx voices).
``config``   splits the clips 80/20 into the folders openWakeWord expects and writes the training YAML.
``features`` downloads the shared negative-class feature files (about 17 GB; skip it if you have them).
``train``    runs openWakeWord's own train.py (augment, then train). A GPU makes this much faster; a free
             Colab T4 works. The result is ``<out>/<model_name>/<model_name>.onnx``.

Then point Nymrax at the file (config.yaml, integrations.voice):

  wake_engine: openwakeword
  wake_model_path: /path/to/hey_nymrax.onnx
"""
from __future__ import annotations

import argparse
import asyncio
import random
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

EDGE_VOICES = [
    "en-US-DavisNeural", "en-US-GuyNeural", "en-US-AndrewNeural", "en-US-BrianNeural", "en-US-ChristopherNeural",
    "en-US-EricNeural", "en-US-RogerNeural", "en-US-SteffanNeural", "en-US-TonyNeural", "en-US-AriaNeural",
    "en-US-JennyNeural", "en-US-EmmaNeural", "en-US-MichelleNeural", "en-US-AnaNeural", "en-GB-RyanNeural",
    "en-GB-ThomasNeural", "en-GB-LibbyNeural", "en-GB-MaisieNeural", "en-GB-SoniaNeural", "en-AU-NatashaNeural",
    "en-AU-WilliamNeural", "en-CA-ClaraNeural", "en-CA-LiamNeural",
]
EDGE_RATES = ["-25%", "-15%", "-5%", "+0%", "+5%", "+15%", "+25%"]
EDGE_PITCHES = ["-10Hz", "-5Hz", "+0Hz", "+5Hz", "+10Hz"]
PIPER_LENGTH_SCALES = [0.9, 1.0, 1.05, 1.1, 1.15]
PIPER_NOISE_SCALES = [0.3, 0.5, 0.667, 0.8]

# General speech that must NOT wake it. Your own phrases go in --extra-negatives.
GENERIC_NEGATIVES = [
    "what's the time", "where are you", "can you help me", "I'm coming", "okay sure", "thank you", "good morning",
    "no problem", "see you later", "alright then", "let me know", "sounds good", "got it", "right away", "of course",
    "all good", "no rush", "absolutely", "that works", "let me check that for you", "the meeting starts at three",
    "can you turn down the music", "what's for dinner tonight", "I need to grab my keys",
    "did you finish the report yet", "remind me to call her later", "set a timer for ten minutes",
    "play some background music", "show me the weather forecast", "what's on my schedule today",
    "open the news app please", "send a message to mom", "the weather forecast says rain tomorrow afternoon",
    "remember to pick up the dry cleaning before five o'clock", "we should probably leave a little earlier than usual",
    "turn on the lights", "set the temperature to seventy", "play my morning playlist", "add milk to the shopping list",
    "lock the front door", "is the garage open", "set an alarm for seven thirty", "dim the bedroom lights",
    "how long until we arrive", "what time does the store close", "who is calling right now", "how much battery is left",
    "uh huh", "yeah right", "no way", "for sure", "totally agree", "I guess so", "maybe later", "not really",
    "wait what", "that's interesting", "one two three four five", "the quick brown fox jumps over the lazy dog",
    "she sells seashells by the seashore", "how now brown cow", "hey there", "hey you", "hey now", "hey listen",
    "hey what's up", "hey buddy", "hey can you help", "hey wait a second", "hey come here", "hey it's me",
]
COMMON_FIRST_NAMES = ["jason", "jacob", "nathan", "aaron", "martin", "jordan", "marcus", "max", "alex", "sam"]


def slug(wake: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", wake.lower()).strip("_") or "wake_word"


def positive_phrases(wake: str) -> list[str]:
    w = wake.strip()
    parts = w.split(maxsplit=1)
    comma = f"{parts[0]}, {parts[1]}" if len(parts) == 2 else w
    out = {w, w.title(), comma, comma.title() + ".", w + "!", w + "?", w + ",", w.capitalize() + "."}
    return sorted(out)


def negative_phrases(wake: str, extra: list[str]) -> list[str]:
    """Generic speech plus near-misses built from the phrase itself (first word + other names, last word alone)."""
    words = wake.lower().split()
    near: list[str] = []
    if len(words) >= 2:
        near += [f"{words[0]} {n}" for n in COMMON_FIRST_NAMES]          # "hey jason"
        near += [f"hi {' '.join(words[1:])}", f"yo {' '.join(words[1:])}", f"hello {' '.join(words[1:])}"]
        near += [words[-1], f"the {words[-1]}", f"{words[-1]} is here", words[0]]
    else:
        near += [f"the {words[0]}", f"hey {words[0]}s"]
    return GENERIC_NEGATIVES + near + extra


# --------------------------------------------------------------------------- sample generation
def _ffmpeg_to_wav(src: Path, dst: Path) -> bool:
    p = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-ar", "16000", "-ac", "1", str(dst)],
                       capture_output=True, timeout=30)
    return p.returncode == 0 and dst.exists() and dst.stat().st_size > 1000


async def _edge_batch(phrases: list[str], dest: Path, prefix: str, count: int, concurrency: int = 8) -> int:
    import edge_tts

    dest.mkdir(parents=True, exist_ok=True)
    tmp = dest / "_tmp"
    tmp.mkdir(exist_ok=True)
    sem = asyncio.Semaphore(concurrency)

    async def one(i: int) -> bool:
        wav = dest / f"{prefix}_{i:05d}.wav"
        if wav.exists() and wav.stat().st_size > 1000:
            return True
        async with sem:
            for attempt in range(3):
                try:
                    mp3 = tmp / f"{prefix}_{i:05d}.mp3"
                    await edge_tts.Communicate(random.choice(phrases), random.choice(EDGE_VOICES),
                                               rate=random.choice(EDGE_RATES), pitch=random.choice(EDGE_PITCHES)
                                               ).save(str(mp3))
                    ok = _ffmpeg_to_wav(mp3, wav)
                    mp3.unlink(missing_ok=True)
                    if ok:
                        return True
                except Exception:
                    await asyncio.sleep(0.5 * (attempt + 1))
        return False

    results = await asyncio.gather(*(one(i) for i in range(count)))
    shutil.rmtree(tmp, ignore_errors=True)
    return sum(results)


def _piper_batch(phrases: list[str], dest: Path, prefix: str, count: int, voices: Path) -> int:
    dest.mkdir(parents=True, exist_ok=True)
    models = sorted(voices.glob("*.onnx"))
    if not models:
        sys.exit(f"no piper voices (*.onnx) in {voices}")
    done = 0
    for i in range(count):
        wav = dest / f"{prefix}_{i:05d}.wav"
        if wav.exists() and wav.stat().st_size > 1000:
            done += 1
            continue
        cmd = [sys.executable, "-m", "piper", "--model", str(random.choice(models)), "--output_file", str(wav),
               "--length_scale", str(random.choice(PIPER_LENGTH_SCALES)),
               "--noise_scale", str(random.choice(PIPER_NOISE_SCALES))]
        try:
            subprocess.run(cmd, input=random.choice(phrases).encode("utf-8"), check=True, capture_output=True, timeout=30)
            done += 1
        except (subprocess.SubprocessError, OSError):
            continue
        if done % 100 == 0:
            print(f"  {prefix}: {done}/{count}")
    return done


def cmd_samples(a: argparse.Namespace) -> None:
    random.seed(a.seed)
    out = Path(a.out)
    extra = [ln.strip() for ln in Path(a.extra_negatives).read_text(encoding="utf-8").splitlines() if ln.strip()] \
        if a.extra_negatives else []
    jobs = [("pos", positive_phrases(a.wake), out / "positive_clips", a.positives),
            ("neg", negative_phrases(a.wake, extra), out / "negative_clips", a.negatives)]
    if a.engine == "edge-tts":
        if not shutil.which("ffmpeg"):
            sys.exit("ffmpeg is required (it converts the voices' mp3 output to 16 kHz wav)")
        try:
            import edge_tts  # noqa: F401
        except ImportError:
            sys.exit("pip install edge-tts")
        for prefix, phrases, dest, count in jobs:
            n = asyncio.run(_edge_batch(phrases, dest, prefix, count))
            print(f"{prefix}: {n}/{count} clips in {dest}")
    else:
        if not a.piper_voices:
            sys.exit("--piper-voices FOLDER is required with --engine piper (folder of voice .onnx files)")
        for prefix, phrases, dest, count in jobs:
            n = _piper_batch(phrases, dest, prefix, count, Path(a.piper_voices))
            print(f"{prefix}: {n}/{count} clips in {dest}")


# --------------------------------------------------------------------------- config and split
HF_BASE = "https://huggingface.co/datasets/davidscripka/openwakeword_features/resolve/main"
VAL_NAME = "validation_set_features.npy"
ACAV_NAME = "openwakeword_features_ACAV100M_2000_hrs_16bit.npy"


def _split(src: Path, train_dst: Path, test_dst: Path, seed: int) -> tuple[int, int]:
    clips = sorted(src.glob("*.wav"))
    if not clips:
        sys.exit(f"no clips in {src}: run the 'samples' step first")
    random.Random(seed).shuffle(clips)
    cut = int(len(clips) * 0.8)
    for dst, group in ((train_dst, clips[:cut]), (test_dst, clips[cut:])):
        dst.mkdir(parents=True, exist_ok=True)
        for c in group:
            if not (dst / c.name).exists():
                shutil.copy2(c, dst / c.name)
    return cut, len(clips) - cut


def cmd_config(a: argparse.Namespace) -> None:
    import yaml

    out = Path(a.out).resolve()
    name = a.name or slug(a.wake)
    model_dir = out / "output" / name
    pt, pv = _split(out / "positive_clips", model_dir / "positive_train", model_dir / "positive_test", a.seed)
    nt, nv = _split(out / "negative_clips", model_dir / "negative_train", model_dir / "negative_test", a.seed)
    print(f"positives train/test {pt}/{pv}, negatives train/test {nt}/{nv}")
    stub = out / "_psg_stub"        # openWakeWord insists on a piper sample generator path; we bring our own clips
    stub.mkdir(exist_ok=True)
    (stub / "generate_samples.py").write_text(
        "def generate_samples(*args, **kwargs):\n    raise RuntimeError('clips were made ahead of time')\n",
        encoding="utf-8", newline="\n")
    cfg = {
        "model_name": name,
        "target_phrase": [a.wake.lower()],
        "custom_negative_phrases": [],
        "output_dir": str(out / "output"),
        "piper_sample_generator_path": str(stub),
        "n_samples": 0, "n_samples_val": 0, "tts_batch_size": 50,
        "augmentation_rounds": 1, "augmentation_batch_size": 16,
        "rir_paths": [], "background_paths": [], "background_paths_duplication_rate": [],
        "false_positive_validation_data_path": str(out / "features" / VAL_NAME),
        "feature_data_files": {"ACAV100M_sample": str(out / "features" / ACAV_NAME)},
        "batch_n_per_class": {"ACAV100M_sample": 1024, "adversarial_negative": 50, "positive": 50},
        "model_type": "dnn", "layer_size": 32, "steps": a.steps,
        "max_negative_weight": 1500, "target_false_positives_per_hour": 0.2,
    }
    path = out / f"{name}.yaml"
    path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8", newline="\n")
    print(f"wrote {path}")


def cmd_features(a: argparse.Namespace) -> None:
    dest = Path(a.out) / "features"
    dest.mkdir(parents=True, exist_ok=True)
    for fname, size in ((VAL_NAME, "about 0.2 GB"), (ACAV_NAME, "about 17 GB")):
        target = dest / fname
        if target.exists() and target.stat().st_size > 1_000_000:
            print(f"{fname}: already there")
            continue
        print(f"downloading {fname} ({size}) from Hugging Face ...")
        urllib.request.urlretrieve(f"{HF_BASE}/{fname}", target)
    print("features ready")


def _patch_audiomentations() -> None:
    """torch-audiomentations 0.11 calls torchaudio.set_audio_backend, which newer torchaudio removed."""
    import importlib.util
    spec = importlib.util.find_spec("torch_audiomentations")
    if not spec or not spec.submodule_search_locations:
        return
    io_py = Path(next(iter(spec.submodule_search_locations))) / "utils" / "io.py"
    if io_py.exists():
        src = io_py.read_text(encoding="utf-8")
        new = re.sub(r"torchaudio\.set_audio_backend\([^)]*\)", "pass  # patched for torchaudio 2.1+", src)
        if new != src:
            io_py.write_text(new, encoding="utf-8", newline="\n")
            print(f"patched {io_py}")


def cmd_train(a: argparse.Namespace) -> None:
    out = Path(a.out).resolve()
    configs = sorted(out.glob("*.yaml"))
    if not configs:
        sys.exit("no training yaml found: run the 'config' step first")
    train_py = Path(a.openwakeword).expanduser() / "openwakeword" / "train.py"
    if not train_py.exists():
        sys.exit(f"{train_py} not found. Clone https://github.com/dscripka/openwakeword and pass its folder "
                 "with --openwakeword (then: pip install -e that folder)")
    _patch_audiomentations()
    for flag in ("--augment_clips", "--train_model"):
        subprocess.run([sys.executable, str(train_py), "--training_config", str(configs[0]), flag], check=True)
    found = sorted((out / "output").rglob("*.onnx"))
    print("model files:", *map(str, found), sep="\n  ")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("samples", help="make positive and negative training clips")
    s.add_argument("--wake", required=True, help='your wake phrase, e.g. "hey nymrax"')
    s.add_argument("--out", required=True)
    s.add_argument("--engine", choices=["edge-tts", "piper"], default="edge-tts")
    s.add_argument("--piper-voices", help="folder with piper voice .onnx files (engine piper)")
    s.add_argument("--positives", type=int, default=2000)
    s.add_argument("--negatives", type=int, default=4000)
    s.add_argument("--extra-negatives", help="text file, one phrase per line, that sounds like your phrase but must not wake it")
    s.add_argument("--seed", type=int, default=42)
    s.set_defaults(fn=cmd_samples)

    c = sub.add_parser("config", help="split the clips and write the training yaml")
    c.add_argument("--wake", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--name", help="model file name (default: the phrase with underscores)")
    c.add_argument("--steps", type=int, default=50000)
    c.add_argument("--seed", type=int, default=42)
    c.set_defaults(fn=cmd_config)

    f = sub.add_parser("features", help="download the shared negative feature files (about 17 GB)")
    f.add_argument("--out", required=True)
    f.set_defaults(fn=cmd_features)

    t = sub.add_parser("train", help="run openWakeWord training")
    t.add_argument("--out", required=True)
    t.add_argument("--openwakeword", required=True, help="folder of your openwakeword git checkout")
    t.set_defaults(fn=cmd_train)

    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
