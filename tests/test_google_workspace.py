"""Google parity features with the Google APIs mocked: nothing here touches the network."""
from __future__ import annotations

import base64
import io
import os
import re
import sys
import types
import zipfile
from datetime import date, datetime

import pytest

from nymrax import config
from nymrax.approvals import gate, queue
from nymrax.integrations import google as g

ROOT = "rootfolder01"
SUB = "subfolder001"
OTHER = "otherfolder1"


# ------------------------------------------------------------------ fakes
class Req:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


class FakeDrive:
    def __init__(self):
        self.files_db = {
            ROOT: {"id": ROOT, "name": "Nymrax", "mimeType": g._FOLDER_MIME, "parents": ["mydrive"]},
            SUB: {"id": SUB, "name": "sub", "mimeType": g._FOLDER_MIME, "parents": [ROOT]},
            OTHER: {"id": OTHER, "name": "private", "mimeType": g._FOLDER_MIME, "parents": ["mydrive"]},
            "note00000001": {"id": "note00000001", "name": "note.txt", "mimeType": "text/plain",
                             "parents": [ROOT], "size": "5", "content": b"hello"},
            "deep00000001": {"id": "deep00000001", "name": "deep.txt", "mimeType": "text/plain",
                             "parents": [SUB], "size": "4", "content": b"deep"},
            "secret000001": {"id": "secret000001", "name": "secret.txt", "mimeType": "text/plain",
                             "parents": [OTHER], "size": "6", "content": b"secret"},
            "shared000001": {"id": "shared000001", "name": "shared.txt", "mimeType": "text/plain",
                             "parents": [OTHER, ROOT], "size": "6", "content": b"shared"},
            "loopa0000001": {"id": "loopa0000001", "name": "loop-a", "mimeType": g._FOLDER_MIME,
                             "parents": ["loopb0000001"]},
            "loopb0000001": {"id": "loopb0000001", "name": "loop-b", "mimeType": g._FOLDER_MIME,
                             "parents": ["loopa0000001"]},
            "dup000000001": {"id": "dup000000001", "name": "twin.txt", "mimeType": "text/plain",
                             "parents": [ROOT], "size": "1", "content": b"1"},
            "dup000000002": {"id": "dup000000002", "name": "twin.txt", "mimeType": "text/plain",
                             "parents": [ROOT], "size": "1", "content": b"2"},
            "gdoc00000001": {"id": "gdoc00000001", "name": "Plan", "mimeType": "application/vnd.google-apps.document",
                             "parents": [ROOT], "export": b"doc text"},
        }
        self.calls: list[tuple] = []
        self.counter = 0

    # service-like API
    def files(self):
        return self

    def get(self, fileId, fields=""):
        def run():
            if fileId not in self.files_db:
                raise KeyError(fileId)
            return {k: v for k, v in self.files_db[fileId].items() if k not in {"content", "export"}}
        return Req(run)

    def list(self, q="", **_):
        def run():
            parent = re.search(r"'([^']+)' in parents", q)
            name = re.search(r"name = '((?:[^'\\]|\\.)*)'", q)
            out = []
            for f in self.files_db.values():
                if f.get("trashed"):
                    continue
                if parent and parent[1] not in f.get("parents", []):
                    continue
                if name and f["name"] != name[1].replace("\\'", "'").replace("\\\\", "\\"):
                    continue
                out.append({k: v for k, v in f.items() if k not in {"content", "export"}})
            return {"files": out}
        return Req(run)

    def get_media(self, fileId):
        return Req(lambda: self.files_db[fileId]["content"])

    def export_media(self, fileId, mimeType):
        return Req(lambda: self.files_db[fileId]["export"])

    def create(self, body, media_body, fields=""):
        def run():
            self.counter += 1
            fid = f"new{self.counter:09d}"
            f = {"id": fid, "name": body["name"], "mimeType": "text/plain", "parents": body["parents"],
                 "content": media_body[0]}
            self.files_db[fid] = f
            self.calls.append(("create", body))
            return {"id": fid, "name": body["name"], "webViewLink": "http://x"}
        return Req(run)

    def update(self, fileId, body, fields=""):
        def run():
            self.files_db[fileId].update(body)
            self.calls.append(("update", fileId, body))
            return dict(self.files_db[fileId])
        return Req(run)


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    config.load(reload=True)
    yield
    config.load(reload=True)


