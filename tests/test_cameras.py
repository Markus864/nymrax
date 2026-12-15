import threading
import time

import pytest

from nymrax import config, tools


@pytest.fixture()
def cams(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    config.load(reload=True)
    from nymrax.integrations import cameras
    cameras._WATCHERS.clear()
    yield cameras
    for w in list(cameras._WATCHERS.values()):
        w.stop()
    cameras._WATCHERS.clear()


# ------------------------------------------------------------------ basics

def test_integration_fields(cams):
    i = cams.INTEGRATION
    assert i.name == "cameras" and i.pip_extra == "vision"
    assert i.settings["enabled"] is False and i.settings["interval_seconds"] == 300
    assert i.settings["history_days"] == 14 and i.settings["alert_on_change"] is True
    assert i.settings["listener_enabled"] is False
    assert "vision_model_fast" in i.settings and "watch_diff_threshold" in i.settings
    assert i.docs == "integrations/cameras.md"


def test_tools_registered_and_not_gated(cams):
    for name in ("look", "camera_history", "camera_digest", "watch_camera", "stop_watching_camera",
                 "camera_watches", "camera_listening"):
        t = tools.get(name)
        assert t is not None and not t.outward
    assert tools.get("watch_camera").writes and tools.get("camera_listening").model_callable is False
    assert tools.get("look").model_callable


def test_demo_look_and_history(cams):
    out = cams.look()
    assert "front door" in out and "living room" in out
    assert "front door" in cams.look("front door")
    hist = cams.camera_history("front door", 1)
    assert "front door" in hist
    assert "digest" in cams.camera_digest(24).lower()
    assert cams.snapshot("front door")[:2] == b"\xff\xd8"


def test_env_expansion_and_redaction(cams, monkeypatch):
    monkeypatch.setenv("CAM1_PASSWORD", "s3cret")
    url = cams.expand_env("rtsp://admin:${CAM1_PASSWORD}@192.0.2.5/stream")
    assert url == "rtsp://admin:s3cret@192.0.2.5/stream"
    assert "s3cret" not in cams.redact(url)


def test_prune_and_unknown_camera(cams):
    cams.record("front door", "old", ts=time.time() - 60 * 86400)
    cams.record("front door", "new")
    texts = [r["description"] for r in cams.history("front door", hours=24 * 90)]
    assert texts == ["new"]
    with pytest.raises(ValueError):
        cams.snapshot("nope")


def test_change_detection_and_watch(cams, monkeypatch):
    assert not cams.significant_change("A quiet porch.", "A quiet porch.")
    assert cams.significant_change("A quiet porch with a bike.", "A delivery driver walks up carrying boxes.")
    sent = []
    monkeypatch.setattr(cams, "_alert", lambda *a: sent.append(a[0]))
    last = {"front door": "Somebody is standing at a totally different spot with a red car."}
    alerts = cams.watch_once(last)
    assert alerts and sent and "front door" in sent[0]
    cams.run_camera_watch(max_cycles=2, sleep=lambda s: None)


def test_health_demo(cams):
    ok, _ = cams.health()
    assert ok


# ------------------------------------------------------------------ strict arguments (review findings)

def test_camera_must_be_a_configured_name(cams):
    evil = {"name": "x", "source": "rtsp://192.0.2.99/live"}
    for bad in (evil, ["front door"], 0, 3.5, True):
        with pytest.raises(ValueError, match="camera must be text"):
            cams._find(bad)
        with pytest.raises(ValueError):
            cams.snapshot(bad)
        with pytest.raises(ValueError):
            cams.describe(bad)
    # URLs, paths and webcam numbers as text are just unknown names, never opened
    for bad in ("rtsp://192.0.2.99/live", "http://192.0.2.1/x.jpg", "../../etc/passwd", "0"):
        with pytest.raises(ValueError, match="unknown camera"):
            cams._find(bad)


def test_unknown_camera_error_lists_known(cams):
    with pytest.raises(ValueError) as e:
        cams._find("garage")
    assert "unknown camera 'garage'" in str(e.value) and "front door" in str(e.value)
    with pytest.raises(ValueError, match="which camera"):
        cams._find("")                       # two cameras: must say which
    with pytest.raises(ValueError, match="unknown camera"):
        cams.look("garage")
    with pytest.raises(ValueError):
        cams.camera_history("garage")
    with pytest.raises(ValueError):
        cams.start_watch("garage", 5)
    with pytest.raises(ValueError):
        cams.stop_watch("garage")


def test_partial_names_must_be_unique(cams):
    assert cams._find("front")["name"] == "front door"
    assert cams._find("check the living room please")["name"] == "living room"
    with pytest.raises(ValueError):
        cams._find("ro")                     # too short to guess from


def test_tool_arguments_are_validated(cams):
    with pytest.raises(ValueError):
        tools.call("look", {"camera": {"source": "rtsp://192.0.2.9/x"}})
    with pytest.raises(ValueError):
        tools.call("look", {"camera": "front door", "source": "0"})        # extra field
    for hours in (-1, 0, float("nan"), float("inf"), 10 ** 7, "soon", [1], None):
        with pytest.raises(ValueError):
            tools.call("camera_history", {"camera": "front door", "hours": hours})
    for minutes in (0, -5, 99999, 2.5, "x", [10], None):
        with pytest.raises(ValueError):
            tools.call("watch_camera", {"camera": "front door", "minutes": minutes})
    # the schema layer lets True through as 1; the functions themselves refuse booleans
    with pytest.raises(ValueError):
        cams.history("front door", hours=True)
    with pytest.raises(ValueError):
        cams.start_watch("front door", minutes=True)
    with pytest.raises(ValueError):
        tools.call("watch_camera", {"camera": "front door", "minutes": 5, "focus": "x" * 500})
    with pytest.raises(ValueError):
        tools.call("watch_camera", {"camera": "front door", "minutes": 5, "focus": "a\x00b"})
    with pytest.raises(ValueError):
        tools.call("watch_camera", {})                                      # camera is required
    assert not cams._WATCHERS                                               # nothing started
    with pytest.raises(ValueError):
        tools.call("camera_listening", {"action": "delete"})
    with pytest.raises(ValueError):
        cams.history("front door", hours=24, limit=10 ** 9)


def test_text_trigger_args(cams):
    t, args = tools.match("watch the living room for 10 minutes")
    assert t.name == "watch_camera" and args == {"camera": "living room", "minutes": 10}
    t, args = tools.match("watch the front door camera for 2 hours")
    assert args == {"camera": "front door", "minutes": 120}
    t, _ = tools.match("stop watching the front door")
    assert t.name == "stop_watching_camera"


# ------------------------------------------------------------------ vision model keys

def test_fast_and_rich_model_keys(cams):
    cfg = config.load().raw.setdefault("integrations", {}).setdefault("cameras", {})
    cfg.update({"vision_provider": "ollama", "vision_model": "llava"})
    assert cams._vision_kwargs() == {"provider": "ollama", "model": "llava"}
    assert cams._vision_kwargs(fast=True) == {"provider": "ollama", "model": "llava"}   # falls back
    cfg["vision_model_fast"] = "moondream"
    assert cams._vision_kwargs(fast=True) == {"provider": "ollama", "model": "moondream"}
    assert cams._vision_kwargs() == {"provider": "ollama", "model": "llava"}
    cfg["vision_provider_fast"] = "anthropic"          # a different provider never inherits "moondream"
    cfg["vision_model_fast"] = ""
    kw = cams._vision_kwargs(fast=True)
    assert kw["provider"] == "anthropic" and kw.get("model") != "llava"


# ------------------------------------------------------------------ change gate and timed watcher

def _frame(level=100, block=None):
    import numpy as np
    f = np.full((90, 160), level, dtype="int16")
    if block:
        f[10:60, 20:100] = block
    return f


def test_pixel_diff_and_gate(cams):
    a, b = _frame(100), _frame(100)
    assert cams.pixel_diff(a, b) == 0.0
    assert cams.pixel_diff(a, _frame(104)) == pytest.approx(4.0)
    assert cams.pixel_diff(a, _frame(100, block=250)) > 8.0
    assert cams.pixel_diff(a, None) == 255.0
    assert cams.pixel_diff(a, a[:10]) == 255.0
    pil = pytest.importorskip("PIL.Image")
    import io
    buf = io.BytesIO()
    pil.new("RGB", (320, 240), (200, 10, 10)).save(buf, "JPEG")
    g = cams.gate_frame(buf.getvalue())
    assert g is not None and g.shape == (90, 160)
    assert cams.gate_frame(b"not a picture") is None


def _run_watcher(cams, frames, descs, **kw):
    """Run a Watcher to the end on a fake clock. frames: one gate frame per tick."""
    clock = [1000.0]
    seen = {"describe": 0, "alerts": []}
    it = iter(frames)

    def grab():
        return b"\xff\xd8JPEG", next(it)

    def describe(jpeg, prompt):
        seen["describe"] += 1
        seen.setdefault("prompts", []).append(prompt)
        return descs[seen["describe"] - 1]

    def wait(s):
        clock[0] += s
        return False

    w = cams.Watcher({"name": "front door", "source": "demo"}, kw.pop("minutes", 3), kw.pop("focus", ""),
                     sample_seconds=30, threshold=8.0, max_alerts=kw.pop("max_alerts", 20),
                     cooldown=kw.pop("cooldown", 0), grab=grab, describe_fn=describe,
                     alert_fn=lambda text, jpeg: seen["alerts"].append((text, jpeg)),
                     clock=lambda: clock[0], wait=wait)
    w.run()
    return w, seen


def test_watcher_pixel_gate_skips_model_calls(cams):
    still, moved = _frame(100), _frame(100, block=250)
    frames = [still, still, still, moved, moved, moved]      # 6 ticks over 3 min
    descs = ["A quiet porch with a doormat.", "A delivery driver walks up carrying boxes to the door."]
    w, seen = _run_watcher(cams, frames, descs)
    assert w.ticks == 6 and w.described == 2 and w.skipped == 4
    assert seen["describe"] == 2                              # the model never saw the quiet ticks
    texts = [t for t, _ in seen["alerts"]]
    assert texts[0].startswith("Watching 'front door'") and "doormat" in texts[0]
    assert "delivery driver" in texts[1] and seen["alerts"][1][1] == b"\xff\xd8JPEG"   # photo attached
    assert "Stopped watching" in texts[2] and seen["alerts"][2][1] is None
    assert w.alerts == 1
    rows = cams.history("front door", hours=1)
    assert len(rows) == 2 and rows[0]["changed"] and not rows[1]["changed"]


def test_watcher_ignores_same_scene_and_respects_cooldown_and_cap(cams):
    still, moved, moved2 = _frame(100), _frame(100, block=250), _frame(100, block=10)
    same = "A quiet porch with a doormat."
    # pixels moved but the model says the same thing: no alert
    w, seen = _run_watcher(cams, [still, moved, still, moved], [same] * 4, minutes=2)
    assert w.alerts == 0 and w.described == 4
    # two real changes inside the cooldown: only the first alerts
    descs = ["A quiet porch.", "A dog runs across the lawn chasing a red ball.",
             "Two people are carrying a sofa up the steps."]
    w, seen = _run_watcher(cams, [still, moved, moved2], descs, minutes=2, cooldown=300)
    assert w.alerts == 1
    # alert cap stops the watch early
    w, seen = _run_watcher(cams, [still, moved, moved2, still, moved],
                           ["A quiet porch.", "A dog runs across the lawn.", "Two people carry a sofa.",
                            "An empty street at night.", "A fire truck drives past the house."],
                           minutes=10, max_alerts=2)
    assert w.alerts == 2 and w.stopped_reason == "alert limit reached"
    assert "alert limit" in seen["alerts"][-1][0]


def test_watcher_focus_prompt_and_errors(cams):
    still = _frame(100)
    w, seen = _run_watcher(cams, [still], ["A quiet porch."], minutes=0.4, focus="a dog")
    assert "a dog" in seen["prompts"][0]
    # repeated failures stop the watch instead of looping forever
    clock = [0.0]
    alerts = []

    def boom():
        raise RuntimeError("camera offline rtsp://admin:pw@192.0.2.5/x")

    w = cams.Watcher({"name": "front door", "source": "demo"}, 60, sample_seconds=30, grab=boom,
                     alert_fn=lambda t, j: alerts.append(t), clock=lambda: clock[0],
                     wait=lambda s: clock.__setitem__(0, clock[0] + s) or False)
    w.run()
    assert w.stopped_reason == "repeated errors" and w.ticks == 0 and "pw" not in alerts[-1]


def test_start_stop_watch_tools(cams, monkeypatch):
    sent = []
    monkeypatch.setattr(cams, "_alert", lambda *a: sent.append(a[0]))
    out = cams.watch_camera("front door", 5, "a package")
    assert "Watching 'front door' for 5 min" in out and "a package" in out
    w = cams._WATCHERS["front door"]
    assert "front door" in cams.camera_watches()
    # a second watch on the same camera replaces the first
    cams.watch_camera("front door", 6)
    assert not w.thread.is_alive() or w.stop_evt.is_set()
    assert cams.stop_watching_camera("front door") == "Stopped watching: front door"
    assert cams.stop_watching_camera() == "No camera watch was running."
    # concurrency limit
    config.load().raw.setdefault("integrations", {}).setdefault("cameras", {})["watch_max_concurrent"] = 1
    cams.watch_camera("front door", 5)
    with pytest.raises(ValueError, match="already running"):
        cams.watch_camera("living room", 5)
    # the minutes cap comes from config
    cams.stop_watch()
    config.load().raw["integrations"]["cameras"]["watch_max_minutes"] = 15
    with pytest.raises(ValueError):
        cams.watch_camera("front door", 30)
    deadline = time.time() + 5
    while any(t.name.startswith("camera-watch") for t in threading.enumerate()) and time.time() < deadline:
        time.sleep(0.05)


# ------------------------------------------------------------------ alerts carry the photo

def test_alert_sends_photo_else_text(cams, monkeypatch):
    from nymrax import notify
    texts, photos = [], []
    monkeypatch.setattr(notify, "notify", lambda text, level="info": texts.append(text))
    monkeypatch.setattr(cams, "_send_photo", lambda text, jpeg: photos.append((text, jpeg)) or True)
    cams._alert("a dog", b"JPEG")
    assert photos == [("a dog", b"JPEG")] and not texts
    monkeypatch.setattr(cams, "_send_photo", lambda text, jpeg: False)
    cams._alert("a cat", b"JPEG")
    assert texts == ["a cat"]
    cams._alert("no picture")
    assert texts[-1] == "no picture"
    config.load().raw.setdefault("integrations", {}).setdefault("cameras", {})["alert_photo"] = False
    monkeypatch.setattr(cams, "_send_photo", lambda text, jpeg: photos.append(1) or True)
    cams._alert("opted out", b"JPEG")
    assert texts[-1] == "opted out" and len(photos) == 1


def test_send_photo_uploads_to_slack(cams, monkeypatch):
    class Stub:
        demo = False

        def integration_enabled(self, name):
            return name == "slack"

        def integration(self, name):
            return {"notify_channel": "cam-alerts"}

    calls = {}

    class Client:
        def conversations_list(self, **kw):
            calls["list"] = kw
            return {"channels": [{"name": "cam-alerts", "id": "C0123456789"}]}

        def files_upload_v2(self, **kw):
            calls["upload"] = kw
            return {"ok": True}

    from nymrax.integrations import slack
    monkeypatch.setattr(slack, "_client", lambda token="": Client())
    monkeypatch.setattr(cams.config, "load", lambda reload=False: Stub())
    cams._CHANNEL_IDS.clear()
    assert cams._send_photo("A dog at the door", b"JPEG") is True
    assert calls["upload"]["channel"] == "C0123456789" and calls["upload"]["content"] == b"JPEG"
    assert calls["upload"]["initial_comment"] == "A dog at the door"

    class Broken(Client):
        def files_upload_v2(self, **kw):
            raise RuntimeError("missing_scope")

    monkeypatch.setattr(slack, "_client", lambda token="": Broken())
    assert cams._send_photo("x", b"J") is False          # falls back to text in _alert
