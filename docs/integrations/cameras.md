# Cameras and vision

Nymrax can look through your webcam or IP cameras, say what it sees, remember it, send a daily
summary and tell you when something changes.

Tools: `look` ("what do you see on the front door camera", "check the cameras"),
`camera_history` (what a camera saw in the last N hours) and `camera_digest` (a short summary of
the last day). None of them post or send anything outward. To watch continuously, run
`run_camera_watch()` (a loop that looks at every camera each interval and alerts on changes).

## Privacy, in plain words

- Nymrax stores only text descriptions of what it saw, in `cameras.db` in your data folder. It
  does not save the pictures. Descriptions older than `history_days` are deleted.
- The picture itself is sent to whichever vision model you choose. With a local model (Ollama),
  pictures never leave your computer. With a cloud provider (Anthropic, OpenAI, Gemini ...), each
  picture is uploaded to that company. If the camera sees inside your home, prefer a local model.
- Camera passwords stay in `.env`, never in `config.yaml`, and are hidden in error messages.

## What you need

1. `pip install "nymrax[vision]"` (installs OpenCV, used for webcams and RTSP).
2. A vision model. Easiest and private: install [Ollama](https://ollama.com), then
   `ollama pull moondream` (small and fast) or `ollama pull llava` (better descriptions, slower).
   Or leave the vision settings empty to use your main model if it can read images.
3. Your cameras.

## Finding your camera's address

- **Webcam**: use its number. `0` is usually the built-in one; try `1`, `2` if it is wrong.
- **RTSP (most IP cameras)**: look in the camera's app or web page for "RTSP". The address looks
  like `rtsp://user:password@192.168.1.50:554/stream1`. The path (`stream1`) differs by brand;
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
        source: "rtsp://admin:${CAM1_PASSWORD}@192.168.1.50:554/stream1"
      - name: desk
        source: 0
      - name: garage
        source: "http://192.168.1.60/snapshot.jpg"
    vision_provider: ollama     # leave empty to use your main model
    vision_model: moondream     # or llava
    interval_seconds: 300
    history_days: 14
    alert_on_change: true
```

## .env

```
CAM1_PASSWORD=your-camera-password
```

Any `${NAME}` in a source is replaced with that value from `.env`.

## Test it

- In demo mode (`NYMRAX_DEMO=1`) you get two pretend cameras and no network use.
- For real: ask Nymrax "check the cameras". Or in Python:
  `from nymrax.integrations import cameras; print(cameras.look("front door"))`.
- Start the watcher: `python -c "from nymrax.integrations import cameras; cameras.run_camera_watch()"`.
  When something changes you get an alert through Nymrax's notification channel if one is set up,
  otherwise it is written to the log.

## Common problems

- **"OpenCV is not installed"**: run `pip install "nymrax[vision]"`.
- **"did not open"**: wrong address or password, RTSP not enabled on the camera, or a different
  network. Test the same address in VLC.
- **Black first picture from a webcam**: handled by a short warm-up; if it persists try another number.
- **Slow descriptions on a laptop**: use `moondream`, or raise `interval_seconds`.
- **Too many change alerts**: lighting changes can fool a small model. Raise `interval_seconds`
  or set `alert_on_change: false` and use `camera_digest` instead.
