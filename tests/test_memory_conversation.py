"""Conversation memory, preference memory and the vault tools. Offline, demo mode."""
from __future__ import annotations

import threading
import time

import pytest

from nymrax import config, tools
from nymrax.memory import conversation, neural, preferences, vault
from nymrax.memory import tools as memory_tools  # noqa: F401  (registers the tools)


@pytest.fixture(autouse=True)
def demo_home(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    monkeypatch.delenv("NYMRAX_CONVERSATION_MEMORY_DISABLED", raising=False)
    monkeypatch.delenv("NYMRAX_MEMORY_DISABLED", raising=False)
    config.load(reload=True)
    neural.reset_backend_cache()
    yield
    config.load(reload=True)


def _note_path():
    return vault.root() / "07-Agent-Memory" / "Conversations" / (time.strftime("%Y-%m-%d") + ".md")


def test_log_turn_writes_dated_note_utf8_lf_no_bom():
    assert conversation.log_turn("Hello there", "Hi! How can I help?", mode="chat", session_id="abcdef123456")
    assert conversation.log_turn("I always want short answers", "Noted.", user_sentiment="neutral")
    raw = _note_path().read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf") and b"\r\n" not in raw
    text = raw.decode("utf-8")
    assert "turn_count: 2" in text and "sid:abcdef12" in text
    turns = conversation.recent_turns()
    assert [t["user"] for t in turns] == ["Hello there", "I always want short answers"]
    assert turns[0]["assistant"] == "Hi! How can I help?"


def test_secrets_are_redacted_and_disabled_switch(monkeypatch):
    conversation.log_turn("my key is sk-abcdefghijklmnopqrstuvwxyz", "ok")  # gitleaks:allow
    assert "sk-abcdef" not in _note_path().read_text(encoding="utf-8")
    monkeypatch.setenv("NYMRAX_CONVERSATION_MEMORY_DISABLED", "1")
    assert conversation.log_turn("x", "y") is False
    assert conversation.build_recall_block("x") == ""


def test_concurrent_writes_lose_no_turns():
    ts = [threading.Thread(target=conversation.log_turn, args=(f"msg {i}", f"reply {i}")) for i in range(12)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(conversation.recent_turns(limit=100)) == 12


def test_renaming_owner_does_not_orphan_old_turns(tmp_path):
    conversation.log_turn("before rename", "ok")
    cfg = config.load()
    cfg.raw["owner_name"] = "Someone Else"
    conversation.log_turn("after rename", "ok")
    assert [t["user"] for t in conversation.recent_turns()] == ["before rename", "after rename"]


def test_recall_block_has_last_conversation_preferences_and_vault():
    conversation.log_turn("Let's plan the kayaking trip", "Sure, what dates?")
    preferences.add("preference", "Always answer kayaking questions with a packing list")
    vault.write("10-Wiki/Kayak.md", "# Kayak\n\nKayaking trip planning: bring a dry bag and a paddle leash.\n")
    neural.build_index()
    block = conversation.build_recall_block("kayaking packing")
    assert "Your last conversation" in block and "packing list" in block and "Kayak.md" in block
    assert len(block) <= 1800
    assert conversation.build_recall_block_bounded("kayaking") != ""


def test_recall_block_empty_when_nothing_stored():
    assert conversation.build_recall_block("anything") == ""


def test_distill_profile_preserves_owner_block():
    conversation.log_turn("Please remember I prefer metric units", "Will do", user_sentiment="neutral")
    conversation.log_turn("metric units again, units units", "ok", user_sentiment="frustrated")
    assert conversation.distill_profile(days=1) == conversation.LEARNED_PROFILE
    p = vault.root() / conversation.LEARNED_PROFILE
    text = p.read_text(encoding="utf-8")
    text = text.replace("Write your own notes here. They are never overwritten.", "MY OWN NOTE")
    p.write_text(text, encoding="utf-8")
    conversation.log_turn("never use jargon", "ok")
    conversation.distill_profile(days=1, narrator=lambda system, user: "Prefers metric and plain talk.")
    again = p.read_text(encoding="utf-8")
    assert "MY OWN NOTE" in again and "Prefers metric" in again and "metric units" in again
    assert "units x" in again


def test_distill_returns_none_without_conversations():
    assert conversation.distill_profile() is None


# ---------------------------------------------------------------- preferences

def test_preferences_store_relevance_and_purge():
    preferences.add("preference", "Use metric units for distances", tags=["units"])
    preferences.add("correction", "Do not end replies with exclamation marks")
    preferences.add("fact", "The garden is south facing")
    assert preferences.count() == 3
    assert preferences.recent_relevant("what units for distances?", k=1)[0]["text"].startswith("Use metric")
    assert len(preferences.recent_relevant("zzzz qqqq", k=2)) == 2  # ambient fallback
    assert preferences.recent(kinds=["fact"])[0]["text"].startswith("The garden")
    assert "[preference]" in preferences.as_prompt_lines(preferences.recent())
    assert preferences.purge_older_than(0) == 3 and preferences.count() == 0


def test_preferences_refuse_secrets_and_dump_to_vault():
    assert preferences.add("preference", "my password: hunter2hunter2") == {}
    preferences.add("preference", "Prefer tabs")
    rel = preferences.export_markdown()
    assert "Prefer tabs" in vault.read(rel)
    note = preferences.dump("Meeting notes body", label="Weekly sync")
    assert note.startswith("00-Inbox/memory_") and "Meeting notes body" in vault.read(note)


def test_remember_and_recall_tools_and_triggers():
    t = tools.get("remember")
    assert t is not None and t.writes and tools.get("recall_memory") is not None
    found = tools.match("remember: I prefer short answers")
    assert found and found[0].name == "remember"
    assert "Remembered" in tools.call("remember", found[1])
    assert "short answers" in tools.call("recall_memory", {"query": "answers"})
    assert "secret" in tools.call("remember", {"text": "api_key = abcdefghijklmnop1234"})  # gitleaks:allow
    assert "must be one of" in tools.call("remember", {"text": "x", "kind": "nonsense"})
    m = tools.match("what do you remember about answers?")
    assert m and m[0].name == "recall_memory" and m[1] == {"query": "answers"}


# ---------------------------------------------------------------- vault tools

def test_vault_search_uses_keyword_then_hybrid():
    vault.write("10-Wiki/Router.md", "# Router\n\nThe router firmware was updated in March.\n")
    assert "keyword search" in tools.call("vault_search", {"query": "router firmware"})
    neural.build_index()
    out = tools.call("vault_search", {"query": "router firmware"})
    assert "hybrid search" in out and "Router.md" in out
    assert "No vault notes matched" in tools.call("vault_search", {"query": "qqqzzzxxx"})


def test_vault_save_draft_writes_and_never_overwrites():
    r1 = tools.call("vault_save_draft", {"title": "Launch Plan", "body": "Step one."})
    r2 = tools.call("vault_save_draft", {"title": "Launch Plan", "body": "Step two."})
    assert r1.startswith("Saved draft to 20-Output/") and r2 != r1 and r2.endswith("-2.md")
    raw = (vault.root() / r1.removeprefix("Saved draft to ")).read_bytes()
    assert raw.decode("utf-8").startswith("---\n") and b"\r" not in raw and not raw.startswith(b"\xef\xbb\xbf")
    assert tools.get("vault_save_draft").writes


@pytest.mark.parametrize("folder", ["../outside", "..", "/etc", "C:/Windows", "a/../../b", "Approvals", "approvals/x",
                                    "07-Agent-Memory/Neural-Memory", "~/x"])
def test_vault_save_draft_confines_to_vault(folder, tmp_path):
    out = tools.call("vault_save_draft", {"title": "x", "body": "y", "folder": folder})
    assert out.startswith("Not saved")
    assert not (tmp_path / "outside").exists()


def test_vault_save_draft_refuses_secrets():
    out = tools.call("vault_save_draft", {"title": "k", "body": "password: supersecret123"})
    assert out.startswith("Not saved")
