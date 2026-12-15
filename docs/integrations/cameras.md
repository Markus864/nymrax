# Cameras and vision

Nymrax can look through your webcam or IP cameras, say what it sees, remember it, send a daily
summary and tell you when something changes.

Tools:

| Tool | What it does |
|---|---|
| `look` | "what do you see on the front door camera", "check the cameras" |
| `camera_history` | what a camera saw in the last N hours |
| `camera_digest` | a short summary of the last day |
| `watch_camera` | "watch the kitchen for 10 minutes": alerts you, with a photo, when something changes |
| `stop_watching_camera`, `camera_watches` | stop a watch, list the running ones |
| `camera_listening` | pause, resume or check the audio listener (you type it; a model cannot call it) |

None of them post anything to the public. Alerts go only to you, through your notification channel.
To watch continuously (no end time), run `nymrax run cameras`: a loop that looks at every camera each
interval and alerts on changes.

**Camera names only.** Every tool takes the camera's *name* from your `config.yaml`. A model or a
client can never hand Nymrax an address, a file path or a webcam number: anything that is not one of
your configured names is refused with an error that lists the names it does know.

## Privacy, in plain words

- Nymrax stores only text descriptions of what it saw, in `cameras.db` in your data folder. It
  does not save the pictures. Descriptions older than `history_days` are deleted.
- The picture itself is sent to whichever vision model you choose. With a local model (Ollama),
  pictures never leave your computer. With a cloud provider (Anthropic, OpenAI, Gemini ...), each
  picture is uploaded to that company. If the camera sees inside your home, prefer a local model.
- Camera passwords stay in `.env`, never in `config.yaml`, and are hidden in error messages.
- Alert photos are sent from memory to your own Slack channel and are never saved on your computer.
  Set `alert_photo: false` to get text-only alerts.
- Timed watches only start when you ask, stop by themselves, and are capped (`watch_max_minutes`,
  `watch_max_concurrent`, `watch_max_alerts`).

## What you need