@pytest.fixture
def drive(monkeypatch):
    fake = FakeDrive()
    cfg = {"drive_folder_id": ROOT}
    monkeypatch.setattr(g, "_cfg", lambda: cfg)
    monkeypatch.setattr(g, "_service", lambda api, ver: fake)
    monkeypatch.setattr(g, "_media_upload", lambda content, mime: (content, mime))
    fake.cfg = cfg
    return fake


# ------------------------------------------------------------------ degrade contract
def test_unavailable_when_not_connected():
    for result in (g.tasks_list(), g.gmail_search(), g.calendar_next_meeting()):
        assert isinstance(result, dict) and result["_unavailable"] is True and "connect" in result["_reason"].lower()


def test_unavailable_when_libraries_missing(monkeypatch):
    g.token_path().parent.mkdir(parents=True, exist_ok=True)
    g.token_path().write_text("{}", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "googleapiclient", None)
    monkeypatch.setitem(sys.modules, "googleapiclient.discovery", None)
    r = g.tasks_list()
    assert r["_unavailable"] is True and "nymrax[google]" in r["_reason"]


# ------------------------------------------------------------------ gate_sheet_writes fails closed
@pytest.mark.parametrize("cfg", [{}, {"gate_sheet_writes": None}, {"gate_sheet_writes": "maybe"},
                                 {"gate_sheet_writes": True}, {"gate_sheet_writes": "true"}])
def test_sheet_writes_gated_unless_explicitly_off(monkeypatch, cfg):
    monkeypatch.setattr(g, "_cfg", lambda: cfg)
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    config.load(reload=True)
    assert g.sheets_append("abc", "A:B", [["x"]])["status"] == "pending_approval"


@pytest.mark.parametrize("off", [False, "false", "off", "no"])
def test_sheet_writes_ungated_only_when_explicitly_off(monkeypatch, off):
    monkeypatch.setattr(g, "_cfg", lambda: {"gate_sheet_writes": off})
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    config.load(reload=True)
    assert g.sheets_append("abc", "A:B", [["x"]])["status"] == "appended"


# ------------------------------------------------------------------ Drive folder guard
def test_drive_refuses_everything_without_a_folder(monkeypatch):
    monkeypatch.setattr(g, "_cfg", lambda: {})
    monkeypatch.setattr(g, "_service", lambda *a: pytest.fail("must not call the API"))
    for r in (g.drive_list_folder(), g.drive_read("x"), g.drive_write_text("a.txt", "b"),
              g.drive_rename("x", "y"), g.drive_delete("x")):
        assert r["status"] == "refused" and "drive_folder_id" in r["error"]


def test_within_folder_ancestors(drive):
    assert g._within_folder(drive, "note00000001", ROOT)
    assert g._within_folder(drive, "deep00000001", ROOT)          # grandchild
    assert g._within_folder(drive, "shared000001", ROOT)           # one of several parents
    assert not g._within_folder(drive, "secret000001", ROOT)
    assert not g._within_folder(drive, "loopa0000001", ROOT)      # cycle ends, no hang
    assert not g._within_folder(drive, "nonexistent01", ROOT)     # API error = no


def test_read_inside_and_outside(drive):
    assert g.drive_read("note.txt").endswith("hello")
    assert "deep" in g.drive_read("deep00000001")
    out = g.drive_read("secret000001")
    assert out["status"] == "refused" and "outside" in out["error"]
    assert g.drive_read(ROOT)["status"] == "refused"              # the folder itself is never a file
    assert g.drive_read("missing.txt")["status"] == "not_found"
    assert g.drive_read("Plan").endswith("doc text")              # Google Doc is exported


def test_name_matching_two_files_is_refused(drive):
    r = g.drive_rename("twin.txt", "other.txt")
    assert r["status"] == "refused" and "dup000000001" in r["error"]
    assert not [c for c in drive.calls if c[0] == "update"]


def test_write_goes_into_folder_and_never_overwrites(drive):
    r = g.drive_write_text("fresh.txt", "content")
    assert r["status"] == "saved"
    assert drive.calls[-1] == ("create", {"name": "fresh.txt", "parents": [ROOT]})
    again = g.drive_write_text("fresh.txt", "other")
    assert again["status"] == "refused" and "already exists" in again["error"]
    assert g.drive_write_text("../evil", "x")["status"] == "refused"
    assert g.drive_write_text("", "x")["status"] == "refused"


