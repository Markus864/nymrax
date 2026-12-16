"""The morning brief only talks about sources that returned data, and Slack gets Slack formatting.

Both came from the fresh-install review: with email not connected a brief said "No emails require your
immediate attention", and briefs showed raw ``**bold**`` and ``## headings`` in Slack.
"""
from __future__ import annotations

import pytest

from nymrax import config
from nymrax.integrations import slack
from nymrax.work import briefing

ALL_OFF = list(briefing.SOURCES)

# Real output from a local model on a fresh install with every source off.
REAL_BRIEF = """## Morning Briefing

**Priority Items:** No immediate priority items.

**Calendar:** Review calendar for today's scheduled meetings.

**Email:** No emails require your immediate attention.

**Model Spend:** $0 spent of a $5.0 cap.

**Weather:** Not provided."""


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.delenv("NYMRAX_DEMO", raising=False)
    config.load(reload=True)
    yield
    config.load(reload=True)


def test_missing_sources_are_the_ones_without_data():
    facts = {"Calendar today": "9:00 standup", "Unread email": "  ", "Waiting for your approval": "Nothing."}
    assert briefing.missing_sources(facts) == ["Unread email", "Tasks", "Weather", "News"]


def test_drop_missing_removes_made_up_lines_from_a_real_brief():
    out = briefing.drop_missing(REAL_BRIEF, ALL_OFF)
    low = out.lower()
    for word in ("email", "calendar", "meeting", "weather"):
        assert word not in low, out
    assert "Model Spend" in out and "Priority Items" in out and "Morning Briefing" in out


def test_drop_missing_removes_whole_sections_and_keeps_connected_ones():
    brief = "## Calendar\n- 9:00 standup\n\n## Unread email\n- nothing needs you\n- all clear\n\n## Weather\nRain"
    out = briefing.drop_missing(brief, ["Unread email"])
    assert "standup" in out and "Rain" in out
    assert "email" not in out.lower() and "all clear" not in out


def test_drop_missing_never_removes_house_facts():
    brief = "**Waiting for your approval**\n- q1: send the email to the vendor\n\n**Email**\nNothing new."
    out = briefing.drop_missing(brief, ["Unread email"])
    assert "q1: send the email to the vendor" in out
    assert "Nothing new" not in out


def test_drop_missing_is_a_no_op_when_everything_is_connected():
    assert briefing.drop_missing(REAL_BRIEF, []) == REAL_BRIEF


def test_write_tells_the_model_and_filters_its_answer(monkeypatch):
    seen = {}

    def fake_chat(prompt, **kw):
        seen["prompt"] = prompt
        return REAL_BRIEF

    monkeypatch.setattr(briefing.models, "chat", fake_chat)
    facts = {"Waiting for your approval": "Nothing.", "Model spend today so far": "$0 of $5.0 cap"}
    out = briefing.write({"facts": facts})
    assert "NOT connected" in seen["prompt"] and "Unread email" in seen["prompt"]
    assert "email" not in out["brief"].lower() and "weather" not in out["brief"].lower()


def test_to_mrkdwn_converts_markdown_for_slack():
    text = ("## Morning Briefing\n\n**Priority:** send the **Q4** report, see [the doc](https://example.com/a).\n"
            "* first with *emphasis*\n- second\n---\n__also bold__")
    out = slack.to_mrkdwn(text)
    assert "**" not in out and "##" not in out and "---" not in out
    assert out.startswith("*Morning Briefing*")
    assert "*Priority:*" in out and "*Q4*" in out and "*also bold*" in out
    assert "<https://example.com/a|the doc>" in out
    assert "• first with _emphasis_" in out and "• second" in out


def test_to_mrkdwn_leaves_code_and_plain_text_alone():
    text = "Use `**literal**` here.\n```\n## not a heading\n**x**\n```\n2 * 3 * 4 = 24"
    assert slack.to_mrkdwn(text) == text
    assert slack.to_mrkdwn("") == ""


def test_post_message_sends_slack_format(monkeypatch):
    sent = {}

    class Client:
        def chat_postMessage(self, **kw):
            sent.update(kw)
            return {"ok": True, "channel": kw["channel"], "ts": "1.2"}

    monkeypatch.setattr(slack, "_client", lambda: Client())
    slack.post_message("approvals", "## Brief\n**Model spend:** $0")
    assert sent["text"] == "*Brief*\n*Model spend:* $0"
