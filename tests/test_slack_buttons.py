"""Slack approval buttons, owner-only, CONFIRM, idempotency, card editing, redraft on reject."""
from __future__ import annotations

import pytest

from nymrax import config
from nymrax.approvals import gate, once, queue, redraft
from nymrax.integrations import slack
from nymrax.review import tech_review
from nymrax.review.tech_review import Review

RAN: list[str] = []


@gate.requires_approval("post_content", summary=lambda text, **_: f"Post: {text}")
def post_thing(text: str) -> str:
    RAN.append(text)
    return "posted " + text


@gate.requires_approval("delete_data", summary=lambda text, **_: f"Delete: {text}")
def delete_thing(text: str) -> str:
    RAN.append("del " + text)
    return "deleted"


@gate.requires_approval("other", summary=lambda text, **_: f"Other: {text}")
def other_thing(text: str) -> str:
    RAN.append("other " + text)
    return "done"


class FakeClient:
    def __init__(self, thread=()):
        self.thread, self.updates, self.posts = list(thread), [], []

    def conversations_replies(self, channel, ts, limit=200):
        return {"messages": [{"ts": ts, "bot_id": "B1", "text": "card"}] + self.thread}

    def chat_update(self, **kw):
        self.updates.append(kw)

    def chat_postMessage(self, **kw):
        self.posts.append(kw)
        return {"ok": True}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    (tmp_path / "config.yaml").write_text("integrations:\n  slack:\n    owner_user_id: UOWNER\n", encoding="utf-8")
    config.load(reload=True)
    monkeypatch.setattr(tech_review, "review", lambda text, **kw: Review("PASS", "ok", text))
    RAN.clear()
    yield


def filed(fn, text="hello"):
    res = fn(text)
    assert res["status"] == "pending_approval", res
    rec = queue.get(res["queue_id"])
    ann = slack.announce_approval(rec)
    return rec, ann


def press(rec, ann, action, user="UOWNER", client=None):
    body = {"actions": [{"action_id": action, "value": rec.queue_id}], "user": {"id": user},
            "channel": {"id": ann["channel"]}, "message": {"ts": ann["ts"]}}
    return slack.handle_action(body, client or FakeClient())


def test_card_has_buttons_review_and_full_text():
    rec, ann = filed(post_thing, "line one\nline two")
    blocks = ann["blocks"]
    actions = [b for b in blocks if b["type"] == "actions"][0]["elements"]
    assert [a["action_id"] for a in actions] == ["nymrax_approve", "nymrax_drop"]
    assert all(a["value"] == rec.queue_id for a in actions)
    flat = str(blocks)
    assert "line one" in flat and "Review:" in flat and "react" in flat.lower()
    assert all(len(b["text"]["text"]) <= 3000 for b in blocks if b["type"] == "section")


def test_long_text_card_offers_only_drop():
    rec, ann = filed(post_thing, "x" * 3500)
    actions = [b for b in ann["blocks"] if b["type"] == "actions"][0]["elements"]
    assert [a["action_id"] for a in actions] == ["nymrax_drop"]
    out = press(rec, ann, "nymrax_approve")  # even a forged approve press is refused
    assert not out["handled"] and queue.get(rec.queue_id).status == queue.PENDING and RAN == []


def test_owner_approves_with_button_and_card_is_edited():
    rec, ann = filed(other_thing)
    client = FakeClient()
    out = press(rec, ann, "nymrax_approve", client=client)
    assert out["handled"] and RAN == ["other hello"]
    assert queue.get(rec.queue_id).status == queue.APPROVED and queue.get(rec.queue_id).decided_via == "slack_button"
    card = client.updates[0]
    text = str(card["blocks"])
    assert "Approved* by <@UOWNER>" in text and "approved and done" in text and card["ts"] == ann["ts"]
    assert "actions" not in {b["type"] for b in card["blocks"]}  # no buttons left


