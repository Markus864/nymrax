"""YouTube through the official Data API v3: upload videos and Shorts, list your videos,
read stats, read comments, reply to comments.

Sign in once with ``nymrax connect youtube`` (Google OAuth, a one-time browser approval).
Uploads and replies are outward actions, so they wait in the approval queue.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .. import config
from ..approvals.gate import requires_approval
from ..tools import tool
from . import _social_common as sc
from .base import Integration, Secret

INTEGRATION = Integration(
    name="youtube",
    label="YouTube (Data API v3)",
    category="social",
    description="Upload videos and Shorts, list your videos, read stats and comments, reply to comments. "
                "Uploads and replies wait for your approval.",
    secrets=(
        Secret("YOUTUBE_CLIENT_ID", "Google OAuth client ID (Desktop app)",
               "https://console.cloud.google.com/apis/credentials"),
        Secret("YOUTUBE_CLIENT_SECRET", "Google OAuth client secret",
               "https://console.cloud.google.com/apis/credentials"),
    ),
    pip_extra="social",
    settings={
        "enabled": False,
        "privacy": "private",        # private | unlisted | public. Start private, flip to public when happy.
        "category_id": "28",         # 28 = Science & Technology, 22 = People & Blogs, 27 = Education
        "made_for_kids": False,
        "default_tags": [],
        "redirect_port": 8765,
        "max_upload_mb": 2048,
    },
    docs="integrations/social.md#youtube",
    paid=False,
)

API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
TOKEN_URL = "https://oauth2.googleapis.com/token"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
SCOPES = ("https://www.googleapis.com/auth/youtube.upload "
          "https://www.googleapis.com/auth/youtube.force-ssl "
          "https://www.googleapis.com/auth/youtube.readonly")
CHUNK = 8 * 1024 * 1024  # must be a multiple of 256 KiB
PRIVACY = {"private", "unlisted", "public"}


# ---------------------------------------------------------------- auth

def connect(platform: str = "youtube", manual: bool = False, show: Any = print) -> dict[str, Any]:
    """Run the Google sign-in (browser + local redirect on 127.0.0.1) and store the token."""
    keys = sc.require_secrets("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET")
    port = int(config.load().integration("youtube").get("redirect_port", 8765))
    redirect = sc.redirect_uri(port)
    verifier, challenge = sc.pkce_pair()
    state = sc.new_state()
    from urllib.parse import urlencode
    url = AUTH_URL + "?" + urlencode({
        "client_id": keys["YOUTUBE_CLIENT_ID"], "redirect_uri": redirect, "response_type": "code",
        "scope": SCOPES, "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256",
    })
    params = sc.browser_sign_in(url, port=port, state=state, manual=manual, show=show)
    data = sc.request_json("POST", TOKEN_URL, data={
        "code": params["code"], "client_id": keys["YOUTUBE_CLIENT_ID"],
        "client_secret": keys["YOUTUBE_CLIENT_SECRET"], "redirect_uri": redirect,
        "grant_type": "authorization_code", "code_verifier": verifier,
    }, hide=keys.values())
    if "refresh_token" not in data:
        raise sc.SocialError("Google did not return a refresh token. Remove Nymrax at "
                             "https://myaccount.google.com/permissions and connect again.")
    sc.save_token("youtube", sc.with_expiry(
        {"access_token": data["access_token"], "refresh_token": data["refresh_token"],
         "scope": data.get("scope", "")}, data.get("expires_in")))
    return {"ok": True, "platform": "youtube", "note": "Connected. Token saved under the Nymrax data folder."}


def _access_token() -> str:
    tok = sc.load_token("youtube")
    if not tok.get("refresh_token"):
        raise sc.SocialError("YouTube is not connected. Run: nymrax connect youtube")
    if tok.get("access_token") and not sc.expired(tok):
        return str(tok["access_token"])
    keys = sc.require_secrets("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET")
    data = sc.request_json("POST", TOKEN_URL, data={
        "client_id": keys["YOUTUBE_CLIENT_ID"], "client_secret": keys["YOUTUBE_CLIENT_SECRET"],
        "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"},
        hide=[*keys.values(), tok["refresh_token"]])
    tok = sc.with_expiry({**tok, "access_token": data["access_token"]}, data.get("expires_in"))
    sc.save_token("youtube", tok)
    return str(tok["access_token"])


def _hdr() -> dict[str, str]:
    return {"Authorization": f"Bearer {_access_token()}"}


def _get(path: str, **params: Any) -> dict[str, Any]:
    return sc.request_json("GET", f"{API}/{path}", headers=_hdr(), params=params)


# ---------------------------------------------------------------- helpers

def _ids(text: str) -> list[str]:
    return [i for i in re.split(r"[\s,]+", text or "") if i]


def _row(item: dict[str, Any]) -> dict[str, Any]:
    st = item.get("statistics", {})
    sn = item.get("snippet", {})
    return {"id": item.get("id"), "title": sn.get("title"), "published": sn.get("publishedAt"),
            "url": f"https://youtu.be/{item.get('id')}",
            "metrics": {"views": st.get("viewCount"), "likes": st.get("likeCount"),
                        "comments": st.get("commentCount")}}


_DEMO_VIDEOS = [
    {"id": "demo_vid_001", "title": "Demo: how to start a latch", "published": "2026-01-02T12:00:00Z",
     "url": "https://youtu.be/demo_vid_001", "metrics": {"views": "1240", "likes": "88", "comments": "9"}},
    {"id": "demo_vid_002", "title": "Demo: a Short about fuses", "published": "2026-01-05T12:00:00Z",
     "url": "https://youtu.be/demo_vid_002", "metrics": {"views": "5310", "likes": "402", "comments": "31"}},
]


# ---------------------------------------------------------------- read tools

@tool("youtube_my_videos", "List your latest YouTube uploads with views, likes, comments. Args: limit (default 10).",
      integration="youtube",
      triggers=(r"\b(?:my|latest|recent)\s+youtube\s+(?:videos|uploads|shorts)\b",))
def youtube_my_videos(limit: int = 10) -> dict[str, Any]:
    limit = max(1, min(int(limit), 50))
    if sc.is_demo():
        return {"ok": True, "demo": True, "videos": _DEMO_VIDEOS[:limit]}
    try:
        ch = _get("channels", part="contentDetails", mine="true")
        uploads = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
        items = _get("playlistItems", part="contentDetails", playlistId=uploads, maxResults=limit).get("items", [])
        ids = ",".join(i["contentDetails"]["videoId"] for i in items)
        vids = _get("videos", part="snippet,statistics", id=ids).get("items", []) if ids else []
    except (sc.SocialError, KeyError, IndexError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "videos": [_row(v) for v in vids]}


@tool("youtube_stats", "Stats (views, likes, comments) for one or more YouTube video ids. Args: video_ids (comma separated).",
      integration="youtube",
      triggers=(r"\byoutube\s+(?:stats|analytics)\b(?:\s+(?:for|on)\s+(?P<ids>[\w,\- ]+))?",),
      args_from_text=lambda text, m: {"video_ids": (m.groupdict().get("ids") or "").strip()} if m.groupdict().get("ids") else {})
def youtube_stats(video_ids: str = "") -> dict[str, Any]:
    ids = _ids(video_ids)
    if sc.is_demo():
        return {"ok": True, "demo": True, "videos": _DEMO_VIDEOS if not ids else
                [dict(_DEMO_VIDEOS[0], id=i, url=f"https://youtu.be/{i}") for i in ids]}
    if not ids:
        return youtube_my_videos(10)
    try:
        items = _get("videos", part="snippet,statistics", id=",".join(ids[:50])).get("items", [])
    except sc.SocialError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "videos": [_row(v) for v in items]}


@tool("youtube_comments", "Read recent comments on a video (or your whole channel if no id). Args: video_id, limit.",
      integration="youtube",
      triggers=(r"\b(?:new|recent|latest)\s+youtube\s+comments\b",))
def youtube_comments(video_id: str = "", limit: int = 20) -> dict[str, Any]:
    limit = max(1, min(int(limit), 100))
    if sc.is_demo():
        return {"ok": True, "demo": True, "comments": [
            {"comment_id": "demo_cmt_1", "video_id": video_id or "demo_vid_001", "author": "A Viewer",
             "text": "Great explanation, thank you!", "likes": 3, "replies": 0}]}
    try:
        params: dict[str, Any] = {"part": "snippet", "maxResults": limit, "order": "time", "textFormat": "plainText"}
        if video_id:
            params["videoId"] = video_id
        else:
            ch = _get("channels", part="id", mine="true")
            params["allThreadsRelatedToChannelId"] = ch["items"][0]["id"]
        items = _get("commentThreads", **params).get("items", [])
    except (sc.SocialError, KeyError, IndexError) as exc:
        return {"ok": False, "error": str(exc)}
    out = []
    for t in items:
        top = t["snippet"]["topLevelComment"]
        s = top["snippet"]
        out.append({"comment_id": top["id"], "video_id": s.get("videoId"), "author": s.get("authorDisplayName"),
                    "text": s.get("textDisplay"), "likes": s.get("likeCount", 0),
                    "replies": t["snippet"].get("totalReplyCount", 0)})
    return {"ok": True, "comments": out}


# ---------------------------------------------------------------- outward tools

def _upload_summary(path: str, title: str, privacy: str = "", short: bool = False, **_: Any) -> str:
    return f"Upload to YouTube ({privacy or 'default privacy'}{', Short' if short else ''}): \"{title}\" from {Path(path).name}"


@tool("youtube_upload",
      "Upload a video or Short to YouTube. Args: path, title, description, tags (list), privacy "
      "(private|unlisted|public), short (true for vertical Shorts), thumbnail_path. Needs approval.",
      integration="youtube")
@requires_approval("post_content", summary=_upload_summary)
def youtube_upload(path: str, title: str, description: str = "", tags: list[str] | None = None,
                   privacy: str = "", short: bool = False, thumbnail_path: str = "") -> dict[str, Any]:
    cfg = config.load().integration("youtube")
    privacy = (privacy or cfg.get("privacy") or "private").lower()
    if privacy not in PRIVACY:
        raise ValueError(f"privacy must be one of {sorted(PRIVACY)}")
    title = sc.clip(title, 100) or "Untitled"
    description = description or ""
    tags = list(tags or []) + [t for t in (cfg.get("default_tags") or []) if t not in (tags or [])]
    if short and "#shorts" not in (title + description).lower():
        description = (description + "\n\n#Shorts").strip()
    if sc.is_demo():
        vid = sc.demo_id("yt")
        return {"ok": True, "demo": True, "video_id": vid, "url": f"https://youtu.be/{vid}", "privacy": privacy}
    video = sc.check_media(path, "video", float(cfg.get("max_upload_mb", 2048)))
    if thumbnail_path:
        sc.check_media(thumbnail_path, "image", 2)

    body = {"snippet": {"title": title, "description": description[:5000], "tags": tags[:30],
                        "categoryId": str(cfg.get("category_id", "28"))},
            "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": bool(cfg.get("made_for_kids", False)),
                       "embeddable": True}}
    size = video.stat().st_size
    init = sc.request("POST", UPLOAD, params={"uploadType": "resumable", "part": "snippet,status"},
                      headers={**_hdr(), "X-Upload-Content-Type": sc.mime_for(video),
                               "X-Upload-Content-Length": str(size), "Content-Type": "application/json; charset=UTF-8"},
                      json=body, retries=2)
    session = init.headers.get("Location")
    if not session:
        raise sc.SocialError("YouTube did not return an upload address")
    result: dict[str, Any] = {}
    with video.open("rb") as fh:
        sent = 0
        while sent < size:
            chunk = fh.read(CHUNK)
            end = sent + len(chunk) - 1
            resp = sc.request("PUT", session, data=chunk, ok_statuses=(308,), retries=3, timeout=300,
                              headers={"Content-Length": str(len(chunk)),
                                       "Content-Range": f"bytes {sent}-{end}/{size}"})
            sent += len(chunk)
            if resp.status_code in (200, 201):
                result = resp.json()
                break
    vid = result.get("id")
    if not vid:
        raise sc.SocialError("upload finished but YouTube returned no video id; check YouTube Studio before retrying")
    out: dict[str, Any] = {"ok": True, "video_id": vid, "url": f"https://youtu.be/{vid}", "privacy": privacy}
    if thumbnail_path:
        try:
            thumb = sc.check_media(thumbnail_path, "image", 2)
            sc.request("POST", "https://www.googleapis.com/upload/youtube/v3/thumbnails/set",
                       params={"videoId": vid}, headers={**_hdr(), "Content-Type": sc.mime_for(thumb)},
                       data=thumb.read_bytes())
            out["thumbnail"] = "set"
        except (sc.SocialError, sc.MediaError) as exc:
            out["thumbnail"] = f"not set: {exc}"
    out["note"] = ("If the video shows as locked/private, your API project may not be audited yet; "
                   "see docs/integrations/social.md#youtube.")
    return out


@tool("youtube_reply_comment", "Reply to a YouTube comment. Args: comment_id (the top-level comment id), text. Needs approval.",
      integration="youtube")
@requires_approval("send_message", summary=lambda comment_id, text, **_: f"Reply on YouTube to {comment_id}: {sc.summarize_text(text)}")
def youtube_reply_comment(comment_id: str, text: str) -> dict[str, Any]:
    if not text.strip():
        raise ValueError("reply text is empty")
    if sc.is_demo():
        return {"ok": True, "demo": True, "reply_id": sc.demo_id("ytc")}
    data = sc.request_json("POST", f"{API}/comments", params={"part": "snippet"}, headers=_hdr(), retries=1,
                           json={"snippet": {"parentId": comment_id, "textOriginal": sc.clip(text, 10000)}})
    return {"ok": True, "reply_id": data.get("id")}


def health() -> tuple[bool, str]:
    tok = sc.load_token("youtube")
    if not tok.get("refresh_token"):
        return False, "not connected. Run: nymrax connect youtube"
    ch = _get("channels", part="snippet", mine="true")
    items = ch.get("items") or []
    return bool(items), (f"channel: {items[0]['snippet']['title']}" if items else "no channel on this Google account")