1. `pip install "nymrax[vision]"` (installs OpenCV, used for webcams and RTSP).
2. A vision model. Easiest and private: install [Ollama](https://ollama.com), then
   `ollama pull moondream` (small and fast) or `ollama pull llava` (better descriptions, slower).
   Or leave the vision settings empty to use your main model if it can read images.
3. Your cameras.

## Finding your camera's address

- **Webcam**: use its number. `0` is usually the built-in one; try `1`, `2` if it is wrong.
- **RTSP (most IP cameras)**: look in the camera's app or web page for "RTSP". The address looks
  like `rtsp://user:password@192.0.2.50:554/stream1`. The path (`stream1`) differs by brand;
  search "<your brand> RTSP URL". Enable RTSP and create a camera account in the camera's settings.
  Test it in VLC: Media, Open Network Stream.
- **HTTP snapshot**: some cameras give a still-picture link (it ends in `.jpg` or `snapshot`).
  Use that link as the source.
- **Wyze and other brands without RTSP**: they need a bridge. The open-source
  [docker-wyze-bridge](https://github.com/mrlt8/docker-wyze-bridge) turns Wyze cameras into RTSP
  streams on your own network. Point Nymrax at the bridge's RTSP address.

## config.yaml

```yaml
integrations:
  cameras:
    enabled: true
    cameras:
      - name: front door
        source: "rtsp://admin:${CAM1_PASSWORD}@192.0.2.50:554/stream1"
      - name: desk
        source: 0
      - name: garage
        source: "http://192.0.2.60/snapshot.jpg"
    vision_provider: ollama     # leave empty to use your main model
    vision_model: llava         # the richer model, used for single looks ("what do you see")
    vision_model_fast: moondream  # the small quick model, used for polling and watches;
                                  # empty = use vision_model. vision_provider_fast: another provider
    interval_seconds: 300
    history_days: 14
    alert_on_change: true
    alert_photo: true
    # timed watches
    watch_sample_seconds: 30      # how often a watch checks the picture
    watch_diff_threshold: 8.0     # how much the picture must change (0-255) before the model is asked
    watch_max_minutes: 120
    watch_max_concurrent: 4
    watch_alert_cooldown_seconds: 30
    watch_max_alerts: 20
```
(`192.0.2.x` addresses in this page are documentation examples. Use your camera's real address.)

## .env

```
CAM1_PASSWORD=your-camera-password
```

Any `${NAME}` in a source is replaced with that value from `.env`.

## Timed watches

Say "watch the kitchen for 10 minutes" (or "watch the front door camera for 2 hours"), or call
`watch_camera`. Every `watch_sample_seconds` Nymrax grabs a picture and compares it with the last one
using a cheap pixel check on a tiny grayscale copy. **If the picture did not change, the vision model
is not called at all.** If it changed, the fast model describes it; if the description is meaningfully
different from the last one, you get an alert with the photo. You also get one message when the watch
starts (what it sees right now) and one when it ends. Add a focus ("watch the garage for 30 minutes,
look out for a dog") to tell the model what matters. Say "stop watching" to end it early.

Without OpenCV or Pillow the pixel check cannot read the pictures, so every tick is sent to the model.
Install the vision extra (`pip install "nymrax[vision]"`), especially with a paid cloud model.

Where the photo goes: with Slack turned on, to `integrations.slack.notify_channel` (the Slack app needs
the `files:write` scope; re-install the app after adding it). If that fails or Slack is off, the alert
arrives as text through the normal notification path.

## The audio listener (smoke alarm, distress words)

Optional and off by default. It listens to the audio of your RTSP cameras around the clock, on your
computer only:

- **Smoke or CO alarm**: a loud, sustained tone in the 2.9 to 3.7 kHz band, three beeps within 8 seconds,
  raises an alert with a photo.
- **Distress words**: speech is transcribed locally with faster-whisper and checked against
  `listener_distress_phrases` (plain phrases, any case; edit the list to suit your home). A match
  raises an alert with a photo and a one-line description of the scene.
- **Pause**: say "stop listening" near a camera (or type "pause camera listening"). Nothing is logged
  and distress words are ignored until you say "start listening". The smoke-alarm detector keeps
  running because it keeps no words, only a beep pattern.
- **Its own voice**: while Nymrax is speaking, camera audio is thrown away, so it never hears itself.
- **What is kept**: text only. Transcripts and alert notes go in your vault under
  `11-Logs/cameras/<date>.md` and are deleted after `listener_log_days` (30). No audio and no pictures
  are ever written to disk.

```yaml
integrations:
  cameras:
    listener_enabled: true
    listener_cameras: []              # names; empty = every RTSP camera
    listener_whisper_model: base.en   # small.en is more accurate, slower
    listener_distress_phrases: ["help me", "call 911", "there's a fire"]
    listener_alert_cooldown_seconds: 600
    listener_log_days: 30
```

It needs `ffmpeg` on your PATH and `pip install "nymrax[voice]"` (faster-whisper). Start it with
`nymrax run cameras` (it runs next to the picture watcher). `nymrax doctor` reports what is missing.
Think before you turn it on: it records what people say in the room, as text. Tell the people who live
there, and do not point it at rooms where people expect privacy.

## Test it

- In demo mode (`NYMRAX_DEMO=1`) you get two pretend cameras and no network use.
- For real: ask Nymrax "check the cameras". Or in Python:
  `from nymrax.integrations import cameras; print(cameras.look("front door"))`.
- Start the watcher: `nymrax run cameras`.
  When something changes you get an alert through Nymrax's notification channel if one is set up,
  otherwise it is written to the log.

## Common problems

- **"OpenCV is not installed"**: run `pip install "nymrax[vision]"`.
- **"did not open"**: wrong address or password, RTSP not enabled on the camera, or a different
  network. Test the same address in VLC.
- **Black first picture from a webcam**: handled by a short warm-up; if it persists try another number.
- **Slow descriptions on a laptop**: use `moondream`, or raise `interval_seconds`.
- **A watch never alerts**: the picture may not change enough. Lower `watch_diff_threshold`, or shorten
  `watch_sample_seconds`. **A watch alerts too often**: raise the threshold.
- **No photo in Slack, only text**: add the `files:write` scope to the Slack app and re-install it.
- **"unknown camera"**: use a name from `integrations.cameras.cameras`; the error lists them.
- **Too many change alerts**: lighting changes can fool a small model. Raise `interval_seconds`
  or set `alert_on_change: false` and use `camera_digest` instead.