def test_only_the_owner_can_press():
    rec, ann = filed(other_thing)
    out = press(rec, ann, "nymrax_approve", user="UINTRUDER")
    assert not out["handled"] and queue.get(rec.queue_id).status == queue.PENDING and RAN == []
    out = press(rec, ann, "nymrax_drop", user="UINTRUDER")
    assert not out["handled"] and queue.get(rec.queue_id).status == queue.PENDING
    ev = {"user": "UINTRUDER", "reaction": "white_check_mark", "item": {"type": "message", "channel": ann["channel"], "ts": ann["ts"]}}
    assert not slack.handle_reaction(ev, allowed=lambda u: slack._may_decide(u, FakeClient()))["handled"]


def test_double_click_decides_once():
    rec, ann = filed(other_thing)
    assert press(rec, ann, "nymrax_approve")["handled"]
    again = press(rec, ann, "nymrax_approve")
    assert not again["handled"] and RAN == ["other hello"]
    assert once.seen(f"decide:{rec.queue_id}")


def test_claim_is_atomic_across_a_race():
    assert once.claim("k1") and not once.claim("k1") and once.claim("k2")


def test_button_from_another_message_or_bad_id_is_ignored():
    rec, ann = filed(other_thing)
    body = {"actions": [{"action_id": "nymrax_approve", "value": rec.queue_id}], "user": {"id": "UOWNER"},
            "channel": {"id": "C9"}, "message": {"ts": "1.1"}}
    assert not slack.handle_action(body, FakeClient())["handled"]
    body["actions"][0]["value"] = "../../etc"
    assert not slack.handle_action(body, FakeClient())["handled"]
    assert queue.get(rec.queue_id).status == queue.PENDING


def test_high_risk_needs_exact_confirm_in_thread():
    rec, ann = filed(delete_thing, "all")
    client = FakeClient()
    out = press(rec, ann, "nymrax_approve", client=client)
    assert not out["handled"] and RAN == [] and any("CONFIRM" in p["text"] for p in client.posts)
    for wrong in ("confirm apv-other", "yes", f"please CONFIRM {rec.queue_id} thanks"):
        client = FakeClient([{"ts": "2.1", "user": "UOWNER", "text": wrong}])
        assert not press(rec, ann, "nymrax_approve", client=client)["handled"]
    # right words from the wrong person do not count
    client = FakeClient([{"ts": "2.2", "user": "UINTRUDER", "text": f"CONFIRM {rec.queue_id}"}])
    assert not press(rec, ann, "nymrax_approve", client=client)["handled"] and RAN == []
    client = FakeClient([{"ts": "2.3", "user": "UOWNER", "text": f"CONFIRM {rec.queue_id}"}])
    out = press(rec, ann, "nymrax_approve", client=client)
    assert out["handled"] and RAN == ["del all"]


def test_confirm_is_configurable(tmp_path):
    (tmp_path / "config.yaml").write_text(
        "integrations:\n  slack:\n    owner_user_id: UOWNER\n    confirm_kinds: []\n", encoding="utf-8")
    config.load(reload=True)
    rec, ann = filed(delete_thing, "x")
    assert press(rec, ann, "nymrax_approve")["handled"]


def test_drop_with_button_does_not_run_and_requests_redraft():
    rec, ann = filed(post_thing, "first draft")
    client = FakeClient([{"ts": "3.1", "user": "UOWNER", "text": "too salesy, make it funnier"}])
    out = press(rec, ann, "nymrax_drop", client=client)
    assert out["handled"] and out["decision"] == "reject" and RAN == []
    assert queue.get(rec.queue_id).status == queue.REJECTED
    assert out["redraft"]["queued"] is True
    assert "Dropped" in str(client.updates[0]["blocks"]) and "new draft was requested" in str(client.updates[0]["blocks"])
    from nymrax.work import queue as work
    item = [i for i in work.list_items(limit=50) if i["meta"].get("kind") == "redraft_post"][0]
    assert item["meta"]["queue_id"] == rec.queue_id and "funnier" in item["meta"]["reason"]


