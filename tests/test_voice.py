import re
import sys
import types
import wave

import pytest
import yaml

from nymrax import config, tools
from nymrax.integrations import voice


@pytest.fixture(autouse=True)
def demo(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    config.load(reload=True)
    voice._WHISPER_MODELS.clear()
    voice.GATE._quiet_until = 0.0     # the shared speaking mutex must start every test open
    yield tmp_path


def _live(tmp_path, monkeypatch, **voice_settings):
    """Leave demo mode and write voice settings (no audio hardware is touched by these tests)."""
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    (tmp_path / "config.yaml").write_text(yaml.safe_dump({"integrations": {"voice": voice_settings}}), encoding="utf-8")
    config.load(reload=True)


# --------------------------------------------------------------------------- basics
def test_integration_fields():
    i = voice.INTEGRATION
    assert i.name == "voice" and i.pip_extra == "voice" and i.docs == "integrations/voice.md"
    s = i.settings
    assert s["enabled"] is False and s["stt_engine"] == "faster-whisper"
    assert s["stt_model"] == "small.en" and s["wake_model"] == "tiny.en"
    assert s["tts_engine"] in {"auto", "elevenlabs", "kokoro", "system"}
    assert s["wake_word"] == "hey nymrax" and s["elevenlabs_voice_id"] == ""
    assert s["clap_wake"] is False and s["conversation_idle_secs"] == 30 and s["conversation_max_empty_turns"] == 2
    assert [x.env for x in i.secrets] == ["ELEVENLABS_API_KEY"] and i.secrets[0].optional


def test_transcribe_demo():
    assert "demo" in voice.transcribe("nothing.wav")


def test_speak_demo_writes_wav(tmp_path):
    out = voice.speak("Hello there", str(tmp_path / "x.wav"))
    with wave.open(out) as w:
        assert w.getnframes() > 0


def test_tools_registered_and_local():
    t = tools.get("say_out_loud")
    assert t is not None and not t.outward
    assert tools.get("transcribe_audio") is not None and not tools.get("transcribe_audio").outward
    assert "demo" in tools.get("transcribe_audio").func("a.wav")
    assert "Spoke" in tools.get("say_out_loud").func("hi")


def test_trigger_does_not_steal_normal_text():
    assert tools.match("what is the weather") is None or tools.match("what is the weather")[0].name != "say_out_loud"
    m = tools.match("say out loud: dinner is ready")
    assert m and m[0].name == "say_out_loud" and m[1]["text"] == "dinner is ready"


def test_answer_text():
    assert voice._answer_text({"answer": "yes"}) == "yes"
    assert voice._answer_text("ok") == "ok"
    assert voice._answer_text(None) == ""


def test_kill_switch_and_loop_demo():
    assert voice.kill_switch_path() == config.load().data_dir / "voice.off"
    assert not voice.kill_switch_on()
    voice.kill_switch_path().write_text("stop")
    assert voice.kill_switch_on()
    assert voice.run_voice_loop() == 0


def test_health_returns_tuple():
    ok, detail = voice.health()
    assert isinstance(ok, bool) and re.search("stt", detail)


def test_model_size_follows_language(monkeypatch, tmp_path):
    assert voice._resolve_model_size("small.en") == "small.en"
    _live(tmp_path, monkeypatch, stt_language="de")
    assert voice._resolve_model_size("small.en") == "small"
    assert voice._resolve_model_size("large-v3") == "large-v3"


# --------------------------------------------------------------------------- wake word
def test_wake_word():
    f = voice.strip_wake_word
    assert f("Hey Nymrax, what time is it?", "hey nymrax") == "what time is it"
    assert f("hey nimrax", "hey nymrax") == ""
    assert f("um hey nymrax open the door", "hey nymrax") == "open the door"
    assert f("hello there", "hey nymrax") is None
    assert f("nymrax is nice", "hey nymrax") is None
    assert f("hay nymracks do it", "hey nymrax", ["hay nymracks"]) == "do it"


def test_contains_wake_word_anywhere_and_custom_word():
    c = voice.contains_wake_word
    assert c("so I was saying hey nymrax", "hey nymrax")
    assert c("ok computer lights on", "ok computer")          # any configured wake word works
    assert c("hey jarvis", "hey nymrax", ["hey jarvis"])
    assert not c("the weather is nice today", "hey nymrax")
    assert not c("", "hey nymrax")


def test_vad():
    d = voice.UtteranceDetector(threshold=0.01, silence_chunks=3, max_chunks=50)
    assert not d.feed(0.0) and not d.started
    assert not d.feed(0.5) and d.started
    assert not d.feed(0.0) and not d.feed(0.0)
    assert d.feed(0.0)


def test_clap_detector():
    c = voice.ClapDetector(threshold=15000, min_gap=0.15, max_gap=0.8, cooldown=2.0)
    assert not c.feed(20000, 10.0)
    assert not c.feed(100, 10.2)                 # quiet: ignored
    assert c.feed(20000, 10.4)                   # second clap 0.4 s later
    assert not c.feed(20000, 10.6) and not c.feed(20000, 10.9)   # cooldown
    c2 = voice.ClapDetector()
    assert not c2.feed(20000, 1.0) and not c2.feed(20000, 3.0)   # too far apart
    c3 = voice.ClapDetector()
    assert not c3.feed(20000, 1.0) and not c3.feed(20000, 1.08)  # one clap spanning two chunks is not two


# --------------------------------------------------------------------------- scrubber
def test_clean_for_speech():
    assert voice.clean_for_speech("**Hi** https://x.io/a") == "Hi a link"


def test_scrub_markdown_code_urls_emoji():
    raw = ("# Plan\n- **Buy** milk \U0001F680\n- see [the docs](https://x.io/d) or https://y.io/z\n"
           "```python\nprint('x')\n```\nUse `snake_case` names.")
    out = voice.scrub_reply(raw, "voice")
    assert out == "Plan Buy milk see the docs or a link Use snake case names."
    assert voice.scrub_reply("```\nls -la\n```") == "The code is on your screen."


def test_scrub_computer_speak_replaces_reply():
    assert voice.scrub_reply("Type 'status' to check the server.", fallback="Say again?") == "Say again?"
    assert voice.scrub_reply("Done. Feel free to ask anything!", fallback="Say again?") == "Say again?"
    assert voice.scrub_reply("The kettle is on.", fallback="x") == "The kettle is on."
    assert voice.scrub_reply("Type 'status'.") == voice.INTEGRATION.settings["empty_reply_phrase"]
    assert voice.scrub_reply("my secret phrase here", extra_phrases=["secret phrase"], fallback="no") == "no"


def test_scrub_channels():
    raw = "**Hi** see https://x.io \U0001F600"
    assert voice.scrub_reply(raw, "subtitle") == "Hi see https://x.io"
    assert voice.scrub_reply(raw, "text") == raw
    voice.register_channel("plain", urls=False, emoji=False)
    try:
        assert voice.scrub_reply(raw, "plain") == "Hi see https://x.io \U0001F600"
    finally:
        voice.CHANNEL_RULES.pop("plain")
    with pytest.raises(ValueError):
        voice.register_channel("bad", nope=True)


# --------------------------------------------------------------------------- half duplex
def test_half_duplex():
    now = [100.0]
    g = voice.HalfDuplex(clock=lambda: now[0])
    assert g.should_listen()
    with g.speaking(tail_secs=0.5):
        assert g.is_speaking() and not g.should_listen()
    assert not g.is_speaking() and not g.should_listen()    # echo tail
    now[0] += 0.6
    assert g.should_listen() and g.wait_idle(0.1)


# --------------------------------------------------------------------------- tts chain
def _engines(monkeypatch, tmp_path, behaviour):
    calls = []

    def make(name):
        def run(text, out, live=False):
            calls.append(name)
            outcome = behaviour[name]
            if isinstance(outcome, Exception):
                raise outcome
            return voice._silent_wav(out), outcome
        return run

    for n in ("elevenlabs", "kokoro", "system"):
        monkeypatch.setitem(voice._ENGINES, n, make(n))
    monkeypatch.setattr(voice, "play", lambda p: calls.append("play") or True)
    return calls


def test_tts_order():
    assert voice.tts_order("auto") == ["elevenlabs", "kokoro", "system"]
    assert voice.tts_order("kokoro") == ["kokoro", "system"]
    assert voice.tts_order("system") == ["system"]
    voice.tts_force_kokoro_flag().write_text("x")
    assert voice.tts_order("auto") == ["kokoro", "system"]
    with pytest.raises(ValueError):
        voice.tts_order("nope")


def test_speak_falls_through_and_plays_once(tmp_path, monkeypatch):
    _live(tmp_path, monkeypatch, tts_engine="auto")
    calls = _engines(monkeypatch, tmp_path, {"elevenlabs": voice._NotConfigured("no key"),
                                             "kokoro": RuntimeError("boom"), "system": False})
    voice.speak("hello", str(tmp_path / "o.wav"))
    assert calls == ["elevenlabs", "kokoro", "system", "play"]
    assert not voice.tts_failure_log().exists() or "elevenlabs" not in voice.tts_failure_log().read_text()
    assert "kokoro" in voice.tts_failure_log().read_text()


def test_speak_skips_play_when_engine_streamed(tmp_path, monkeypatch):
    _live(tmp_path, monkeypatch)
    calls = _engines(monkeypatch, tmp_path, {"elevenlabs": True, "kokoro": False, "system": False})
    voice.speak("hello", str(tmp_path / "o.wav"))
    assert calls == ["elevenlabs"]


def test_elevenlabs_failure_streak_forces_local_voice(tmp_path, monkeypatch):
    _live(tmp_path, monkeypatch, tts_failure_limit=3)
    calls = _engines(monkeypatch, tmp_path, {"elevenlabs": RuntimeError("quota"), "kokoro": False, "system": False})
    for _ in range(2):
        voice.speak("hi", str(tmp_path / "o.wav"))
    assert not voice.force_kokoro_active()
    voice.speak("hi", str(tmp_path / "o.wav"))
    assert voice.force_kokoro_active()
    calls.clear()
    voice.speak("hi", str(tmp_path / "o.wav"))
    assert "elevenlabs" not in calls                      # skipped from now on
    voice.clear_force_kokoro()
    assert not voice.force_kokoro_active()


def test_elevenlabs_success_resets_streak(tmp_path, monkeypatch):
    _live(tmp_path, monkeypatch, tts_failure_limit=3)
    behaviour = {"elevenlabs": RuntimeError("blip"), "kokoro": False, "system": False}
    _engines(monkeypatch, tmp_path, behaviour)
    voice.speak("hi", str(tmp_path / "o.wav"))
    voice.speak("hi", str(tmp_path / "o.wav"))
    assert voice._recent_tts_failures("elevenlabs") == 2
    behaviour["elevenlabs"] = True
    voice.speak("hi", str(tmp_path / "o.wav"))
    assert voice._recent_tts_failures("elevenlabs") == 0


def test_elevenlabs_streams_pcm(tmp_path, monkeypatch):
    pytest.importorskip("requests")
    _live(tmp_path, monkeypatch, elevenlabs_voice_id="v1")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")
    pcm = bytes(range(200)) * 3
    seen = {}

    class Resp:
        def raise_for_status(self):
            pass

        def iter_content(self, chunk_size=0):
            for i in range(0, len(pcm), 101):       # odd-sized pieces: samples must never be split
                yield pcm[i:i + 101]

        def close(self):
            pass

    def post(url, **kw):
        seen["url"], seen["kw"] = url, kw
        return Resp()

    import requests
    monkeypatch.setattr(requests, "post", post)
    written = []

    class Sink:
        ok = True

        def __init__(self, rate):
            seen["rate"] = rate

        def write(self, b):
            assert len(b) % 2 == 0
            written.append(b)

        def close(self):
            seen["closed"] = True

    monkeypatch.setattr(voice, "_PcmSink", Sink)
    path, played = voice._tts_elevenlabs("hello", tmp_path / "e.wav", live=True)
    assert played and seen["closed"] and seen["rate"] == 24000
    assert seen["kw"]["stream"] is True and seen["kw"]["params"] == {"output_format": "pcm_24000"}
    assert "/v1/text-to-speech/v1/stream" in seen["url"]
    assert b"".join(written) == pcm
    with wave.open(str(path)) as w:
        assert w.getframerate() == 24000 and w.getnframes() == len(pcm) // 2
    # not live: nothing is played, the file is still written
    _, played2 = voice._tts_elevenlabs("hello", tmp_path / "e2.wav", live=False)
    assert not played2


def test_elevenlabs_needs_key_and_voice(tmp_path):
    with pytest.raises(voice._NotConfigured):
        voice._tts_elevenlabs("x", tmp_path / "a.wav")


# --------------------------------------------------------------------------- loop, with a fake microphone
np = pytest.importorskip("numpy")

LOUD, QUIET = 0.5, 0.0


class FakeStream:
    """A scripted microphone: a list of (level, chunks). Raises EOFError at the end."""
    read_available = 0

    def __init__(self, script):
        self.queue = []
        for level, n in script:
            self.queue += [level] * n
        self.reads = 0

    def read(self, n):
        self.reads += 1
        if not self.queue:
            raise EOFError
        level = self.queue.pop(0)
        return np.full((n, 1), level, dtype=np.float32), False


def _assistant(script, texts, replies=None, **settings):
    spoken, asked = [], []
    texts = list(texts)
    cfg = {"speak_tail_secs": 0, "wake_cooldown_secs": 0.5, "followup_turn_secs": 1.0, "command_wait_secs": 2.0,
           "wake_ack_phrase": "Yeah, go ahead.", "wake_hop_secs": 0.1}
    cfg.update(settings)

    def ask(text, session):
        asked.append((text, session))
        return (replies or {}).get(text, f"answer to {text}")

    a = voice.VoiceAssistant(
        FakeStream(script), settings=cfg, threaded=False,
        transcribe_fn=lambda s: texts.pop(0) if texts else "",
        wake_fn=lambda s: "hey nymrax" if float(np.abs(s).max()) > 0.4 else "",
        ask_fn=ask, speak_fn=spoken.append, sleep=lambda s: None)
    return a, spoken, asked


def test_conversation_flow_and_history_reset():
    script = [
        (QUIET, 20), (LOUD, 3), (QUIET, 12),        # wake phrase, pause
        (LOUD, 5), (QUIET, 25),                     # first command
        (LOUD, 5), (QUIET, 25),                     # follow-up, no wake word needed
        (QUIET, 40),                                # two silent turns end the conversation
        (QUIET, 30), (LOUD, 3), (QUIET, 12),        # wake again: fresh conversation
        (LOUD, 5), (QUIET, 25),
        (QUIET, 40),
    ]
    a, spoken, asked = _assistant(script, ["what time is it", "and tomorrow?", "something new"])
    handled = a.run()
    assert handled == 3
    assert asked == [("what time is it", "voice-1"), ("and tomorrow?", "voice-1"), ("something new", "voice-2")]
    assert spoken.count("Yeah, go ahead.") == 2                  # acknowledgement on every wake
    assert "answer to and tomorrow?" in spoken
    assert [h["content"] for h in a.history] == ["something new", "answer to something new"]   # reset per wake


def test_empty_first_turn_returns_to_wake_mode():
    a, spoken, asked = _assistant([(QUIET, 20), (LOUD, 3), (QUIET, 80)], [])
    assert a.run() == 0 and asked == [] and spoken == ["Yeah, go ahead."]


def test_wake_word_repeated_inside_command_is_stripped():
    script = [(QUIET, 20), (LOUD, 3), (QUIET, 12), (LOUD, 5), (QUIET, 25), (QUIET, 60)]
    a, _, asked = _assistant(script, ["hey nymrax turn on the lights"])
    a.run()
    assert asked[0][0] == "turn on the lights"


def test_reply_is_scrubbed_before_speaking():
    script = [(QUIET, 20), (LOUD, 3), (QUIET, 12), (LOUD, 5), (QUIET, 25), (QUIET, 60)]
    a, spoken, _ = _assistant(script, ["hello"], replies={"hello": "**Hi** \U0001F600 see https://x.io"})
    a.run()
    assert "Hi see a link" in spoken
    a2, spoken2, _ = _assistant(script, ["hello"], replies={"hello": "Type 'help' to continue."})
    a2.run()
    assert "Didn't catch that. Say it again?" in spoken2


def test_router_failure_is_spoken_politely():
    script = [(QUIET, 20), (LOUD, 3), (QUIET, 12), (LOUD, 5), (QUIET, 25), (QUIET, 60)]
    a, spoken, _ = _assistant(script, ["hello"])

    def boom(text, session):
        raise RuntimeError("down")
    a.ask_fn = boom
    a.run()
    assert any("went wrong" in s for s in spoken)


def test_double_clap_wakes_when_enabled():
    clap = 0.9
    script = [(QUIET, 10), (clap, 1), (QUIET, 4), (clap, 1), (QUIET, 12), (LOUD, 5), (QUIET, 25), (QUIET, 60)]
    # wake_fn never matches here, so only the clap can start a conversation
    a, spoken, asked = _assistant(script, ["lights on"], clap_wake=True, wake_ack="none")
    a.wake.transcribe = lambda s: ""
    a.run()
    assert asked == [("lights on", "voice-1")] and spoken == ["answer to lights on"]
    a2, _, asked2 = _assistant(script, ["lights on"], clap_wake=False)
    a2.wake.transcribe = lambda s: ""
    a2.run()
    assert asked2 == []


def test_no_listening_while_speaking():
    script = [(LOUD, 30)]
    a, _, asked = _assistant(script, [])
    with voice.GATE.speaking(tail_secs=0):
        assert a.run() == 0
    assert a.wake.last_text == ""                                # nothing was fed to the wake model


def test_kill_switch_stops_loop():
    voice.kill_switch_path().write_text("stop")
    a, _, _ = _assistant([(LOUD, 50)], [])
    assert a.run() == 0 and a.stream.reads == 0


def test_max_commands():
    script = [(QUIET, 20), (LOUD, 3), (QUIET, 12), (LOUD, 5), (QUIET, 25), (LOUD, 5), (QUIET, 25), (QUIET, 40)]
    a, _, asked = _assistant(script, ["one", "two"])
    assert a.run(max_commands=1) == 1 and len(asked) == 1


def test_threaded_wake_worker_runs():
    # real time passes between reads, so the wake thread has a chance to look; the command comes ~20 chunks
    # after the wake phrase, well inside the 25-chunk wait that starts when the thread fires
    script = [(QUIET, 20), (LOUD, 3), (QUIET, 20), (LOUD, 5), (QUIET, 25), (QUIET, 60)]
    a, _, asked = _assistant(script, ["hello"], wake_ack="none", wake_hop_secs=0.05)
    a.threaded = True
    real_read = a._read

    def slow_read():
        import time
        time.sleep(0.02)
        return real_read()
    a._read = slow_read
    a.run()
    assert [t for t, _ in asked] == ["hello"]


# --------------------------------------------------------------------------- trained wake model
def test_openwakeword_engine(tmp_path, monkeypatch):
    model_file = tmp_path / "hey_x.onnx"
    model_file.write_bytes(b"fake")
    scores = iter([0.1, 0.2, 0.9, 0.95] + [0.0] * 500)

    class FakeModel:
        def __init__(self, wakeword_models, inference_framework):
            assert wakeword_models == [str(model_file)] and inference_framework == "onnx"

        def predict(self, pcm):
            assert pcm.dtype == np.int16 and len(pcm) == 1280
            return {"hey_x": next(scores)}

        def reset(self):
            pass

    pkg = types.ModuleType("openwakeword")
    mod = types.ModuleType("openwakeword.model")
    mod.Model = FakeModel
    pkg.model = mod
    monkeypatch.setitem(sys.modules, "openwakeword", pkg)
    monkeypatch.setitem(sys.modules, "openwakeword.model", mod)
    script = [(QUIET, 4), (LOUD, 3), (QUIET, 12), (LOUD, 5), (QUIET, 25), (QUIET, 40)]
    a, spoken, asked = _assistant(script, ["hello"], wake_engine="openwakeword", wake_model_path=str(model_file),
                                  wake_threshold=0.5, wake_ack="none")
    assert a.run() == 1 and asked == [("hello", "voice-1")]


def test_openwakeword_missing_model_file(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "openwakeword", types.ModuleType("openwakeword"))
    mod = types.ModuleType("openwakeword.model")
    mod.Model = object
    monkeypatch.setitem(sys.modules, "openwakeword.model", mod)
    with pytest.raises(FileNotFoundError):
        voice.OpenWakeWordDetector(str(tmp_path / "nope.onnx"))


def test_unknown_wake_engine():
    with pytest.raises(ValueError):
        voice.VoiceAssistant(None, settings={"wake_engine": "magic"})


def test_beep_wav(tmp_path):
    p = voice._beep_wav(tmp_path / "b.wav")
    with wave.open(str(p)) as w:
        assert w.getnframes() > 1000
