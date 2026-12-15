import pytest

from nymrax import config, tools
from nymrax.approvals import gate


@pytest.fixture(autouse=True)
def demo(monkeypatch, tmp_path):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    config.load(reload=True)
    yield
    config.load(reload=True)


def _g():
    from nymrax.integrations import google
    return google


def test_integration_fields():
    g = _g()
    i = g.INTEGRATION
    assert i.name == "google" and i.category == "google" and i.pip_extra == "google"
    assert i.docs == "integrations/google.md" and i.settings["enabled"] is False
    assert "https://www.googleapis.com/auth/gmail.compose" in i.settings["scopes"]
    assert callable(g.health) and callable(g.authorize) and callable(g.nymrax_google_auth)


def test_read_tools_demo(monkeypatch):
    g = _g()
    monkeypatch.setattr(g, "_cfg", lambda: {"gate_sheet_writes": False})
    assert "demo" in g.gmail_search("is:unread", 2)
    assert "Subject:" in g.gmail_read("demo1")
    assert g.gmail_draft("a@example.com", "Hi", "Body")["status"] == "drafted"
    assert "demo" in g.calendar_list(1)
    assert "demo" in g.drive_search("budget")
    assert "|" in g.sheets_read("abc", "Sheet1!A1:B2")
    assert "task" in g.tasks_list()
    assert g.tasks_add("Buy milk")["status"] == "added"
    assert g.sheets_append("abc", "Sheet1!A:B", [["x", 1]])["status"] == "appended"


def test_gmail_send_is_gated():
    g = _g()
    r = g.gmail_send("a@example.com", "Hello", "Body")
    assert r["status"] == "pending_approval" and r["queue_id"]
    assert tools.get("gmail_send").outward


def test_calendar_gating():
    g = _g()
    own = g.calendar_create("Focus", "2026-12-18T15:00", "2026-12-18T16:00")
    assert own["status"] == "created"
    inv = g.calendar_create("Sync", "2026-12-18T15:00", "2026-12-18T16:00", attendees=["a@example.com"])
    assert inv["status"] == "pending_approval"
    done = gate.execute_approved(inv["queue_id"])
    assert done["ok"] is False  # not approved yet, so it must not run


def test_sheets_append_gate_option(monkeypatch):
    g = _g()
    monkeypatch.setattr(g, "_cfg", lambda: {"gate_sheet_writes": True})
    assert g.sheets_append("abc", "Sheet1!A:B", [["x"]])["status"] == "pending_approval"


def test_all_tools_registered_and_gated_set():
    _g()
    mine = {t.name: t for t in tools.all_tools() if t.integration == "google"}
    assert set(mine) == {
        "gmail_search", "gmail_read", "gmail_summarize", "gmail_draft", "gmail_draft_reply", "gmail_send",
        "calendar_list", "calendar_next_meeting", "calendar_create", "calendar_create_nl", "calendar_delete",
        "drive_search", "drive_list_folder", "drive_read", "drive_write_text", "drive_upload", "drive_rename",
        "drive_delete", "sheets_read", "sheets_append", "tasks_list", "tasks_add", "tasks_complete",
        "tasks_uncomplete", "tasks_delete", "tasks_clear_completed"}
    assert {n for n, t in mine.items() if t.outward} == {
        "gmail_send", "calendar_delete", "drive_delete", "tasks_delete", "tasks_clear_completed"}
    ungated_writes = {"calendar_create", "calendar_create_nl", "gmail_draft", "gmail_draft_reply", "tasks_add",
                      "tasks_complete", "tasks_uncomplete", "drive_write_text", "drive_upload", "drive_rename",
                      "sheets_append"}
    assert {n for n, t in mine.items() if t.writes} >= ungated_writes
    reads = {n for n, t in mine.items() if tools.is_read_only(t)}
    assert {"gmail_search", "gmail_read", "gmail_summarize", "calendar_list", "calendar_next_meeting",
            "drive_search", "drive_list_folder", "drive_read", "sheets_read", "tasks_list"} <= reads


@pytest.mark.parametrize("text,name", [
    ("check my email", "gmail_search"), ("any unread emails?", "gmail_search"),
    ("what's on my calendar today", "calendar_list"), ("my schedule today", "calendar_list"),
    ("show my tasks", "tasks_list"),
])
def test_triggers(text, name):
    _g()
    m = tools.match(text)
    assert m is not None and m[0].name == name


def test_trigger_args():
    _g()
    assert tools.match("unread emails")[1]["query"] == "is:unread in:inbox"
    assert tools.match("what's on my calendar this week")[1]["days"] == 7


def test_when_parsing():
    g = _g()
    assert g._when("2026-12-18") == {"date": "2026-12-18"}
    assert "dateTime" in g._when("2026-12-18T15:00")


def test_health_without_setup():
    ok, detail = _g().health()
    assert ok is False and "google" in detail.lower()