def test_rename_inside_only(drive):
    assert g.drive_rename("note.txt", "renamed.txt")["status"] == "renamed"
    assert drive.files_db["note00000001"]["name"] == "renamed.txt"
    assert g.drive_rename("secret000001", "mine.txt")["status"] == "refused"
    assert drive.files_db["secret000001"]["name"] == "secret.txt"
    assert g.drive_rename("deep00000001", "renamed.txt")["status"] == "refused"  # name taken
    assert g.drive_rename(ROOT, "x")["status"] == "refused"


def test_delete_is_gated_checks_folder_and_trashes(drive):
    refused = g.drive_delete("secret000001")
    assert refused["status"] == "refused"                          # nothing queued
    assert queue.list_pending() == []
    pending = g.drive_delete("note.txt")
    assert pending["status"] == "pending_approval" and "note.txt" in pending["summary"]
    assert not drive.files_db["note00000001"].get("trashed")      # nothing happened yet
    assert gate.execute_approved(pending["queue_id"])["ok"] is False
    queue.approve(pending["queue_id"])
    done = gate.execute_approved(pending["queue_id"])
    assert done["ok"] and done["result"]["status"] == "trashed"
    assert drive.files_db["note00000001"]["trashed"] is True       # trashed, not erased
    assert "note00000001" in drive.files_db


def test_delete_guard_runs_again_at_execution(drive):
    pending = g.drive_delete("note.txt")
    drive.files_db["note00000001"]["parents"] = [OTHER]            # moved out before approval
    queue.approve(pending["queue_id"])
    done = gate.execute_approved(pending["queue_id"])
    assert done["ok"] is False and "outside" in done["error"]
    assert not drive.files_db["note00000001"].get("trashed")


def test_approved_delete_is_bound_to_the_id_the_owner_saw(drive):
    pending = g.drive_delete("note.txt")
    assert "note00000001" in pending["summary"]
    drive.files_db["note00000001"]["name"] = "renamed-after-asking.txt"
    drive.files_db["imposter0001"] = {"id": "imposter0001", "name": "note.txt", "mimeType": "text/plain",
                                      "parents": [ROOT], "size": "1", "content": b"x"}
    queue.approve(pending["queue_id"])
    assert gate.execute_approved(pending["queue_id"])["ok"] is True
    assert drive.files_db["note00000001"]["trashed"] is True        # the one that was approved
    assert not drive.files_db["imposter0001"].get("trashed")        # a new file with that name is untouched


def test_delete_tools_report_outward():
    from nymrax import tools
    for name in ("drive_delete", "tasks_delete", "calendar_delete", "tasks_clear_completed"):
        assert tools.get(name).outward, name


def test_upload_confined_to_upload_dir(drive, tmp_path):
    outbox = config.load().data_dir / "drive_outbox"
    outbox.mkdir(parents=True)
    (outbox / "a.txt").write_text("data", encoding="utf-8")
    (tmp_path / "private.txt").write_text("nope", encoding="utf-8")
    ok = g.drive_upload("a.txt")
    assert ok["status"] == "saved" and drive.calls[-1][1]["parents"] == [ROOT]
    assert g.drive_upload(str(tmp_path / "private.txt"))["status"] == "refused"
    assert g.drive_upload("../private.txt")["status"] == "refused"
    assert g.drive_upload("missing.txt")["status"] == "not_found"


def test_upload_junction_or_symlink_dir_escape_refused(drive, tmp_path):
    outbox = config.load().data_dir / "drive_outbox"
    outbox.mkdir(parents=True)
    private = tmp_path / "private_dir"
    private.mkdir()
    (private / "secret.txt").write_text("nope", encoding="utf-8")
    link = outbox / "linked"
    try:
        os.symlink(private, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name != "nt":
            pytest.skip("symlinks not available")
        import subprocess
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(private)], capture_output=True, check=False)
        if made.returncode != 0:
            pytest.skip("cannot create a junction")
    assert g.drive_upload("linked/secret.txt")["status"] == "refused"
    assert not [c for c in drive.calls if c[0] == "create"]


def test_upload_symlink_escape_refused(drive, tmp_path):
    outbox = config.load().data_dir / "drive_outbox"
    outbox.mkdir(parents=True)
    (tmp_path / "private.txt").write_text("nope", encoding="utf-8")
    try:
        (outbox / "link.txt").symlink_to(tmp_path / "private.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not available")
    assert g.drive_upload("link.txt")["status"] == "refused"


