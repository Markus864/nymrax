import re
import wave

import pytest

from nymrax import config, tools
from nymrax.integrations import voice


@pytest.fixture(autouse=True)
def demo(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    config.load(reload=True)
    yield tmp_path


def test_integration_fields():
    i = voice.INTEGRATION
    assert i.name == "voice" and i.pip_extra == "voice" and i.docs == "integrations/voice.md"
    s = i.settings
    assert s["enabled"] is False and s["stt_engine"] == "faster-whisper" and s["stt_model"] == "base"
    assert s["tts_engine"] in {"elevenlabs", "kokoro", "system"}
    assert s["wake_word"] == "hey nymrax" and s["elevenlabs_voice_id"] == ""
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


def test_wake_word():
    f = voice.strip_wake_word
    assert f("Hey Nymrax, what time is it?", "hey nymrax") == "what time is it"
    assert f("hey nimrax", "hey nymrax") == ""
    assert f("um hey nymrax open the door", "hey nymrax") == "open the door"
    assert f("hello there", "hey nymrax") is None
    assert f("nymrax is nice", "hey nymrax") is None
    assert f("hay nymracks do it", "hey nymrax", ["hay nymracks"]) == "do it"


def test_vad():
    d = voice.UtteranceDetector(threshold=0.01, silence_chunks=3, max_chunks=50)
    assert not d.feed(0.0) and not d.started
    assert not d.feed(0.5) and d.started
    assert not d.feed(0.0) and not d.feed(0.0)
    assert d.feed(0.0)


def test_answer_text():
    assert voice._answer_text({"answer": "yes"}) == "yes"
    assert voice._answer_text("ok") == "ok"
    assert voice._answer_text(None) == ""


def test_kill_switch_and_loop_demo(tmp_path):
    assert voice.kill_switch_path() == config.load().data_dir / "voice.off"
    assert not voice.kill_switch_on()
    voice.kill_switch_path().write_text("stop")
    assert voice.kill_switch_on()
    assert voice.run_voice_loop() == 0


def test_clean_for_speech():
    assert voice.clean_for_speech("**Hi** https://x.io/a") == "Hi a link"


def test_health_returns_tuple():
    ok, detail = voice.health()
    assert isinstance(ok, bool) and re.search("stt", detail)
