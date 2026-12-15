import sys
import threading
import types
from datetime import datetime, timedelta

import numpy as np
import pytest

from nymrax import config, tools

SR = 16000


@pytest.fixture()
def lis(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    config.load(reload=True)
    from nymrax.integrations import camera_listener
    camera_listener.reset_state_cache()
    camera_listener._MUTE_UNTIL = 0.0
    yield camera_listener
    camera_listener.reset_state_cache()


def tone(freq, seconds, amp=9000):
    t = np.arange(int(SR * seconds)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.int16)


def silence(seconds):
    return np.zeros(int(SR * seconds), dtype=np.int16)


def beeps(freq, n, on=0.5, off=0.5, lead=0.5):
    parts = [silence(lead)]
    for _ in range(n):
        parts += [tone(freq, on), silence(off)]
    return np.concatenate(parts)


def run_audio(lis, samples, settings=None):
    events = {"alarm": 0, "speech": []}
    ap = lis.AudioProcessor(settings or lis.ListenerSettings(), lambda: events.__setitem__("alarm", events["alarm"] + 1),
                            events["speech"].append)
    raw = samples.tobytes()
    for i in range(0, len(raw), 1000):          # odd chunk sizes: the buffer must cope
        ap.feed_bytes(raw[i:i + 1000])
    return events


# ------------------------------------------------------------------ alarm tone

def test_band_ratio(lis):
    f = lambda hz: tone(hz, 0.02)[:320].astype(np.float32)
    assert lis.band_ratio(f(3200)) > 0.9
    assert lis.band_ratio(f(1000)) < 0.1
    assert lis.band_ratio(f(3200), lo=1500, hi=2000) < 0.1      # the band is configurable


def test_three_beeps_trigger_the_alarm(lis):
    assert run_audio(lis, beeps(3200, 3))["alarm"] == 1
    assert run_audio(lis, beeps(3200, 6))["alarm"] == 2          # a second group of three


def test_alarm_needs_three_beeps_in_time_in_band_and_long_enough(lis):
    assert run_audio(lis, beeps(3200, 2))["alarm"] == 0                     # only two beeps
    assert run_audio(lis, beeps(1000, 3))["alarm"] == 0                     # wrong pitch
    assert run_audio(lis, beeps(3200, 3, on=0.5, off=4.5))["alarm"] == 0    # spread over > 8 s
    assert run_audio(lis, beeps(3200, 3, on=0.1, off=0.4))["alarm"] == 0    # clicks, not beeps
    quiet = beeps(3200, 3, on=0.5, off=0.5).astype(np.float32) * 0.01       # too quiet to be an alarm
    assert run_audio(lis, quiet.astype(np.int16))["alarm"] == 0


def test_alarm_detection_can_be_off_and_band_configured(lis):
    s = lis.ListenerSettings(alarm_detection=False)
    assert run_audio(lis, beeps(3200, 3), s)["alarm"] == 0
    s = lis.ListenerSettings(band_hz=(1900.0, 2300.0))
    assert run_audio(lis, beeps(2100, 3), s)["alarm"] == 1
    assert run_audio(lis, beeps(3200, 3), s)["alarm"] == 0


# ------------------------------------------------------------------ speech cut-out

def test_utterance_is_cut_out_of_silence(lis):
    rng = np.random.default_rng(1)
    speech = (rng.uniform(-1, 1, int(SR * 1.5)) * 4000).astype(np.int16)
    ev = run_audio(lis, np.concatenate([silence(1.0), speech, silence(1.5), speech, silence(1.5)]))
    assert len(ev["speech"]) == 2
    assert ev["speech"][0].dtype == np.float32 and 1.4 < len(ev["speech"][0]) / SR < 2.8
    assert abs(float(np.abs(ev["speech"][0]).max()) - 4000 / 32768) < 0.02
    assert run_audio(lis, silence(10))["speech"] == []
    assert run_audio(lis, (np.random.default_rng(2).uniform(-1, 1, SR // 10) * 4000).astype(np.int16))["speech"] == []


# ------------------------------------------------------------------ distress phrases

def test_distress_phrases(lis):
    ph = ["help me", "call 911", "there's a fire", "get out"]
    assert lis.match_distress("Somebody... HELP ME please", ph) == "help me"
    assert lis.match_distress("quick, call 911!", ph) == "call 911"
    assert lis.match_distress("there’s a fire in the kitchen", ph)      # curly apostrophe
    assert lis.match_distress("I can help meet you there", ph) is None         # whole words only
    assert lis.match_distress("the weather is nice", ph) is None
    assert lis.match_distress("help me", []) is None
    assert lis.match_distress("axb", ["a.b"]) is None                          # phrases are text, not regex
    assert lis.match_distress("say a.b now", ["a.b"]) == "a.b"
    assert lis.compile_phrases(["(((", "[", "  "]) is not None                 # nothing explodes


def test_settings_from_config(lis):
    cfg = config.load().raw.setdefault("integrations", {}).setdefault("cameras", {})
    cfg.update({"listener_distress_phrases": ["fire!", 5, None, "x" * 200, "help"],
                "listener_alarm_band_hz": "bad", "listener_alarm_beeps": 50,
                "listener_cameras": ["kitchen", {"a": 1}]})
    s = lis.ListenerSettings.from_config()
    assert s.distress_phrases == ["fire!", "help"] and s.band_hz == (2900.0, 3700.0)
    assert s.beeps == 10 and s.cameras == ["kitchen"]


# ------------------------------------------------------------------ the listener logic

def make(lis, **kw):
    notes, jpegs = [], []
    s = lis.ListenerSettings(distress_phrases=["help me", "call 911"], **kw)
    cl = lis.CameraListener(s, transcribe=kw.get("transcribe") and None,
                            grab=lambda name: b"\xff\xd8FRAME",
                            describe=lambda name, jpeg: "A person on the kitchen floor.",
                            notify=lambda text, jpeg: notes.append((text, jpeg)),
                            clock=lambda: 0.0)
    cl._async = lambda fn, *a: fn(*a)                     # run alert threads inline
    return cl, notes


def read_log(lis):
    from nymrax.memory import vault
    return vault.read(f"{lis.LOG_DIR}/{datetime.now():%Y-%m-%d}.md")


def test_text_is_logged_and_distress_alerts_with_a_photo(lis):
    cl, notes = make(lis)
    assert cl.handle_text("kitchen", "what a lovely day") == "logged"
    assert cl.handle_text("kitchen", "thank you for watching") == "ignored"
    assert cl.handle_text("kitchen", "   ") == "ignored"
    assert not notes
    assert cl.handle_text("kitchen", "Help me, I fell") == "distress"
    assert len(notes) == 1
    text, jpeg = notes[0]
    assert "kitchen" in text and "Help me" in text and "A person on the kitchen floor." in text
    assert jpeg == b"\xff\xd8FRAME"                       # the alert carries the picture
    log = read_log(lis)
    assert "what a lovely day" in log and "ALERT" in log and "Text only" in log
    # same alert again inside the cooldown: logged, not re-sent
    assert cl.handle_text("kitchen", "help me") == "distress"
    assert len(notes) == 1


def test_alarm_alert_and_cooldown_per_camera(lis):
    cl, notes = make(lis)
    cl.on_alarm("kitchen")
    cl.on_alarm("kitchen")
    cl.on_alarm("hall")
    assert [("smoke or CO alarm" in n[0]) for n in notes] == [True, True] and len(notes) == 2
    assert "kitchen" in notes[0][0] and "hall" in notes[1][0]


def test_alert_still_goes_out_when_the_camera_fails(lis):
    notes = []
    cl = lis.CameraListener(lis.ListenerSettings(), grab=lambda n: (_ for _ in ()).throw(RuntimeError("down")),
                            notify=lambda t, j: notes.append((t, j)))
    assert cl.raise_alert("kitchen", "alarm", "beeping")
    assert notes and notes[0][1] is None and "beeping" in notes[0][0]


def test_pause_and_resume_by_voice_and_tool(lis):
    cl, notes = make(lis)
    assert cl.handle_text("kitchen", "Stop listening") == "paused"
    assert lis.is_paused() and "paused" in notes[-1][0]
    n = len(notes)
    assert cl.handle_text("kitchen", "private talk help me") == "paused"      # not logged, no alert
    assert len(notes) == n and "private talk" not in read_log(lis)
    assert cl.handle_text("kitchen", "start listening") == "resumed"
    assert not lis.is_paused()
    assert cl.handle_text("kitchen", "we should stop listening to that podcast and go to the shop now") == "logged"
    # the saved flag survives a restart
    lis.set_paused(True)
    lis.reset_state_cache()
    assert lis.is_paused()
    from nymrax.integrations import cameras
    assert "resumed" not in cameras.camera_listening("status") and "paused" in cameras.camera_listening("status")
    assert "listening" in cameras.camera_listening("resume") and not lis.is_paused()
    assert lis.is_paused() is False
    with pytest.raises(ValueError):
        tools.call("camera_listening", {"action": "erase"})


def test_assistant_voice_is_ignored(lis, monkeypatch):
    assert not lis.assistant_speaking()
    lis.mute_for(30)
    assert lis.assistant_speaking()
    lis._MUTE_UNTIL = 0.0
    voice = types.SimpleNamespace(SPEAKING=threading.Event())
    monkeypatch.setitem(sys.modules, "nymrax.integrations.voice", voice)
    assert not lis.assistant_speaking()
    voice.SPEAKING.set()
    assert lis.assistant_speaking()


def test_process_audio_transcribes_and_survives_errors(lis):
    cl, notes = make(lis)
    cl._transcribe = lambda audio: "call 911 now"
    assert cl.process_audio("kitchen", np.zeros(100, dtype=np.float32)) == "distress"
    cl._transcribe = lambda audio: ""
    assert cl.process_audio("kitchen", np.zeros(100, dtype=np.float32)) == "silence"

    def boom(audio):
        raise RuntimeError("model missing")

    cl._transcribe = boom
    assert cl.process_audio("kitchen", np.zeros(100, dtype=np.float32)) == "error"


def test_only_text_is_ever_written(lis, tmp_path):
    cl, _ = make(lis)
    cl._transcribe = lambda audio: "good morning kitchen"
    cl.process_audio("kitchen", np.ones(16000, dtype=np.float32))
    cl.handle_text("kitchen", "help me")
    suffixes = {p.suffix for p in tmp_path.rglob("*") if p.is_file()}
    assert not suffixes & {".wav", ".mp3", ".jpg", ".jpeg", ".png", ".flac", ".raw", ".pcm"}


def test_prune_logs(lis):
    from nymrax.memory import vault
    old = (datetime.now() - timedelta(days=40)).strftime("%Y-%m-%d")
    new = datetime.now().strftime("%Y-%m-%d")
    vault.write(f"{lis.LOG_DIR}/{old}.md", "old\n")
    vault.write(f"{lis.LOG_DIR}/{new}.md", "new\n")
    vault.write(f"{lis.LOG_DIR}/notes.md", "keep\n")
    assert lis.prune_logs(30) == 1
    assert not (vault.root() / lis.LOG_DIR / f"{old}.md").exists()
    assert (vault.root() / lis.LOG_DIR / f"{new}.md").exists() and (vault.root() / lis.LOG_DIR / "notes.md").exists()


# ------------------------------------------------------------------ targets, demo and health

def test_targets_only_from_config_and_only_rtsp(lis, monkeypatch):
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    monkeypatch.setenv("CAM1_PASSWORD", "pw")
    config.load(reload=True)
    cfg = config.load().raw.setdefault("integrations", {}).setdefault("cameras", {})
    cfg["cameras"] = [{"name": "kitchen", "source": "rtsp://admin:${CAM1_PASSWORD}@192.0.2.10/s1"},
                      {"name": "desk", "source": 0},
                      {"name": "porch", "source": "rtsp://192.0.2.11/s2"}]
    cl = lis.CameraListener(lis.ListenerSettings())
    assert cl.targets() == [("kitchen", "rtsp://admin:pw@192.0.2.10/s1"), ("porch", "rtsp://192.0.2.11/s2")]
    cl = lis.CameraListener(lis.ListenerSettings(cameras=["porch"]))
    assert [n for n, _ in cl.targets()] == ["porch"]
    cl = lis.CameraListener(lis.ListenerSettings(cameras=["garage"]))
    with pytest.raises(ValueError, match="unknown camera"):
        cl.targets()


def test_start_refuses_demo_and_missing_cameras(lis, monkeypatch):
    with pytest.raises(RuntimeError, match="demo"):
        lis.CameraListener(lis.ListenerSettings()).start()
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    config.load(reload=True)
    with pytest.raises(RuntimeError, match="no RTSP cameras"):
        lis.CameraListener(lis.ListenerSettings()).start()


def test_health_reports_what_is_missing(lis, monkeypatch):
    monkeypatch.setattr(lis.shutil, "which", lambda name: None)
    ok, why = lis.health()
    assert not ok and "ffmpeg" in why
    monkeypatch.setattr(lis.shutil, "which", lambda name: "/usr/bin/ffmpeg")
    ok, why = lis.health()
    assert ok or "faster-whisper" in why
    from nymrax.integrations import cameras
    config.load().raw.setdefault("integrations", {}).setdefault("cameras", {})["listener_enabled"] = True
    monkeypatch.setattr(lis.shutil, "which", lambda name: None)
    assert cameras.health()[0] is False