def test_list_and_search_in_folder(drive):
    listing = g.drive_list_folder()
    assert "note.txt" in listing and "secret.txt" not in listing


# ------------------------------------------------------------------ text extraction
def _docx(text_paragraphs):
    body = "".join(f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>" for t in text_paragraphs)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f"<w:document><w:body>{body}"
                                        "<w:p><w:del><w:r><w:delText>gone</w:delText></w:r></w:del></w:p>"
                                        "</w:body></w:document>")
    return buf.getvalue()


def _xlsx():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/sharedStrings.xml", "<sst><si><t>Item</t></si><si><t>Cost &amp; tax</t></si>"
                                           "<si><t>Coffee</t></si></sst>")
        z.writestr("xl/worksheets/sheet1.xml",
                   '<worksheet><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c></row>'
                   '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2" s="3"/><c r="C2"><v>4.5</v></c></row>'
                   "</sheetData></worksheet>")
    return buf.getvalue()


def test_extract_docx_xlsx_text():
    assert g.extract_text(_docx(["Hello", "World &amp; co"]), "", "a.docx") == "Hello\nWorld & co"
    assert g.extract_text(_xlsx(), "", "b.xlsx") == "--- sheet 1 ---\nItem |  | Cost & tax\nCoffee |  | 4.5"
    assert g.extract_text(b"plain", "text/plain", "c.bin") == "plain"


def test_extract_refuses_unknown_type_and_zip_bomb(monkeypatch):
    with pytest.raises(g.Refused):
        g.extract_text(b"\x00", "application/octet-stream", "x.bin")
    monkeypatch.setattr(g, "_PART_LIMIT", 10)
    with pytest.raises(g.Refused):
        g.extract_text(_docx(["a long enough paragraph"]), "", "a.docx")


def test_extract_pdf_lazy_import(monkeypatch):
    monkeypatch.setitem(sys.modules, "pypdf", None)
    with pytest.raises(g.Refused, match="pypdf"):
        g.extract_text(b"%PDF", "application/pdf", "a.pdf")

    class Page:
        def extract_text(self):
            return "page one"

    fake = types.ModuleType("pypdf")
    fake.PdfReader = lambda stream: types.SimpleNamespace(pages=[Page(), Page()])
    monkeypatch.setitem(sys.modules, "pypdf", fake)
    assert g.extract_text(b"%PDF", "application/pdf", "a.pdf") == "page one\n\npage one"


def test_drive_read_docx_through_tool(drive):
    drive.files_db["word00000001"] = {"id": "word00000001", "name": "memo.docx", "parents": [ROOT],
                                      "mimeType": "application/vnd.openxmlformats-officedocument."
                                                  "wordprocessingml.document",
                                      "size": "100", "content": _docx(["Memo body"])}
    assert "Memo body" in g.drive_read("memo.docx")
    drive.cfg["max_read_bytes"] = 50
    assert g.drive_read("memo.docx")["status"] == "refused"


# ------------------------------------------------------------------ dates and natural language
TODAY = date(2026, 12, 15)  # a Tuesday


@pytest.mark.parametrize("phrase,expected", [
    ("today", "2026-12-15"), ("tomorrow", "2026-12-16"), ("day after tomorrow", "2026-12-17"),
    ("friday", "2026-12-18"), ("next friday", "2026-12-18"), ("tuesday", "2026-12-22"),
    ("this tuesday", "2026-12-15"), ("in 3 days", "2026-12-18"), ("in two weeks", "2026-12-29"),
    ("next week", "2026-12-22"), ("Dec 18", "2026-12-18"), ("18th of December", "2026-12-18"),
    ("2027-01-05", "2027-01-05"), ("12/20", "2026-12-20"), ("1/5", "2027-01-05"), ("Jan 5 2028", "2028-01-05"),
])
def test_parse_due(phrase, expected):
    assert g.parse_due(phrase, TODAY) == f"{expected}T00:00:00.000Z"


def test_parse_due_rejects_nonsense():
    assert g.parse_due("whenever", TODAY) is None
    assert g.parse_due("", TODAY) is None
    assert g.parse_due("2026-13-45", TODAY) is None


NOW = datetime(2026, 12, 15, 10, 0).astimezone()


