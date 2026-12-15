"""Google Workspace: Gmail, Calendar, Drive, Sheets and Tasks through YOUR OWN OAuth client.

Setup in short: create an OAuth "Desktop app" client in your own Google Cloud project, download its
JSON, save it as ``<NYMRAX_HOME>/google_client_secret.json``, then run ``nymrax connect google``
(which calls :func:`authorize`). The sign-in token is stored in ``<data_dir>/google_token.json``.
Full steps: docs/integrations/google.md

Approval policy (what is "outward"):
* ``gmail_send``                      always gated (``send_message``): mail leaves your account.
* ``calendar_create`` WITH attendees  gated (``send_message``): Google emails the invitees.
* ``calendar_create`` without guests  NOT gated: it only changes your own calendar and is easy to undo.
* ``sheets_append``                   gated by default (``other``): the sheet may be shared with
                                      others. Set ``integrations.google.gate_sheet_writes: false``
                                      to let it append without asking.
* ``gmail_draft``, ``tasks_add`` and every read tool are not gated (nothing leaves your accounts).
"""
from __future__ import annotations

import base64
import os
import re
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from .. import config
from ..approvals.gate import requires_approval
from ..tools import tool
from .base import Integration

DEFAULT_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/tasks",
]

INTEGRATION = Integration(
    name="google",
    label="Google Workspace (Gmail, Calendar, Drive, Sheets, Tasks)",
    category="google",
    description=("Read and search your mail, draft or send email (send needs your approval), view and add "
                 "calendar events, search Drive, read and append to Sheets, and manage Google Tasks. "
                 "Uses an OAuth client you create in your own Google Cloud project."),
    secrets=(),  # no env secrets: the client JSON is a file and the token is created by sign-in
    pip_extra="google",
    settings={
        "enabled": False,
        "client_secret_file": "",   # empty = <NYMRAX_HOME>/google_client_secret.json
        "scopes": list(DEFAULT_SCOPES),
        "calendar_id": "primary",
        "tasklist_id": "@default",
        "timezone": "",             # IANA name like "America/Chicago"; empty = this computer's zone
        "gate_sheet_writes": True,
    },
    docs="integrations/google.md",
)


# ------------------------------------------------------------------ config and credentials
def _cfg() -> dict[str, Any]:
    return config.load().integration("google")


def _demo() -> bool:
    return config.load().demo


def client_secret_path() -> Path:
    raw = str(_cfg().get("client_secret_file") or "").strip()
    return Path(raw).expanduser() if raw else config.home() / "google_client_secret.json"


def token_path() -> Path:
    return config.load().data_dir / "google_token.json"


def _scopes() -> list[str]:
    return list(_cfg().get("scopes") or DEFAULT_SCOPES)


def authorize() -> Path:
    """Run the one-time browser sign-in and store the token. Used by ``nymrax connect google``."""
    secret = client_secret_path()
    if not secret.exists():
        raise FileNotFoundError(
            f"Google client file not found at {secret}. Download the OAuth Desktop client JSON "
            "(see docs/integrations/google.md) and save it there, or set integrations.google.client_secret_file.")
    from google_auth_oauthlib.flow import InstalledAppFlow  # lazy: needs nymrax[google]

    flow = InstalledAppFlow.from_client_secrets_file(str(secret), _scopes())
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
    return _save_token(creds)


def nymrax_google_auth() -> Path:
    """Alias of :func:`authorize`."""
    return authorize()


def _save_token(creds: Any) -> Path:
    path = token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(creds.to_json(), encoding="utf-8")
    try:
        os.chmod(path, 0o600)  # no-op on Windows, protective elsewhere
    except OSError:
        pass
    return path


def _credentials() -> Any:
    path = token_path()
    if not path.exists():
        raise RuntimeError("Google is not connected yet. Run: nymrax connect google")
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    creds = Credentials.from_authorized_user_file(str(path), _scopes())
    if not creds.valid:
        if creds.refresh_token:
            creds.refresh(Request())
            _save_token(creds)
        else:
            raise RuntimeError("Google token expired and cannot refresh. Run: nymrax connect google")
    return creds


