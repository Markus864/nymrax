# Voice

Talk to Nymrax and have it talk back. This integration gives you:

- **Speech to text** with faster-whisper. It runs on your own computer. No account, no cost.
- **Text to speech** in this order: ElevenLabs (best quality, paid cloud service, streamed so it starts talking quickly), then Kokoro (good, free, runs locally), then your system voice (works everywhere, sounds robotic). Whatever is not set up is skipped.
- **A hands-free conversation loop** (optional). Say "hey nymrax" (or clap twice, if you turn that on). Nymrax answers, then keeps listening so you can follow up without repeating the wake word.

It is off until you turn it on. It never sends anything outside your computer except the text you ask ElevenLabs to speak, and only if you set that voice up.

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

The first time you transcribe, faster-whisper downloads the models: `small.en` (about 480 MB) for your commands and `tiny.en` (about 75 MB) for the wake word. After that it works offline.

macOS asks permission for the microphone the first time. Allow it for your terminal.

## 2. Turn it on

In `config.yaml` (inside your Nymrax home folder):

```yaml
integrations:
  voice:
    enabled: true
    stt_engine: faster-whisper
    stt_model: small.en        # transcribes what you say. tiny.en, base.en, small.en, medium.en (or without .en)
    stt_language: en           # "en" uses the English-only models. Any other language switches to the
                               # multilingual model of the same size. Empty = detect automatically.
    tts_engine: auto           # auto | elevenlabs | kokoro | system
    wake_word: "hey nymrax"    # any phrase you like
    play_audio: true           # play spoken answers on the speaker
    # kill_switch_file: ""     # empty = <data folder>/voice.off
```

`auto` tries ElevenLabs, then Kokoro, then the system voice, skipping any that are not set up. `elevenlabs` does the same. `kokoro` tries Kokoro then the system voice. `system` uses only the system voice. If one fails mid-sentence the next one takes over, so you always hear something.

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

#### Streaming and the failure switch

ElevenLabs audio is requested as raw 24 kHz PCM (`elevenlabs_output_format: pcm_24000`) and played through the speaker while it is still arriving, so the first words come out in well under a second. No MP3 decoder is needed.

Every real failure (network, quota, bad key) is written to `voice/tts_failures.log` in your data folder. If ElevenLabs fails `tts_failure_limit` times (default 3) within `tts_failure_window_secs` (default 900), Nymrax creates `voice/tts_force_kokoro.flag` and stops trying ElevenLabs, so you are not waiting on a dead service every reply. A single success clears the count. To go back to ElevenLabs, delete the flag file. `nymrax doctor` tells you when the switch has tripped.

#### Make a voice clone of yourself

Only clone a voice you own or have written permission to use. ElevenLabs requires you to confirm this.

1. Record 1 to 3 minutes (more is better, up to 30) of yourself talking naturally. Use a quiet room, a decent microphone, and no music or background noise. Read a book page or talk about your day. Save as mp3 or wav.
2. In ElevenLabs open **Voices**, then **Add a new voice**, then **Instant Voice Clone** (the quick one) or **Professional Voice Clone** (higher quality, needs more audio and a verification step; check your plan includes it).
3. Name it, upload your recordings, tick the box confirming you have the rights, and create it.
4. Open the voice and copy its **Voice ID**. Put that in `elevenlabs_voice_id`.
5. Test it: run the test in section 5.

Your recordings and voice id stay in your own ElevenLabs account. Nymrax does not ship any voice samples, and you should not commit your voice id or recordings to a public repository.

## 4. The hands-free loop

Run it from a terminal (or `nymrax run voice`):

```
python -c "from nymrax.integrations.voice import run_voice_loop; run_voice_loop()"
```

How it works:

1. **Wake detection.** A small, fast model (`wake_model`, default `tiny.en`) transcribes the last 2.5 seconds of audio twice a second on its own thread. If the text contains your `wake_word` or one of `wake_aliases`, it wakes. Quiet rooms cost almost nothing: windows below `wake_rms_gate` are skipped. After a wake it ignores further wakes for `wake_cooldown_secs`.
2. **Acknowledgement.** You hear `wake_ack_phrase` ("Yeah, go ahead.") or a short beep (`wake_ack: sound`, or your own file in `wake_ack_sound`), or nothing (`wake_ack: none`).
3. **Your command.** The bigger model (`stt_model`, default `small.en`) transcribes it. If you only said the wake word, it waits up to `command_wait_secs` for the request. If you say the wake word again inside the request it is stripped off.
4. **The answer.** The request goes to the Nymrax router (`surface="voice"`) like any typed message. Anything that needs approval (posting, sending) still waits in the approval queue. The reply is cleaned for speech (see below) and spoken.
5. **Follow-ups.** It keeps listening, so you can just talk again. The conversation ends after `conversation_idle_secs` (30) of nothing, or after `conversation_max_empty_turns` (2) silent turns in a row. Each wake starts a fresh conversation with fresh history, so an old topic never leaks into a new one.

**It never listens to itself.** While anything is speaking, and for `speak_tail_secs` afterwards (room echo), the loop ignores the microphone, and whatever the microphone buffered meanwhile is thrown away. This also covers the `say_out_loud` tool.

**What gets cleaned out of a reply before it is spoken** (the `voice` channel): markdown (headings, bullets, bold, tables, link text is kept), code blocks (if the whole reply was code you hear "The code is on your screen."), links (they become "a link"), emoji, and "computer-speak". Computer-speak means phrases that make an assistant sound like a manual or a call centre: `type 'status' to ...`, "feel free to ask", "how can I help", "as an AI model" and similar. If one is found the whole reply is replaced by `empty_reply_phrase` ("Didn't catch that. Say it again?"), because that is better than reading it aloud. Add your own banned phrases to `scrub_phrases`. Other channels exist for code that reuses the scrubber: `subtitle` (keeps links) and `text` (only removes computer-speak); `register_channel()` adds more.

### Optional: double clap

```yaml
    clap_wake: true
    clap_threshold: 15000      # loudest sample on a 0-32767 scale. Lower it if your microphone is quiet.
```

Two sharp claps between 0.15 and 0.8 seconds apart wake it exactly like the wake word. Claps are only detected on the loud peak, so a door slam can also trigger it; raise `clap_threshold` if so.

### Optional: your own trained wake word model

The whisper detector works with any phrase and needs no training. If you want something lighter and more precise, [train your own model](voice-wake-word-training.md) and set `wake_engine: openwakeword` and `wake_model_path`.

### Tips

If the wake word keeps being misheard, say it a few times and add the spellings you see in the log to `wake_aliases` (log level INFO shows what was heard). If it wakes on room noise, raise `wake_threshold` (spelling similarity, default 0.8) or `vad_energy` (for example 0.02). If it cuts you off mid-sentence, raise `vad_silence_secs` (default 1.5).

**Kill switch.** Create the file `voice.off` inside your data folder (or whatever `kill_switch_file` points to) and the loop stops within a moment and refuses to start. Delete the file to allow it again. Example:

```
# macOS / Linux
touch ~/.nymrax/data/voice.off
# Windows PowerShell
New-Item $HOME\.nymrax\data\voice.off
```

The loop keeps the microphone open while it runs, so only run it when you want it listening. Audio is held in memory only for the wake window and the current sentence; nothing is recorded to disk.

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
- **It answers itself or hears its own voice**: raise `speak_tail_secs` (try 0.8), use headphones, or move the microphone away from the speaker.
- **The wake word never fires**: run with logging at INFO to see what the wake model heard, add that spelling to `wake_aliases`, or lower `wake_threshold` to 0.7.
- **Non-English**: set `stt_language` to your language code. The `.en` models are swapped for the multilingual ones automatically (the wake word model too), and you should write the wake word the way your language's transcript would spell it.
- **ElevenLabs stopped being used**: the failure switch tripped. Read `voice/tts_failures.log`, fix the cause, then delete `voice/tts_force_kokoro.flag`.
- **ElevenLabs works once then fails**: you ran out of characters on your plan, or the key lacks text-to-speech access. Nymrax falls back to the system voice.
- **Kokoro: "model files not found"**: both paths must exist. Check for typos and that you downloaded both files.
- **Slow transcription**: use `stt_model: base.en` or `tiny.en`. A GPU with CUDA is used automatically if available.