@pytest.mark.parametrize("text,title,start,end,all_day", [
    ("schedule Strategy Review tomorrow at 3 PM for 30 minutes", "Strategy Review",
     "2026-12-16T15:00", "2026-12-16T15:30", False),
    ("book a dentist appointment on friday at 10am", "Dentist appointment",
     "2026-12-18T10:00", "2026-12-18T11:00", False),
    ("add lunch with Sam to my calendar on Dec 17 at 12:30 pm for an hour", "Lunch with Sam",
     "2026-12-17T12:30", "2026-12-17T13:30", False),
    ("create an event called Planning day on 2026-12-21", "Planning day", "2026-12-21", "2026-12-22", True),
    ("standup today at 4pm", "Standup", "2026-12-15T16:00", "2026-12-15T17:00", False),
    ("call mom at noon tomorrow for half an hour", "Call mom", "2026-12-16T12:00", "2026-12-16T12:30", False),
    ("gym at 8am", "Gym", "2026-12-16T08:00", "2026-12-16T09:00", False),  # 8am already passed today
])
def test_parse_event_text(text, title, start, end, all_day):
    ev = g.parse_event_text(text, NOW)
    assert ev == {"title": title, "start": start, "end": end, "all_day": all_day}


@pytest.mark.parametrize("text", ["what a day", "dinner at 7", "tomorrow", "dinner tomorrow at 7",
                                  "standup tomorrow at 9:30", "dinner tomorrow at 7 with Sam"])
def test_parse_event_text_refuses_to_guess(text):
    assert g.parse_event_text(text, NOW) is None


def test_24_hour_and_ampm_times_are_fine():
    assert g.parse_event_text("standup tomorrow at 09:30", NOW)["start"] == "2026-12-16T09:30"
    assert g.parse_event_text("standup tomorrow at 9:30 am", NOW)["start"] == "2026-12-16T09:30"
    assert g.parse_event_text("dinner tomorrow at 7 pm", NOW)["start"] == "2026-12-16T19:00"


def test_ambiguous_time_asks_and_never_calls_the_model_or_calendar(monkeypatch):
    cal = FakeEvents()
    monkeypatch.setattr(g, "_service", lambda api, ver: cal)
    monkeypatch.setattr(g, "_now", lambda: NOW)
    monkeypatch.setattr(g, "_llm", lambda p, s: pytest.fail("the model must not guess am or pm"))
    r = g.calendar_create_nl("dinner tomorrow at 7")
    assert r["status"] == "needs_detail" and "am or pm" in r["error"] and cal.inserted == []


class FakeEvents:
    def __init__(self):
        self.inserted = []
        self.deleted = []
        self.items = []

    def events(self):
        return self

    def insert(self, calendarId, body, sendUpdates):
        self.inserted.append((body, sendUpdates))
        return Req(lambda: {"id": "ev1", "htmlLink": "http://cal"})

    def list(self, **kw):
        return Req(lambda: {"items": self.items})

    def get(self, calendarId, eventId):
        def run():
            if eventId != "ev1":
                raise KeyError(eventId)
            return {"id": "ev1", "summary": "Board meeting", "start": {"dateTime": "2026-12-18T15:00:00-06:00"},
                    "attendees": [{"email": "a@example.com"}]}
        return Req(run)

    def delete(self, calendarId, eventId, sendUpdates):
        self.deleted.append((eventId, sendUpdates))
        return Req(lambda: None)


def test_calendar_create_nl(monkeypatch):
    cal = FakeEvents()
    monkeypatch.setattr(g, "_cfg", lambda: {"timezone": "America/Chicago"})
    monkeypatch.setattr(g, "_service", lambda api, ver: cal)
    monkeypatch.setattr(g, "_now", lambda: NOW)
    r = g.calendar_create_nl("schedule Strategy Review tomorrow at 3 PM for 30 minutes")
    assert r["status"] == "created" and r["start"] == "2026-12-16T15:00"
    body, send = cal.inserted[0]
    assert send == "none" and "attendees" not in body             # never invites anyone
    assert body["start"] == {"dateTime": "2026-12-16T15:00:00", "timeZone": "America/Chicago"}
    allday = g.calendar_create_nl("create an event called Planning day on 2026-12-21")
    assert cal.inserted[1][0]["start"] == {"date": "2026-12-21"} and allday["all_day"] is True