def test_redraft_run_files_a_new_request_through_the_gate(monkeypatch):
    rec, ann = filed(post_thing, "first draft")
    queue.reject(rec.queue_id, by="UOWNER", via="slack_button", reason="r")
    seen = {}
    from nymrax.departments import crew

    def fake(dept, goal, **kw):
        seen["goal"], seen["dept"] = goal, dept
        return {"ok": True, "answer": '"A much funnier second draft"'}
    monkeypatch.setattr(crew, "run_department", fake)
    out = redraft.run(rec.queue_id, "make it funnier")
    assert out["ok"] and seen["dept"] == "marketing" and "first draft" in seen["goal"] and "funnier" in seen["goal"]
    new = queue.get(out["queue_id"])
    assert new.status == queue.PENDING and new.payload["args"]["text"] == "A much funnier second draft"
    assert new.payload["redraft_of"] == rec.queue_id and new.payload["redraft_round"] == 1
    assert RAN == []  # nothing ran: the new request waits for the owner
    # reviewed again: a held redraft is not filed
    queue.reject(out["queue_id"], by="o", via="t")
    monkeypatch.setattr(crew, "run_department", lambda dept, goal, **kw: {"ok": True, "answer": "third draft"})
    monkeypatch.setattr(tech_review, "review", lambda text, **kw: Review("HOLD", "no", text))
    held = redraft.run(out["queue_id"], "again")
    assert held["ok"] and "redraft not filed" in held["answer"] and "queue_id" not in held


def test_redraft_limits_and_scope(monkeypatch):
    rec, ann = filed(post_thing, "d")
    assert redraft.eligible(rec) == ""
    other, _ = filed(other_thing, "x")
    assert redraft.eligible(other) == "not a post"
    assert redraft.start(other, "r")["queued"] is False
    assert redraft.start(rec, "r")["queued"] is True
    assert redraft.start(rec, "r") == {"queued": False, "why": "already queued"}  # once per request
    # a draft that is already round 2 is not redrafted again
    key = post_thing.__nymrax_gate__["key"]
    late = gate.refile(key, {"text": "late"}, extra_payload={"redraft_round": 2})
    queue.reject(late["queue_id"], by="o", via="t")
    assert "already redrafted" in redraft.eligible(queue.get(late["queue_id"]))
    assert "not redrafted" in redraft.run(late["queue_id"])["answer"]
    assert not redraft.run(rec.queue_id)["ok"]  # still pending: only a rejected request can be redrafted


def test_redraft_can_be_turned_off(tmp_path):
    (tmp_path / "config.yaml").write_text("approvals:\n  redraft:\n    enabled: false\nintegrations:\n  slack:\n    owner_user_id: UOWNER\n",
                                          encoding="utf-8")
    config.load(reload=True)
    rec, _ = filed(post_thing, "d")
    assert redraft.eligible(rec) == "redraft is off"


def test_reaction_and_button_use_the_same_gate_path():
    rec, ann = filed(other_thing)
    ev = {"user": "UOWNER", "reaction": "white_check_mark", "item": {"type": "message", "channel": ann["channel"], "ts": ann["ts"]}}
    out = slack.handle_reaction(ev, allowed=lambda u: slack._may_decide(u, FakeClient()))
    assert out["handled"] and RAN == ["other hello"]
    assert not press(rec, ann, "nymrax_approve")["handled"]  # already decided: the button cannot run it twice
    assert RAN == ["other hello"]


def test_manifest_and_actions_documented():
    from pathlib import Path
    doc = (Path(__file__).resolve().parents[1] / "docs" / "integrations" / "slack.md").read_text(encoding="utf-8")
    assert "interactivity:\n    is_enabled: true" in doc.replace("\r", "")
