"""Live avatar tests. Everything runs offline: no keys, no LiveKit, no LiveAvatar."""
from __future__ import annotations

import array
import json
import time

import pytest

from nymrax import config
from nymrax.integrations import avatar
from nymrax.integrations.base import Integration
from nymrax.tools import get as get_tool


@pytest.fixture()
def demo(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    config.load(reload=True)
    yield
    config.load(reload=True)


@pytest.fixture()
def live(tmp_path, monkeypatch):
    """Not demo mode, with fake keys; network and processes are replaced by fakes."""
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    for k, v in {"LIVEKIT_URL": "wss://example.livekit.invalid", "LIVEKIT_API_KEY": "k",
                 "LIVEKIT_API_SECRET": "s", "LIVEAVATAR_API_KEY": "la"}.items():
        monkeypatch.setenv(k, v)
    (tmp_path / "config.yaml").write_text(
        "integrations:\n  avatar:\n    enabled: true\n    avatar_id: abc\n    max_session_minutes: 5\n",
        encoding="utf-8")
    config.load(reload=True)
    calls: list[tuple[str, str]] = []

    class Resp:
        def __init__(self, status=200, body=None):
            self.status_code, self._body, self.text = status, body or {}, json.dumps(body or {})
            self.ok = status < 400

        def json(self):
            return self._body

    state = {"stop_status": 200}

    def fake_post(url, **kw):
        calls.append(("POST", url))
        if url.endswith("/v1/sessions/token"):
            assert kw["json"]["mode"] == "LITE"
            assert kw["json"]["max_session_duration"] == 300          # cap is sent to the provider
            assert kw["json"]["livekit_config"]["livekit_room"].startswith("nymrax-")
            return Resp(200, {"data": {"session_id": "sess-1", "session_token": "tok-1"}})
        if url.endswith("/v1/sessions/start"):
            return Resp(200, {"data": {"session_id": "sess-1", "ws_url": "wss://avatar.invalid/ws"}})
        if url.endswith("/v1/sessions/stop"):
            return Resp(state["stop_status"], {"message": "x"})
        raise AssertionError(url)

    monkeypatch.setattr(avatar.requests, "post", fake_post)
    monkeypatch.setattr(avatar, "_make_tokens",
                        lambda *a, **k: {"user": "USER.JWT", "agent": "AGENT.JWT", "avatar": "AVATAR.JWT"})
    spawned: list[str] = []
    monkeypatch.setattr(avatar, "_spawn_agent", lambda sid: spawned.append(sid) or 4242)
    monkeypatch.setattr(avatar, "_pid_alive", lambda pid: True)
    monkeypatch.setattr(avatar, "_kill_pid", lambda pid: None)
    yield {"calls": calls, "spawned": spawned, "state": state}
    config.load(reload=True)


# ---- contract -------------------------------------------------------------

def test_module_imports_and_integration_fields():
    info = avatar.INTEGRATION
    assert isinstance(info, Integration)
    assert info.name == "avatar" and info.paid is True and info.pip_extra == "avatar"
    assert info.docs == "integrations/avatar.md"
    envs = {s.env: s for s in info.secrets}
    assert set(envs) >= {"LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "LIVEAVATAR_API_KEY"}
    assert envs["ELEVENLABS_API_KEY"].optional and not envs["LIVEAVATAR_API_KEY"].optional
    s = info.settings
    assert s["enabled"] is False and s["avatar_id"] == ""
    assert s["max_session_minutes"] == 15 and s["idle_stop_seconds"] == 120


def test_tools_registered_and_not_gated():
    for name in ("start_avatar_session", "stop_avatar_session", "active_sessions"):
        t = get_tool(name)
        assert t is not None and t.integration == "avatar"
        assert not t.outward  # owner's own session: bounded by caps, not by approval


def test_no_hardcoded_paths_in_source():
    src = avatar.__file__
    text = open(src, encoding="utf-8").read().lower()
    for bad in (".ts.net", "c:\\users", "/home/", "/users/"):
        assert bad not in text


# ---- demo mode ------------------------------------------------------------

def test_demo_start_list_stop(demo, monkeypatch):
    def no_network(*a, **k):
        raise AssertionError("demo mode must not touch the network")
    monkeypatch.setattr(avatar.requests, "post", no_network)
    monkeypatch.setattr(avatar.requests, "get", no_network)
    out = avatar.start_avatar_session()
    assert out["ok"] and out["demo"] and out["room"].startswith("nymrax-")
    assert out["token"] and out["session_id"].startswith("demo-") and out["max_minutes"] == 15
    listed = avatar.active_sessions()
    assert [s["session_id"] for s in listed] == [out["session_id"]]
    assert listed[0]["minutes_left"] <= 15
    assert avatar.stop_avatar_session(out["session_id"])["ok"]
    assert avatar.active_sessions() == []


def test_demo_second_session_refused(demo):
    first = avatar.start_avatar_session()
    second = avatar.start_avatar_session()
    assert not second["ok"] and second["session_id"] == first["session_id"]
    assert avatar.stop_avatar_session()["stopped"] == [first["session_id"]]


def test_stop_with_nothing_running(demo):
    assert avatar.stop_avatar_session() == {"ok": True, "stopped": [], "note": "no avatar session running"}


def test_join_url_keeps_token_in_fragment(demo, tmp_path):
    (tmp_path / "config.yaml").write_text(
        "integrations:\n  avatar:\n    client_url: http://localhost:8787/avatar\n", encoding="utf-8")
    config.load(reload=True)
    out = avatar.start_avatar_session()
    assert out["join_url"].startswith("http://localhost:8787/avatar#url=")
    assert "?" not in out["join_url"]


def test_health_needs_avatar_id(demo):
    ok, detail = avatar.health()
    assert not ok and "avatar_id" in detail


# ---- real flow with fakes -------------------------------------------------

def test_live_start_saves_state_spawns_agent_and_caps_minutes(live):
    out = avatar.start_avatar_session()
    assert out["ok"], out
    assert out["session_id"] == "sess-1" and out["token"] == "USER.JWT" and out["max_minutes"] == 5
    assert live["spawned"] == ["sess-1"]
    saved = json.loads(avatar._state_path().read_text(encoding="utf-8"))["sessions"]["sess-1"]
    assert saved["ws_url"] == "wss://avatar.invalid/ws" and saved["agent_pid"] == 4242
    # the join token never lands in the state file or in the session list
    assert "USER.JWT" not in json.dumps(saved)
    assert "session_token" not in avatar.active_sessions()[0]


def test_live_stop_calls_provider_and_clears_state(live):
    avatar.start_avatar_session()
    res = avatar.stop_avatar_session("sess-1")
    assert res["ok"] and ("POST", "https://api.liveavatar.com/v1/sessions/stop") in live["calls"]
    assert avatar.active_sessions() == []


def test_live_stop_failure_keeps_record_for_retry(live):
    avatar.start_avatar_session()
    live["state"]["stop_status"] = 500
    res = avatar.stop_avatar_session("sess-1")
    assert not res["ok"] and res["failed"][0]["retryable"]
    assert len(avatar.active_sessions()) == 1          # still tracked, so we can stop it again
    live["state"]["stop_status"] = 404                  # "already ended" counts as stopped
    assert avatar.stop_avatar_session("sess-1")["ok"]
    assert avatar.active_sessions() == []


def test_reaper_stops_overdue_sessions(live):
    avatar.start_avatar_session()
    rec = avatar._load_all()["sess-1"]
    rec["deadline"] = time.time() - 120
    avatar._put(rec)
    assert avatar._reap() == ["sess-1"]
    assert avatar._load_all() == {}


def test_reaper_stops_when_agent_died(live, monkeypatch):
    avatar.start_avatar_session()
    rec = avatar._load_all()["sess-1"]
    rec["started_at"] -= 120
    avatar._put(rec)
    monkeypatch.setattr(avatar, "_pid_alive", lambda pid: False)
    assert avatar._reap() == ["sess-1"]


def test_live_start_needs_avatar_id_and_keys(live, tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_text("integrations:\n  avatar:\n    avatar_id: ''\n", encoding="utf-8")
    config.load(reload=True)
    assert "avatar_id" in avatar.start_avatar_session()["error"]
    (tmp_path / "config.yaml").write_text("integrations:\n  avatar:\n    avatar_id: abc\n", encoding="utf-8")
    config.load(reload=True)
    monkeypatch.delenv("LIVEKIT_API_SECRET")
    assert "LIVEKIT_API_SECRET" in avatar.start_avatar_session()["error"]


def test_failed_start_still_stops_the_provider_session(live, monkeypatch):
    real_post = avatar.requests.post

    def post(url, **kw):
        if url.endswith("/v1/sessions/start"):
            return type("R", (), {"status_code": 500, "text": "boom", "json": lambda s: {}})()
        return real_post(url, **kw)
    monkeypatch.setattr(avatar.requests, "post", post)
    out = avatar.start_avatar_session()
    assert not out["ok"]
    assert ("POST", "https://api.liveavatar.com/v1/sessions/stop") in live["calls"]
    assert avatar._load_all() == {}


# ---- agent logic (pure parts) ---------------------------------------------

def _pcm(level: int, seconds: float, rate: int = 16000) -> bytes:
    return array.array("h", [level, -level] * int(rate * seconds / 2)).tobytes()


def test_endpointer_cuts_one_utterance_after_silence():
    ep = avatar.Endpointer(threshold=450, silence_s=0.5, min_s=0.3)
    out = None
    for _ in range(5):
        assert ep.push(_pcm(0, 0.1)) is None             # quiet room
    for _ in range(10):
        assert ep.push(_pcm(3000, 0.1)) is None          # talking
    for _ in range(6):
        out = ep.push(_pcm(0, 0.1)) or out               # silence ends it
    assert out is not None and len(out) / 2 / 16000 >= 1.0


def test_endpointer_drops_short_blips():
    ep = avatar.Endpointer(threshold=450, silence_s=0.3, min_s=0.4)
    ep.push(_pcm(3000, 0.1))
    got = [ep.push(_pcm(0, 0.1)) for _ in range(5)]
    assert not any(got)


def test_stop_reason_rules():
    base = dict(deadline=1000.0, last_activity=900.0, idle_s=120.0, joined_at=800.0, started_at=790.0,
                join_timeout_s=90.0, left_at=None, leave_grace_s=20.0)
    assert avatar.stop_reason(950.0, **base) is None
    assert avatar.stop_reason(1000.0, **base) == "time limit reached"
    assert avatar.stop_reason(1021.0, **{**base, "deadline": 5000.0}) == "idle"
    assert avatar.stop_reason(950.0, **{**base, "left_at": 925.0}) == "you left the room"
    assert avatar.stop_reason(950.0, **{**base, "left_at": 940.0}) is None
    never = {**base, "joined_at": None}
    assert avatar.stop_reason(881.0, **never) == "nobody joined the room"
    assert avatar.stop_reason(800.0, **never) is None


def test_reply_text_handles_common_shapes():
    class Obj:
        text = "from object"
    assert avatar.reply_text("plain") == "plain"
    assert avatar.reply_text({"reply": "from dict"}) == "from dict"
    assert avatar.reply_text(Obj()) == "from object"
    assert avatar.reply_text(None) == ""


def test_speakable_strips_markdown_and_truncates():
    assert avatar.speakable("**Hi** [site](http://x.y) see https://a.b/c") == "Hi site see a link"
    long = "Sentence one. " * 100
    out = avatar.speakable(long, limit=100)
    assert len(out) <= 100 and out.endswith(".")


def test_agent_ignores_everyone_but_the_user():
    rec = {"user_identity": "user-abc", "session_id": "s", "started_at": 0, "deadline": 1}
    agent = avatar._Agent(rec, dict(avatar.INTEGRATION.settings))

    class P:
        def __init__(self, identity):
            self.identity = identity
    assert agent._is_user(P("user-abc"))
    assert not agent._is_user(P("avatar-liveavatar"))
    assert not agent._is_user(P("someone-else"))


def test_missing_optional_package_gives_clear_message():
    with pytest.raises(RuntimeError, match=r"nymrax\[avatar\]"):
        avatar._need("definitely_not_installed_pkg")
