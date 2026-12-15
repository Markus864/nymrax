import pytest

from nymrax import config, notify, tools
from nymrax.integrations import _social_common as sc
from nymrax.integrations import base, telegram
from nymrax.router import core

OWNER = "1001"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:TESTTOKENTESTTOKEN")
    config.load(reload=True)
    yield


def set_cfg(monkeypatch, **kw):
    cfg = {"enabled": True, "owner_chat_id": OWNER, **kw}
    monkeypatch.setattr(config.load(), "raw", {**config.load().raw, "integrations": {"telegram": cfg}})


def upd(chat_id, text, uid=1, kind="private"):
    return {"update_id": uid, "message": {"message_id": uid, "chat": {"id": int(chat_id), "type": kind},
                                          "from": {"id": 5}, "text": text}}


def test_metadata():
    i = telegram.INTEGRATION
    assert i.name == "telegram" and i.category == "chat"
    assert [s.env for s in i.secrets] == ["TELEGRAM_BOT_TOKEN"]
    assert i.settings["owner_chat_id"] == "" and i.settings["allow_approvals"] is False
    assert base.get("telegram") is not None
    assert tools.get("telegram_send_message") is not None


def test_owner_gets_answer_strangers_get_nothing(monkeypatch):
    set_cfg(monkeypatch)
    seen = []
    monkeypatch.setattr(core, "handle", lambda t, **k: seen.append((t, k)) or {"answer": "hi back"})
    out = telegram.handle_update(upd(OWNER, "hello"))
    assert out["handled"] and out["answer"] == "hi back"
    assert seen[0][1]["surface"] == "telegram"
    assert telegram.handle_update(upd("999", "hello"))["handled"] is False
    assert telegram.handle_update(upd(OWNER, "hello", kind="group"))["handled"] is False
    assert len(seen) == 1


def test_no_owner_means_nobody(monkeypatch):
    set_cfg(monkeypatch, owner_chat_id="")
    monkeypatch.setattr(core, "handle", lambda *a, **k: pytest.fail("must not route"))
    assert telegram.handle_update(upd("1001", "hello"))["handled"] is False
    assert telegram.send("x")["ok"] is False


def test_approvals_blocked_by_default(monkeypatch):
    set_cfg(monkeypatch)
    monkeypatch.setattr(core, "handle", lambda *a, **k: pytest.fail("must not route"))
    out = telegram.handle_update(upd(OWNER, "approve ap-20260101-abc"))
    assert out["route"] == "approval_blocked"


def test_approvals_only_reach_router_when_allowed(monkeypatch):
    set_cfg(monkeypatch, allow_approvals=True)
    monkeypatch.setattr(core, "handle", lambda t, **k: {"answer": "Approvals can't be decided from this surface."})
    out = telegram.handle_update(upd(OWNER, "approve ap-1"))
    assert out["route"] == "router"
    assert "telegram" not in core.TRUSTED_SURFACES  # lead decides this, see report


def test_router_failure_is_friendly(monkeypatch):
    set_cfg(monkeypatch)

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(core, "handle", boom)
    assert "went wrong" in telegram.handle_update(upd(OWNER, "hello"))["answer"]


def test_split_text():
    parts = telegram.split_text("a" * 9000)
    assert all(len(p) <= telegram.MAX_LEN for p in parts) and "".join(parts) == "a" * 9000
    assert telegram.split_text("short") == ["short"]


def test_send_demo_only_owner(monkeypatch):
    set_cfg(monkeypatch)
    assert telegram.send("hi")["demo"] is True
    assert telegram.send("hi", chat_id="777")["ok"] is False


def test_send_real_path_markdown_fallback(monkeypatch):
    set_cfg(monkeypatch)
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    config.load(reload=True)
    set_cfg(monkeypatch)
    calls = []

    def fake(method, url, **kw):
        calls.append((url, kw))
        if kw["json"].get("parse_mode"):
            raise sc.SocialError("HTTP 400: can't parse entities", status=400)
        return {"ok": True, "result": {"message_id": 7}}

    monkeypatch.setattr(sc, "request_json", fake)
    out = telegram.send("bad_markdown_*")
    assert out["ok"] and out["message_ids"] == [7]
    assert len(calls) == 2 and "parse_mode" not in calls[1][1]["json"]
    assert calls[0][1]["hide"] == ["123456:TESTTOKENTESTTOKEN"]


def test_api_error_hides_token(monkeypatch):
    monkeypatch.setattr(sc, "request_json", lambda *a, **k: {"ok": False, "description": "bad 123456:TESTTOKENTESTTOKEN"})
    with pytest.raises(sc.SocialError) as e:
        telegram._api("getMe")
    assert "TESTTOKEN" not in str(e.value)


def test_poll_once_saves_offset(monkeypatch):
    set_cfg(monkeypatch)
    monkeypatch.setattr(core, "handle", lambda t, **k: {"answer": "ok"})
    monkeypatch.setattr(telegram, "_api", lambda m, **p: [upd(OWNER, "a", 10), upd("999", "b", 11)]
                        if m == "getUpdates" else {})
    assert telegram.poll_once(timeout=0) == 2
    assert telegram._load_state()["offset"] == 12


def test_notify_sink(monkeypatch):
    set_cfg(monkeypatch)
    sent = []
    monkeypatch.setattr(telegram, "send", lambda text, *a, **k: sent.append(text))
    telegram.notify_sink("x", "error")
    assert sent == []  # demo mode never sends
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    config.load(reload=True)
    set_cfg(monkeypatch)
    telegram.notify_sink("disk full", "error")
    assert sent == ["Error: disk full"]
    monkeypatch.setattr(notify, "SINKS", [telegram.notify_sink])
    set_cfg(monkeypatch, notify=False)
    notify.notify("quiet")
    assert sent == ["Error: disk full"]
