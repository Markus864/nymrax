# Voice

Talk to Nymrax and have it talk back. This integration gives you:

- **Speech to text** with faster-whisper. It runs on your own computer. No account, no cost.
- **Text to speech** with one of three voices: ElevenLabs (best quality, paid cloud service), Kokoro (good, free, runs locally) or your system voice (works everywhere, sounds robotic).
- **A wake-word loop** (optional). Say "hey nymrax", then your request. Nymrax answers out loud.

It is off until you turn it on. It never sends anything outside your computer except the text you ask ElevenLabs to speak, and only if you choose ElevenLabs.

## Tools

| Tool | What it does | Needs approval? |
| --- | --- | --- |
| `transcribe_audio` | Turns an audio file into text. | No (local) |
| `say_out_loud` | Speaks text on your computer's speaker. | No (local, nothing is sent to anyone) |

## 1. Install

```
pip install "nymrax[voice]"
```

Optional extras, install only what you use:

```
pip install pyttsx3        # the "system" voice on Windows, macOS and Linux
pip install kokoro-onnx    # the "kokoro" voice
```

### System requirements

| | Windows | macOS | Linux (Debian/Ubuntu) |
| --- | --- | --- | --- |
| PortAudio (microphone and speaker) | Included with the `sounddevice` wheel. Nothing to do. | Included with the wheel. If it fails: `brew install portaudio` | `sudo apt install libportaudio2` |
| ffmpeg (only needed for unusual audio files such as m4a) | `winget install ffmpeg` | `brew install ffmpeg` | `sudo apt install ffmpeg` |
| System voice | pyttsx3 (uses the built-in Windows voices) | Built in (`say`), or pyttsx3 | `sudo apt install espeak-ng` |
| libsndfile (used by `soundfile`) | Included | Included | `sudo apt install libsndfile1` |

The first time you transcribe, faster-whisper downloads the model you chose (`base` is about 150 MB). After that it works offline.

macOS asks permission for the microphone the first time. Allow it for your terminal.

## 2. Turn it on

In `config.yaml` (inside your Nymrax home folder):

```yaml
integrations:
  voice:
    enabled: true
    stt_engine: faster-whisper
    stt_model: base            # tiny, base, small, medium. Bigger is more accurate and slower.
    stt_language: en           # empty = detect automatically
    tts_engine: system         # elevenlabs | kokoro | system
    wake_word: "hey nymrax"
    play_audio: true           # play spoken answers on the speaker
    # kill_switch_file: ""     # empty = <data folder>/voice.off
```

If your chosen voice fails, Nymrax falls back to the system voice so you still hear something.

## 3. Pick a voice

### System voice (default)

Nothing to set up beyond the requirements above.

### Kokoro (free, local)

1. Install it: `pip install kokoro-onnx`.
2. Download two files from the releases page of the kokoro-onnx project: https://github.com/thewh1teagle/kokoro-onnx/releases (look for `kokoro-v1.0.onnx` and `voices-v1.0.bin`).
3. Put them anywhere you like and point to them:

```yaml
    tts_engine: kokoro
    kokoro_model_path: /path/to/kokoro-v1.0.onnx
    kokoro_voices_path: /path/to/voices-v1.0.bin
    kokoro_voice: af_heart     # see the project page for the voice list
    kokoro_speed: 1.0
```

### ElevenLabs (cloud, best quality)

1. Sign up at https://elevenlabs.io.
2. Create an API key: https://elevenlabs.io/app/settings/api-keys. Give it text-to-speech access.
3. Add it to your `.env`:

```
ELEVENLABS_API_KEY=your_key_here
```

4. Pick a voice id (see the next section) and set:

```yaml
    tts_engine: elevenlabs
    elevenlabs_voice_id: "your_voice_id"
    elevenlabs_model: eleven_turbo_v2_5   # fast. eleven_multilingual_v2 is richer but slower.
```

ElevenLabs charges by the character, so a plan with enough characters for your use matters. The free plan has a small monthly allowance.

#### Make a voice clone of yourself

Only clone a voice you own or have written permission to use. ElevenLabs requires you to confirm this.

1. Record 1 to 3 minutes (more is better, up to 30) of yourself talking naturally. Use a quiet room, a decent microphone, and no music or background noise. Read a book page or talk about your day. Save as mp3 or wav.
2. In ElevenLabs open **Voices**, then **Add a new voice**, then **Instant Voice Clone** (the quick one) or **Professional Voice Clone** (higher quality, needs more audio and a verification step; check your plan includes it).
3. Name it, upload your recordings, tick the box confirming you have the rights, and create it.
4. Open the voice and copy its **Voice ID**. Put that in `elevenlabs_voice_id`.
5. Test it: run the test in section 5.

Your recordings and voice id stay in your own ElevenLabs account. Nymrax does not ship any voice samples, and you should not commit your voice id or recordings to a public repository.

## 4. The wake-word loop

Run it from a terminal:

```
python -c "from nymrax.integrations.voice import run_voice_loop; run_voice_loop()"
```

How it works:

1. It listens to your microphone and cuts speech into short phrases when you pause.
2. Each phrase is turned into text. If it starts with the wake word, the rest is your request. If you only say the wake word, it waits a few seconds for the request.
3. The request goes to the Nymrax router (`surface="voice"`) like any typed message. Anything that needs approval (posting, sending) still waits in the approval queue.
4. The answer is spoken.

Tips: if the wake word keeps being misheard, say it a few times and add the spellings you see in the log to `wake_aliases`. If it triggers on room noise, raise `vad_energy` (for example 0.02). If it cuts you off, raise `vad_silence_secs`.

**Kill switch.** Create the file `voice.off` inside your data folder (or whatever `kill_switch_file` points to) and the loop stops within a moment and refuses to start. Delete the file to allow it again. Example:

```
# macOS / Linux
touch ~/.nymrax/data/voice.off
# Windows PowerShell
New-Item $HOME\.nymrax\data\voice.off
```

The loop keeps the microphone open while it runs, so only run it when you want it listening, and nothing is recorded to disk.

## 5. Test it

```
python -c "from nymrax.integrations.voice import speak; print(speak('Hello, this is Nymrax.'))"
python -c "from nymrax.integrations.voice import transcribe; print(transcribe('some_recording.wav'))"
nymrax doctor
```

Demo mode (`NYMRAX_DEMO=1`) returns a fake transcript and a silent audio file without touching your microphone or speaker.

## Common problems

- **"faster-whisper is not installed"**: run `pip install "nymrax[voice]"`.
- **No sound**: check `play_audio: true`, your system volume and output device. On Linux install `libportaudio2`.
- **`PortAudioError` or no microphone found**: set `input_device` to a device name or number. List them with `python -c "import sounddevice; print(sounddevice.query_devices())"`.
- **Strange text like "thank you" from silence**: that is Whisper guessing. Nymrax drops the common ones. Raise `vad_energy` if it keeps happening.
- **ElevenLabs works once then fails**: you ran out of characters on your plan, or the key lacks text-to-speech access. Nymrax falls back to the system voice.
- **Kokoro: "model files not found"**: both paths must exist. Check for typos and that you downloaded both files.
- **Slow transcription**: use `stt_model: tiny` or `base`. A GPU with CUDA is used automatically if available.
