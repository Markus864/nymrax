# Train your own wake word

The default wake detector listens with a small speech-to-text model and looks for your phrase in the text. It works for any phrase with no training. This page is for when you want a dedicated model: it uses almost no CPU, ignores most look-alike speech and does not depend on how Whisper happens to spell your phrase.

The pipeline uses [openWakeWord](https://github.com/dscripka/openWakeWord). You do not record anything. A text-to-speech voice says your phrase thousands of times in different voices, speeds and pitches (positives), and says lots of other speech, including phrases that sound close to yours (negatives). openWakeWord then trains a small model on those clips plus its own large set of everyday speech.

The helper script is [`scripts/train_wake_word.py`](https://github.com/Markus864/nymrax/blob/main/scripts/train_wake_word.py). Use your own phrase everywhere below ("hey nymrax" is just the default example).

## What you need

- A computer with Python 3.11+ and about 25 GB free disk space (the shared feature download is 17 GB).
- A GPU is strongly recommended for training: a free Colab T4 takes about 30 minutes, a CPU can take many hours.
- `ffmpeg` on your PATH (converts the generated audio).
- Either `pip install edge-tts` (many voices, needs internet while generating) or [piper](https://github.com/rhasspy/piper) with a folder of downloaded voice `.onnx` files (works offline).
- A clone of openWakeWord: `git clone https://github.com/dscripka/openwakeword` then `pip install -e ./openwakeword` and its training extras (`pip install torch torchinfo torchmetrics speechbrain==0.5.14 audiomentations==0.33.0 torch-audiomentations==0.11.0 acoustics==0.2.6 pronouncing datasets webrtcvad pyyaml mutagen`). Follow the openWakeWord training docs if versions have moved on.

## 1. Make the clips

```
python scripts/train_wake_word.py samples --wake "hey nymrax" --out work/wake --engine edge-tts
```

By default that creates 2,000 positive and 4,000 negative clips (change with `--positives` and `--negatives`). With piper instead:

```
python scripts/train_wake_word.py samples --wake "hey nymrax" --out work/wake --engine piper --piper-voices path/to/voices
```

Negatives are generic speech plus near-misses built from your phrase (for "hey nymrax": "hey jason", "hi nymrax", "nymrax", ...). Add your own confusables, one per line, with `--extra-negatives my_phrases.txt`. Words you often say near the assistant, names of people in your home, and anything your current wake detector wrongly triggered on are the best additions.

It is safe to run again; existing clips are kept.

## 2. Split and write the training config

```
python scripts/train_wake_word.py config --wake "hey nymrax" --out work/wake
```

This splits the clips 80/20 into the folders openWakeWord expects and writes `work/wake/hey_nymrax.yaml`. Use `--name` to choose a different model name and `--steps` to train longer or shorter (default 50,000).

## 3. Download the shared feature files (once, 17 GB)

```
python scripts/train_wake_word.py features --out work/wake
```

These are pre-computed features of about 2,000 hours of ordinary audio, used as the "everything else" class so the model learns what your phrase is not.

## 4. Train

```
python scripts/train_wake_word.py train --out work/wake --openwakeword path/to/openwakeword
```

This runs openWakeWord's own `train.py` twice (augment clips, then train). The script also patches a known `torch-audiomentations` incompatibility with newer torchaudio if it finds one. When it finishes it lists the model files; the one you want is `work/wake/output/hey_nymrax/hey_nymrax.onnx`.

If you have no GPU, run the same four commands in a free Google Colab notebook (Runtime, then Change runtime type, then T4 GPU), then download the `.onnx` file.

## 5. Use it in Nymrax

```
pip install openwakeword
```

```yaml
integrations:
  voice:
    wake_engine: openwakeword
    wake_model_path: /path/to/hey_nymrax.onnx
    wake_threshold: 0.5        # model score 0-1. Higher = fewer false wakes, more misses
    wake_cooldown_secs: 3.0
```

On the first run openWakeWord downloads its shared audio-feature models (a few MB) if they are missing. Run `nymrax doctor` to check, then start the loop.

## Tuning

- **Wakes by accident**: raise `wake_threshold` (0.6, 0.7), or retrain with more `--extra-negatives` for the sounds that trigger it.
- **Misses you**: lower `wake_threshold` (0.4), or retrain with more positives and more rate/pitch variety.
- **Different accent or voice**: edge-tts has voices for many English accents and other languages. Edit the `EDGE_VOICES` list at the top of the script to match how you and your household speak, and write your phrase in the language you speak it.
- A trained model replaces the whisper wake detector only. Your commands are still transcribed by `stt_model`.

## Privacy

Everything is generated and trained on your own machine or notebook. With `edge-tts` the phrases (your wake word and the negatives) are sent to Microsoft's text-to-speech service to be turned into audio; use piper if you do not want that. Do not commit trained models of a personal wake phrase or the `work/` folder to a public repository if the phrase is private.