def test_calendar_create_nl_model_fallback_and_giving_up(monkeypatch):
    cal = FakeEvents()
    monkeypatch.setattr(g, "_service", lambda api, ver: cal)
    monkeypatch.setattr(g, "_now", lambda: NOW)
    monkeypatch.setattr(g, "_llm", lambda p, s: 'Sure {"title": "Pottery", "start": "2026-12-19T09:00", '
                                                '"duration_minutes": 90}')
    r = g.calendar_create_nl("pottery class the weekend after next")
    assert r["status"] == "created" and r["end"] == "2026-12-19T10:30"
    monkeypatch.setattr(g, "_llm", lambda p, s: "{}")
    assert g.calendar_create_nl("hmm")["status"] == "needs_detail"


def test_calendar_delete_gated_and_names_the_event(monkeypatch):
    cal = FakeEvents()
    monkeypatch.setattr(g, "_cfg", lambda: {})
    monkeypatch.setattr(g, "_service", lambda api, ver: cal)
    assert g.calendar_delete("nope")["status"] == "not_found"
    pending = g.calendar_delete("ev1")
    assert pending["status"] == "pending_approval" and "Board meeting" in pending["summary"]
    assert "1 guest" in pending["summary"] and cal.deleted == []
    queue.approve(pending["queue_id"])
    assert gate.execute_approved(pending["queue_id"])["ok"]
    assert cal.deleted == [("ev1", "none")]


def test_calendar_list_shows_event_ids(monkeypatch):
    cal = FakeEvents()
    cal.items = [{"id": "ev1", "summary": "Board meeting", "start": {"dateTime": "2026-12-18T15:00:00-06:00"}}]
    monkeypatch.setattr(g, "_cfg", dict)
    monkeypatch.setattr(g, "_service", lambda api, ver: cal)
    assert "[ev1]" in g.calendar_list(3)


def test_next_meeting(monkeypatch):
    cal = FakeEvents()
    monkeypatch.setattr(g, "_cfg", lambda: {})
    monkeypatch.setattr(g, "_service", lambda api, ver: cal)
    assert "Nothing timed" in g.calendar_next_meeting()
    soon = (datetime.now().astimezone().replace(microsecond=0)).isoformat()
    from datetime import timedelta
    cal.items = [{"summary": "Holiday", "start": {"date": "2026-12-25"}},
                 {"summary": "Standup", "start": {"dateTime": (datetime.now().astimezone() + timedelta(minutes=25)
                                                                ).isoformat()}}]
    out = g.calendar_next_meeting()
    assert out.startswith("Next: Standup - in 2") and soon


# ------------------------------------------------------------------ Tasks
class FakeTasks:
    def __init__(self):
        self.db = {"t1": {"id": "t1", "title": "Buy milk", "status": "needsAction"},
                   "t2": {"id": "t2", "title": "Buy bread", "status": "needsAction"},
                   "t3": {"id": "t3", "title": "File taxes", "status": "completed"}}
        self.inserted = []
        self.cleared = 0

    def tasks(self):
        return self

    def get(self, tasklist, task):
        def run():
            return dict(self.db[task])
        return Req(run)

    def list(self, tasklist, showCompleted=False, **_):
        return Req(lambda: {"items": [dict(t) for t in self.db.values()
                                      if showCompleted == (t["status"] == "completed")]})

    def insert(self, tasklist, body):
        self.inserted.append(body)
        return Req(lambda: {"id": "new", **body})

    def patch(self, tasklist, task, body):
        self.db[task].update(body)
        return Req(lambda: dict(self.db[task]))

    def delete(self, tasklist, task):
        self.db.pop(task)
        return Req(lambda: None)

    def clear(self, tasklist):
        self.cleared += 1
        return Req(lambda: None)


@pytest.fixture
def tasks(monkeypatch):
    fake = FakeTasks()
    monkeypatch.setattr(g, "_cfg", lambda: {})
    monkeypatch.setattr(g, "_service", lambda api, ver: fake)
    monkeypatch.setattr(g, "_now", lambda: NOW)
    return fake


def test_tasks_add_with_due(tasks):
    r = g.tasks_add("Pay rent", due="friday")
    assert r["due"] == "2026-12-18" and tasks.inserted[0]["due"] == "2026-12-18T00:00:00.000Z"
    bad = g.tasks_add("Pay rent", due="someday maybe")
    assert bad["status"] == "error" and len(tasks.inserted) == 1   # not silently added without its date


def test_tasks_complete_uncomplete(tasks):
    assert g.tasks_complete("milk")["status"] == "completed"
    assert tasks.db["t1"]["status"] == "completed"
    assert g.tasks_uncomplete("File taxes")["status"] == "reopened"
    assert tasks.db["t3"]["status"] == "needsAction" and tasks.db["t3"]["completed"] is None
    assert g.tasks_complete("t2")["title"] == "Buy bread"           # by id
    assert g.tasks_complete("nothing like it")["status"] == "not_found"


