import pytest

from nymrax import config, tools
from nymrax.approvals import gate, queue
from nymrax.integrations import base, slack


@pytest.fixture(autouse=True)
def demo(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    config.load(reload=True)
    slack._SEEN.clear()
    yield


CALLS = []


@gate.requires_approval("send_message", summary=lambda text, **_: f"Test send: {text}")
def _gated_test_action(text: str) -> str:
    CALLS.append(text)
    return "sent " + text


def test_integration_fields():
    i = slack.INTEGRATION
    assert i.name == "slack" and i.category == "chat" and i.pip_extra == "slack"
    assert {s.env for s in i.secrets} == {"SLACK_BOT_TOKEN", "SLACK_APP_TOKEN"}
    assert i.settings["enabled"] is False
    assert i.settings["approvals_channel"] == "approvals"
    assert i.settings["department_channel_prefix"] == "dept-"
    assert i.settings["allowed_user_ids"] == []
    assert i.docs == "integrations/slack.md"
    assert base.get("slack") is not None


def test_post_message_demo_not_gated():
    t = tools.get("slack_post_message")
    assert t is not None and not t.outward
    out = slack.post_message("#general", "hello", thread_ts="1.2")
    assert out["ok"] and out["demo"] and out["channel"] == "general" and out["thread_ts"] == "1.2"


def test_model_tool_only_posts_to_nymrax_channels():
    refused = tools.get("slack_post_message")("#random-coworkers", "hi")
    assert refused["ok"] is False
    assert tools.get("slack_post_message")("#approvals", "hi")["ok"]
    assert tools.get("slack_post_message")("#dept-marketing", "hi")["ok"]


def test_department_channel():
    assert slack.department_channel("Research Team") == "dept-research-team"


def test_health_via_check_in_demo():
    assert base.check("slack") == (True, "demo mode")


def test_announce_and_approve_by_reaction():
    CALLS.clear()
    res = _gated_test_action("hi")
    assert res["status"] == "pending_approval"
    rec = queue.get(res["queue_id"])
    ann = slack.announce_approval(rec)
    assert ann["queue_id"] == rec.queue_id
    notes = []
    ev = {"user": "U1", "reaction": "white_check_mark",
          "item": {"type": "message", "channel": ann["channel"], "ts": ann["ts"]}}
    out = slack.handle_reaction(ev, reply=lambda c, t, x: notes.append(x), allowed=lambda u: u == "U1")
    assert out["handled"] and out["decision"] == "approve"
    assert CALLS == ["hi"]
    assert queue.get(rec.queue_id).decided_via == "slack"
    assert notes and "Approved" in notes[0]


def test_reject_by_reaction_does_not_run():
    CALLS.clear()
    res = _gated_test_action("nope")
    ann = slack.announce_approval(queue.get(res["queue_id"]))
    ev = {"user": "U1", "reaction": "-1", "item": {"type": "message", "channel": ann["channel"], "ts": ann["ts"]}}
    out = slack.handle_reaction(ev)
    assert out["decision"] == "reject" and CALLS == []
    assert queue.get(res["queue_id"]).status == queue.REJECTED


def test_reaction_ignored_cases():
    res = _gated_test_action("x")
    ann = slack.announce_approval(queue.get(res["queue_id"]))
    item = {"type": "message", "channel": ann["channel"], "ts": ann["ts"]}
    assert not slack.handle_reaction({"user": "U2", "reaction": "x", "item": item}, allowed=lambda u: False)["handled"]
    assert not slack.handle_reaction({"user": "B1", "reaction": "x", "item": item}, bot_id="B1")["handled"]
    assert not slack.handle_reaction({"user": "U1", "reaction": "tada", "item": item})["handled"]
    other = {"type": "message", "channel": "C9", "ts": "9.9"}
    assert not slack.handle_reaction({"user": "U1", "reaction": "x", "item": other})["handled"]
    assert queue.get(res["queue_id"]).status == queue.PENDING


def test_should_answer_filters():
    dm = {"user": "U1", "text": "hi", "channel_type": "im"}
    assert slack.should_answer(dm, "B0")
    assert not slack.should_answer({**dm, "bot_id": "B5"}, "B0")
    assert not slack.should_answer({**dm, "user": "B0"}, "B0")
    assert not slack.should_answer({**dm, "subtype": "message_changed"}, "B0")
    chan = {"user": "U1", "text": "hello there", "channel_type": "channel"}
    assert not slack.should_answer(chan, "B0", "general")
    assert slack.should_answer({**chan, "text": "<@B0> status?"}, "B0", "general")
    assert not slack.should_answer({**chan, "text": "<@B0> status?"}, "B0", "approvals")


def test_strip_mention_and_dedupe():
    assert slack._strip_mention("<@B0> what's up", "B0") == "what's up"
    assert slack._seen("1.1") is False and slack._seen("1.1") is True