def _service(api: str, version: str) -> Any:
    from googleapiclient.discovery import build  # lazy: needs nymrax[google]

    return build(api, version, credentials=_credentials(), cache_discovery=False)


# ------------------------------------------------------------------ helpers
def _clean_header(value: str) -> str:
    return re.sub(r"[\r\n]+", " ", value or "").strip()


def _header(headers: list[dict[str, str]], name: str) -> str:
    for h in headers or []:
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


def _body_text(payload: dict[str, Any]) -> str:
    """Prefer text/plain; fall back to tag-stripped text/html."""
    plain: list[str] = []
    html: list[str] = []

    def walk(part: dict[str, Any]) -> None:
        mime = part.get("mimeType", "")
        data = (part.get("body") or {}).get("data")
        if data and mime == "text/plain":
            plain.append(_decode(data))
        elif data and mime == "text/html":
            html.append(_decode(data))
        for sub in part.get("parts") or []:
            walk(sub)

    walk(payload)
    if plain:
        return "\n".join(plain).strip()
    text = re.sub(r"<(script|style).*?</\1>", " ", "\n".join(html), flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def _mime(to: str, subject: str, body: str) -> dict[str, str]:
    msg = EmailMessage()
    msg["To"] = _clean_header(to)
    msg["Subject"] = _clean_header(subject)
    msg.set_content(body)
    return {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}


def _when(value: str) -> dict[str, str]:
    """Turn an ISO date or datetime into a Calendar API start/end object."""
    value = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return {"date": value}
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    tz = str(_cfg().get("timezone") or "").strip()
    if dt.tzinfo is None and tz:
        return {"dateTime": dt.isoformat(), "timeZone": tz}
    if dt.tzinfo is None:
        dt = dt.astimezone()  # attach this computer's local offset
    return {"dateTime": dt.isoformat()}


def _fmt_event(ev: dict[str, Any]) -> str:
    start = ev.get("start", {})
    when = start.get("dateTime") or start.get("date") or "?"
    if "T" in when:
        when = when.replace("T", " ")[:16]
    where = f" @ {ev['location']}" if ev.get("location") else ""
    return f"{when}  {ev.get('summary', '(no title)')}{where}"


# ------------------------------------------------------------------ demo data
_DEMO_MAIL = [
    {"id": "demo1", "from": "Sam Rivera <sam@example.com>", "subject": "Lunch Thursday?",
     "date": "Mon, 14 Dec 2026 09:12", "snippet": "Are you free around noon on Thursday?"},
    {"id": "demo2", "from": "Billing <billing@example.com>", "subject": "Your invoice is ready",
     "date": "Mon, 14 Dec 2026 08:01", "snippet": "Invoice 1042 for $39.00 is attached."},
    {"id": "demo3", "from": "Dana Lee <dana@example.com>", "subject": "Notes from the call",
     "date": "Sun, 13 Dec 2026 17:45", "snippet": "Thanks for your time today. Next steps below."},
]


# ------------------------------------------------------------------ Gmail
def _mail_args(text: str, m: re.Match[str]) -> dict[str, Any]:
    return {"query": "is:unread in:inbox" if "unread" in text.lower() else "in:inbox", "max_results": 5}


@tool("gmail_search",
      "Search Gmail and list matching messages (from, subject, date, id). Args: query (Gmail search syntax, "
      "e.g. 'is:unread' or 'from:sam'), max_results (default 5).",
      integration="google",
      triggers=(r"\b(?:check|read|show|open)\s+(?:my\s+)?(?:e-?mails?|inbox)\b",
                r"\bunread\s+(?:e-?mails?|messages)\b",
                r"\bany\s+new\s+(?:e-?mails?|messages)\b"),
      args_from_text=_mail_args)
def gmail_search(query: str = "is:unread in:inbox", max_results: int = 5) -> str:
    max_results = max(1, min(int(max_results), 25))
    if _demo():
        rows = [f"[{m['id']}] {m['date']}  {m['from']}  -  {m['subject']}" for m in _DEMO_MAIL[:max_results]]
        return f"{len(rows)} message(s) for '{query}' (demo data):\n" + "\n".join(rows)
    svc = _service("gmail", "v1")
    refs = svc.users().messages().list(userId="me", q=query, maxResults=max_results).execute().get("messages", [])
    if not refs:
        return f"No messages found for '{query}'."
    rows = []
    for ref in refs:
        msg = svc.users().messages().get(userId="me", id=ref["id"], format="metadata",
                                         metadataHeaders=["From", "Subject", "Date"]).execute()
        h = msg.get("payload", {}).get("headers", [])
        rows.append(f"[{msg['id']}] {_header(h, 'Date')}  {_header(h, 'From')}  -  {_header(h, 'Subject')}")
    return f"{len(rows)} message(s) for '{query}':\n" + "\n".join(rows)


@tool("gmail_read", "Read one Gmail message in full (headers and text). Args: message_id (from gmail_search).",
      integration="google")
def gmail_read(message_id: str) -> str:
    if _demo():
        m = next((x for x in _DEMO_MAIL if x["id"] == message_id), _DEMO_MAIL[0])
        return (f"From: {m['from']}\nSubject: {m['subject']}\nDate: {m['date']}\n\n"
                f"{m['snippet']}\n\n(demo data)")
    msg = _service("gmail", "v1").users().messages().get(userId="me", id=message_id, format="full").execute()
    payload = msg.get("payload", {})
    h = payload.get("headers", [])
    body = _body_text(payload) or msg.get("snippet", "")
    return (f"From: {_header(h, 'From')}\nTo: {_header(h, 'To')}\nSubject: {_header(h, 'Subject')}\n"
            f"Date: {_header(h, 'Date')}\n\n{body[:8000]}")


@tool("gmail_draft",
      "Save an email as a DRAFT in Gmail (does not send it). Args: to, subject, body.",
      integration="google")
def gmail_draft(to: str, subject: str, body: str) -> dict[str, Any]:
    if _demo():
        return {"status": "drafted", "draft_id": "demo-draft-1", "to": to, "subject": subject, "demo": True}
    draft = _service("gmail", "v1").users().drafts().create(
        userId="me", body={"message": _mime(to, subject, body)}).execute()
    return {"status": "drafted", "draft_id": draft.get("id"), "to": to, "subject": subject}


@tool("gmail_send", "Send an email from your Gmail. Needs your approval first. Args: to, subject, body.",
      integration="google")
@requires_approval("send_message", summary=lambda to, subject, **_: f"Send email to {to}: {subject[:80]}")
def gmail_send(to: str, subject: str, body: str) -> dict[str, Any]:
    if _demo():
        return {"status": "sent", "message_id": "demo-sent-1", "to": to, "demo": True}
    sent = _service("gmail", "v1").users().messages().send(userId="me", body=_mime(to, subject, body)).execute()
    return {"status": "sent", "message_id": sent.get("id"), "to": to}


# ------------------------------------------------------------------ Calendar
def _cal_args(text: str, m: re.Match[str]) -> dict[str, Any]:
    low = text.lower()
    if "week" in low:
        return {"days": 7}
    if "tomorrow" in low:
        return {"days": 2}
    return {"days": 1}


@tool("calendar_list", "List upcoming calendar events. Args: days (how many days ahead, default 1 = today).",
      integration="google",
      triggers=(r"\bwhat'?s\s+on\s+my\s+(?:calendar|schedule)\b", r"\bmy\s+(?:schedule|calendar|agenda)\b",
                r"\bany\s+(?:meetings|events)\s+(?:today|tomorrow|this week)\b"),
      args_from_text=_cal_args)
def calendar_list(days: int = 1) -> str:
    days = max(1, min(int(days), 60))
    if _demo():
        today = datetime.now().strftime("%Y-%m-%d")
        return (f"Next {days} day(s) (demo data):\n{today} 09:30  Team stand-up\n"
                f"{today} 13:00  Lunch with Sam @ Corner Cafe\n{today} 16:00  Dentist")
    now = datetime.now().astimezone()
    cal_id = _cfg().get("calendar_id") or "primary"
    items = _service("calendar", "v3").events().list(
        calendarId=cal_id, timeMin=now.isoformat(), timeMax=(now + timedelta(days=days)).isoformat(),
        singleEvents=True, orderBy="startTime", maxResults=50).execute().get("items", [])
    if not items:
        return f"Nothing on the calendar for the next {days} day(s)."
    return f"Next {days} day(s):\n" + "\n".join(_fmt_event(e) for e in items)


def _insert_event(summary: str, start: str, end: str, attendees: list[str] | None, description: str) -> dict[str, Any]:
    if _demo():
        return {"status": "created", "event_id": "demo-event-1", "summary": summary,
                "attendees": attendees or [], "demo": True}
    body: dict[str, Any] = {"summary": summary, "description": description,
                            "start": _when(start), "end": _when(end)}
    if attendees:
        body["attendees"] = [{"email": a} for a in attendees]
    ev = _service("calendar", "v3").events().insert(
        calendarId=_cfg().get("calendar_id") or "primary", body=body,
        sendUpdates="all" if attendees else "none").execute()
    return {"status": "created", "event_id": ev.get("id"), "link": ev.get("htmlLink"), "summary": summary}


@requires_approval("send_message",
                   summary=lambda summary, start, attendees, **_: f"Create event '{summary[:60]}' at {start} "
                                                                  f"and invite {', '.join(attendees or [])}")
def _calendar_invite(summary: str, start: str, end: str, attendees: list[str], description: str = "") -> dict[str, Any]:
    return _insert_event(summary, start, end, attendees, description)


@tool("calendar_create",
      "Create a calendar event. Args: summary, start and end (ISO, like 2026-12-18T15:00 or 2026-12-18), "
      "attendees (optional list of emails), description (optional). With attendees it needs your approval "
      "because Google emails them; without attendees it only changes your own calendar.",
      integration="google")
def calendar_create(summary: str, start: str, end: str, attendees: list[str] | None = None,
                    description: str = "") -> dict[str, Any]:
    if attendees:
        return _calendar_invite(summary, start, end, list(attendees), description)
    return _insert_event(summary, start, end, None, description)


# ------------------------------------------------------------------ Drive
@tool("drive_search",
      "Search Google Drive by file name or text. Args: query (plain words).", integration="google")
def drive_search(query: str) -> str:
    if _demo():
        return ("2 file(s) (demo data):\nBudget 2027 (spreadsheet)  https://docs.google.com/spreadsheets/d/demo1\n"
                "Project plan (document)  https://docs.google.com/document/d/demo2")
    safe = query.replace("\\", "\\\\").replace("'", "\\'")
    res = _service("drive", "v3").files().list(
        q=f"fullText contains '{safe}' and trashed = false", pageSize=10,
        fields="files(id,name,mimeType,webViewLink,modifiedTime)").execute().get("files", [])
    if not res:
        return f"No Drive files found for '{query}'."
    kind = lambda mt: mt.rsplit(".", 1)[-1].replace("google-apps.", "") if mt else "file"  # noqa: E731
    return f"{len(res)} file(s):\n" + "\n".join(
        f"{f['name']} ({kind(f.get('mimeType', ''))})  {f.get('webViewLink', '')}  [{f['id']}]" for f in res)


# ------------------------------------------------------------------ Sheets
@tool("sheets_read",
      "Read cells from a Google Sheet. Args: spreadsheet_id (the long id in its URL), range (like 'Sheet1!A1:D20').",
      integration="google")
def sheets_read(spreadsheet_id: str, range: str) -> str:  # noqa: A002 - "range" matches the Sheets API
    if _demo():
        return "Item | Cost\nCoffee | 4.50\nTrain pass | 82.00\n(demo data)"
    vals = _service("sheets", "v4").spreadsheets().values().get(
        spreadsheetId=spreadsheet_id, range=range).execute().get("values", [])
    if not vals:
        return "No data in that range."
    return "\n".join(" | ".join(str(c) for c in row) for row in vals)


def _append_rows(spreadsheet_id: str, range: str, rows: list[list[Any]]) -> dict[str, Any]:  # noqa: A002
    if _demo():
        return {"status": "appended", "rows": len(rows), "demo": True}
    res = _service("sheets", "v4").spreadsheets().values().append(
        spreadsheetId=spreadsheet_id, range=range, valueInputOption="USER_ENTERED",
        insertDataOption="INSERT_ROWS", body={"values": rows}).execute()
    return {"status": "appended", "rows": len(rows), "updated_range": res.get("updates", {}).get("updatedRange")}


@requires_approval("other", summary=lambda spreadsheet_id, range, rows, **_: f"Append {len(rows)} row(s) to sheet "
                                                                          f"{spreadsheet_id[:12]} {range}")
def _sheets_append_gated(spreadsheet_id: str, range: str, rows: list[list[Any]]) -> dict[str, Any]:  # noqa: A002
    return _append_rows(spreadsheet_id, range, rows)


@tool("sheets_append",
      "Add rows to the end of a Google Sheet. Args: spreadsheet_id, range (like 'Sheet1!A:D'), rows (list of lists). "
      "Append only, never overwrites. Needs approval unless gate_sheet_writes is off.",
      integration="google")
def sheets_append(spreadsheet_id: str, range: str, rows: list[list[Any]]) -> dict[str, Any]:  # noqa: A002
    if not rows:
        return {"status": "nothing to append", "rows": 0}
    if _cfg().get("gate_sheet_writes"):
        return _sheets_append_gated(spreadsheet_id, range, rows)
    return _append_rows(spreadsheet_id, range, rows)


# ------------------------------------------------------------------ Tasks
@tool("tasks_list", "List your open Google Tasks.", integration="google",
      triggers=(r"\bmy\s+(?:to-?do|tasks?)(?:\s+list)?\b", r"\bwhat\s+(?:do\s+i|should\s+i)\s+(?:have|need)\s+to\s+do\b"))
def tasks_list() -> str:
    if _demo():
        return "3 open task(s) (demo data):\n- Renew car registration\n- Send invoice 1042\n- Book dentist (follow up)"
    items = _service("tasks", "v1").tasks().list(
        tasklist=_cfg().get("tasklist_id") or "@default", showCompleted=False, maxResults=50).execute().get("items", [])
    if not items:
        return "No open tasks."
    lines = []
    for t in items:
        due = f" (due {t['due'][:10]})" if t.get("due") else ""
        lines.append(f"- {t.get('title', '(untitled)')}{due}")
    return f"{len(lines)} open task(s):\n" + "\n".join(lines)


@tool("tasks_add", "Add a Google Task. Args: title, notes (optional).", integration="google")
def tasks_add(title: str, notes: str = "") -> dict[str, Any]:
    if _demo():
        return {"status": "added", "task_id": "demo-task-1", "title": title, "demo": True}
    body: dict[str, Any] = {"title": title}
    if notes:
        body["notes"] = notes
    t = _service("tasks", "v1").tasks().insert(tasklist=_cfg().get("tasklist_id") or "@default", body=body).execute()
    return {"status": "added", "task_id": t.get("id"), "title": title}


# ------------------------------------------------------------------ health
def health() -> tuple[bool, str]:
    if not client_secret_path().exists() and not token_path().exists():
        return False, f"no client file at {client_secret_path()} (see docs/integrations/google.md)"
    if not token_path().exists():
        return False, "not signed in yet: run `nymrax connect google`"
    try:
        _credentials()
    except ImportError:
        return False, 'Google libraries missing: pip install "nymrax[google]"'
    except Exception as exc:
        return False, f"token problem: {exc}"
    return True, "token valid"