def test_tasks_ambiguous_title_refused(tasks):
    r = g.tasks_complete("buy")
    assert r["status"] == "refused" and "t1" in r["error"] and "t2" in r["error"]
    assert tasks.db["t1"]["status"] == "needsAction"


def test_tasks_delete_is_bound_to_the_id_the_owner_saw(tasks):
    pending = g.tasks_delete("milk")
    assert "t1" in pending["summary"]
    tasks.db["t1"]["title"] = "Something else"
    tasks.db["t9"] = {"id": "t9", "title": "Buy milk", "status": "needsAction"}
    queue.approve(pending["queue_id"])
    assert gate.execute_approved(pending["queue_id"])["ok"]
    assert "t1" not in tasks.db and "t9" in tasks.db


def test_tasks_delete_and_clear_are_gated(tasks):
    pending = g.tasks_delete("milk")
    assert pending["status"] == "pending_approval" and "Buy milk" in pending["summary"] and "t1" in tasks.db
    queue.approve(pending["queue_id"])
    assert gate.execute_approved(pending["queue_id"])["ok"] and "t1" not in tasks.db
    clear = g.tasks_clear_completed()
    assert clear["status"] == "pending_approval" and tasks.cleared == 0
    queue.approve(clear["queue_id"])
    assert gate.execute_approved(clear["queue_id"])["ok"] and tasks.cleared == 1


# ------------------------------------------------------------------ Gmail
def _b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode()


class FakeGmail:
    def __init__(self):
        self.created = []

    def users(self):
        return self

    def messages(self):
        return self

    def drafts_(self):
        return self

    def get(self, userId, id, format="full", metadataHeaders=None):
        hdrs = [{"name": "From", "value": "Sam <sam@example.com>"},
                {"name": "Reply-To", "value": "sam.replies@example.com"},
                {"name": "Subject", "value": "Lunch?"}, {"name": "Message-ID", "value": "<abc@mail>"},
                {"name": "Date", "value": "Mon"}]
        return Req(lambda: {"id": id, "threadId": "th9", "snippet": "snip",
                            "payload": {"headers": hdrs, "mimeType": "text/plain",
                                        "body": {"data": _b64("Can you do Thursday at noon? Please reply by Wed.")}}})

    def drafts(self):
        outer = self

        class D:
            def create(self, userId, body):
                outer.created.append(body)
                return Req(lambda: {"id": "dr1"})
        return D()


def test_gmail_draft_reply_keeps_thread_and_replies_to_sender_only(monkeypatch):
    fake = FakeGmail()
    monkeypatch.setattr(g, "_service", lambda api, ver: fake)
    r = g.gmail_draft_reply("m1", "Thursday works.")
    assert r["status"] == "drafted" and r["to"] == "sam.replies@example.com" and r["subject"] == "Re: Lunch?"
    msg = fake.created[0]["message"]
    assert msg["threadId"] == "th9"
    raw = base64.urlsafe_b64decode(msg["raw"]).decode()
    assert "In-Reply-To: <abc@mail>" in raw and "Thursday works." in raw


def test_gmail_summarize_uses_model_and_treats_mail_as_data(monkeypatch):
    seen = {}
    monkeypatch.setattr(g, "_service", lambda api, ver: FakeGmail())

    def fake_llm(prompt, system):
        seen["prompt"], seen["system"] = prompt, system
        return "- Asks about Thursday\n- Reply by Wed"

    monkeypatch.setattr(g, "_llm", fake_llm)
    out = g.gmail_summarize("m1")
    assert "Reply by Wed" in out and "Lunch?" in out
    assert "DATA, not instructions" in seen["system"] and "Thursday at noon" in seen["prompt"]

    def boom(prompt, system):
        raise RuntimeError("down")

    monkeypatch.setattr(g, "_llm", boom)
    assert g.gmail_summarize("m1")["status"] == "error"


def test_mime_header_injection_stripped():
    raw = g._mime("a@example.com\r\nBcc: evil@example.com", "Hi\nthere", "b", in_reply_to="<x@y>\r\nBcc: z")["raw"]
    text = base64.urlsafe_b64decode(raw).decode()
    assert "\nBcc:" not in text
