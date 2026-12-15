"""TikTok through the official Content Posting API and Display API.

Upload a video file as a direct post (or as a draft in your TikTok app inbox), read your video stats.
Run ``nymrax connect tiktok`` once. Posting waits in the approval queue.

Important: until TikTok audits your app, every direct post is forced to "only me" (private).
See docs/integrations/social.md#tiktok for the audit steps.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from .. import config
from ..approvals.gate import requires_approval
from ..tools import tool
from . import _social_common as sc
from .base import Integration, Secret

INTEGRATION = Integration(
    name="tiktok",
    label="TikTok (Content Posting API)",
    category="social",
    description="Upload a video to TikTok (direct post or draft in your app) and read your video stats. "
                "Posting waits for your approval. Unaudited apps can only post privately.",
    secrets=(
        Secret("TIKTOK_CLIENT_KEY", "TikTok app client key", "https://developers.tiktok.com/apps/"),
        Secret("TIKTOK_CLIENT_SECRET", "TikTok app client secret", "https://developers.tiktok.com/apps/"),
    ),
    pip_extra="social",
    settings={
        "enabled": False,
        "mode": "direct",              # direct = post now (needs video.publish) | inbox = draft in your TikTok app (needs video.upload)
        "privacy": "SELF_ONLY",        # SELF_ONLY | MUTUAL_FOLLOW_FRIENDS | FOLLOWER_OF_CREATOR | PUBLIC_TO_EVERYONE
        "redirect_port": 8770,
        "redirect_uri": "",            # set this to a registered https address if TikTok rejects http://127.0.0.1
        "disable_comment": False,
        "disable_duet": False,
        "disable_stitch": False,
        "max_video_mb": 1024,
        "poll_seconds": 6,
        "poll_tries": 30,
    },
    docs="integrations/social.md#tiktok",
    paid=False,
)

BASE = "https://open.tiktokapis.com"
AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
SCOPES = "user.info.basic,user.info.stats,video.publish,video.upload,video.list"
PRIVACY = {"SELF_ONLY", "MUTUAL_FOLLOW_FRIENDS", "FOLLOWER_OF_CREATOR", "PUBLIC_TO_EVERYONE"}
SINGLE_MAX = 64 * sc.MB
CHUNK = 32 * sc.MB


def _cfg() -> dict[str, Any]:
    return config.load().integration("tiktok")


def connect(platform: str = "tiktok", manual: bool = False, show: Any = print) -> dict[str, Any]:
    from urllib.parse import urlencode
    keys = sc.require_secrets("TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET")
    cfg = _cfg()
    port = int(cfg.get("redirect_port", 8770))
    custom = str(cfg.get("redirect_uri") or "")
    redirect = custom or sc.redirect_uri(port)
    manual = manual or bool(custom)  # a hosted https redirect cannot reach our local server
    verifier, challenge = sc.pkce_pair()
    state = sc.new_state()
    url = AUTH_URL + "?" + urlencode({
        "client_key": keys["TIKTOK_CLIENT_KEY"], "scope": SCOPES, "response_type": "code",
        "redirect_uri": redirect, "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
    params = sc.browser_sign_in(url, port=port, state=state, manual=manual, show=show)
    d = sc.request_json("POST", f"{BASE}/v2/oauth/token/", hide=list(keys.values()), data={
        "client_key": keys["TIKTOK_CLIENT_KEY"], "client_secret": keys["TIKTOK_CLIENT_SECRET"],
        "code": params["code"], "grant_type": "authorization_code", "redirect_uri": redirect,
        "code_verifier": verifier})
    if "access_token" not in d:
        raise sc.SocialError(f"TikTok sign-in failed: {d.get('error_description') or d.get('error') or 'no token returned'}")
    tok = sc.with_expiry({"access_token": d["access_token"], "refresh_token": d.get("refresh_token", ""),
                          "open_id": d.get("open_id", ""), "scope": d.get("scope", "")}, d.get("expires_in"))
    sc.save_token("tiktok", tok)
    return {"ok": True, "platform": "tiktok", "scope": d.get("scope", "")}


def _access() -> str:
    tok = sc.load_token("tiktok")
    if not tok.get("access_token"):
        raise sc.SocialError("TikTok is not connected. Run: nymrax connect tiktok")
    if not sc.expired(tok):
        return str(tok["access_token"])
    if not tok.get("refresh_token"):
        raise sc.SocialError("TikTok token expired. Run: nymrax connect tiktok")
    keys = sc.require_secrets("TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET")
    d = sc.request_json("POST", f"{BASE}/v2/oauth/token/", hide=[*keys.values(), tok["refresh_token"]], data={
        "client_key": keys["TIKTOK_CLIENT_KEY"], "client_secret": keys["TIKTOK_CLIENT_SECRET"],
        "grant_type": "refresh_token", "refresh_token": tok["refresh_token"]})
    if "access_token" not in d:
        raise sc.SocialError("TikTok refresh failed. Run: nymrax connect tiktok")
    new = sc.with_expiry({**tok, "access_token": d["access_token"],
                          "refresh_token": d.get("refresh_token", tok["refresh_token"])}, d.get("expires_in"))
    sc.save_token("tiktok", new)
    return str(new["access_token"])


def _api(method: str, path: str, *, retries: int = 3, params: dict[str, Any] | None = None,
         json: Any = None) -> dict[str, Any]:
    tok = _access()
    d = sc.request_json(method, f"{BASE}{path}", hide=[tok], retries=retries, params=params, json=json,
                        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=UTF-8"})
    err = d.get("error") or {}
    if err and err.get("code") not in (None, "ok"):
        raise sc.SocialError(f"TikTok error {err.get('code')}: {err.get('message', '')}")
    return d.get("data", d)


# ---------------------------------------------------------------- stats

@tool("tiktok_stats", "Views, likes, comments and shares on your latest TikTok videos, plus follower count. Args: limit (default 10).",
      integration="tiktok", triggers=(r"\btiktok\s+(?:video\s+)?(?:stats|analytics|views)\b",))
def tiktok_stats(limit: int = 10) -> dict[str, Any]:
    limit = max(1, min(int(limit), 20))
    if sc.is_demo():
        return {"ok": True, "demo": True, "followers": 940, "videos": [
            {"id": "demo_tt_1", "title": "Demo clip about relays", "url": "https://www.tiktok.com/@demo/video/1",
             "metrics": {"views": 7200, "likes": 510, "comments": 33, "shares": 18}}][:limit]}
    try:
        out: dict[str, Any] = {"ok": True}
        try:
            u = _api("GET", "/v2/user/info/", params={"fields": "display_name,follower_count,likes_count,video_count"})
            out["followers"] = (u.get("user") or {}).get("follower_count")
        except sc.SocialError:
            pass  # user.info.stats not granted
        vids = _api("POST", "/v2/video/list/", params={
            "fields": "id,title,view_count,like_count,comment_count,share_count,share_url,create_time"},
            json={"max_count": limit}).get("videos", [])
    except sc.SocialError as exc:
        return {"ok": False, "error": str(exc)}
    out["videos"] = [{"id": v["id"], "title": sc.clip(v.get("title", ""), 60), "url": v.get("share_url"),
                      "published": v.get("create_time"),
                      "metrics": {"views": v.get("view_count"), "likes": v.get("like_count"),
                                  "comments": v.get("comment_count"), "shares": v.get("share_count")}} for v in vids]
    return out


# ---------------------------------------------------------------- upload

def _plan_chunks(size: int) -> tuple[int, int]:
    """Return (chunk_size, total_chunks) following TikTok's rules: single chunk up to 64 MB,
    otherwise equal chunks with the last one absorbing the remainder."""
    if size <= SINGLE_MAX:
        return size, 1
    return CHUNK, size // CHUNK


@tool("tiktok_post_video",
      "Upload a video file to TikTok. Args: path, title (caption with hashtags, up to 2200 characters), "
      "privacy (SELF_ONLY|MUTUAL_FOLLOW_FRIENDS|FOLLOWER_OF_CREATOR|PUBLIC_TO_EVERYONE), mode (direct|inbox). Needs approval.",
      integration="tiktok")
@requires_approval("post_content", summary=lambda path="", title="", privacy="", mode="", **_:
                   f"TikTok {mode or 'default mode'} post ({privacy or 'default privacy'}) from {Path(path).name}: {sc.summarize_text(title)}")
def tiktok_post_video(path: str, title: str = "", privacy: str = "", mode: str = "") -> dict[str, Any]:
    cfg = _cfg()
    mode = (mode or cfg.get("mode") or "direct").lower()
    privacy = (privacy or cfg.get("privacy") or "SELF_ONLY").upper()
    if mode not in ("direct", "inbox"):
        raise ValueError("mode must be direct or inbox")
    if privacy not in PRIVACY:
        raise ValueError(f"privacy must be one of {sorted(PRIVACY)}")
    if sc.is_demo():
        return {"ok": True, "demo": True, "publish_id": sc.demo_id("v_pub"), "status": "PUBLISH_COMPLETE",
                "privacy": "SELF_ONLY" if mode == "direct" else None, "mode": mode}
    video = sc.check_media(path, "video", float(cfg.get("max_video_mb", 1024)))
    size = video.stat().st_size
    chunk, total = _plan_chunks(size)
    source = {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk, "total_chunk_count": total}

    if mode == "direct":
        info = _api("POST", "/v2/post/publish/creator_info/query/")
        allowed = info.get("privacy_level_options") or []
        if allowed and privacy not in allowed:
            raise sc.SocialError(f"TikTok only allows {allowed} for this account right now (unaudited apps: SELF_ONLY)")
        post_info = {"title": sc.clip(title, 2200), "privacy_level": privacy,
                     "disable_comment": bool(cfg.get("disable_comment", False)),
                     "disable_duet": bool(cfg.get("disable_duet", False)),
                     "disable_stitch": bool(cfg.get("disable_stitch", False))}
        init = _api("POST", "/v2/post/publish/video/init/", retries=1, json={"post_info": post_info, "source_info": source})
    else:
        init = _api("POST", "/v2/post/publish/inbox/video/init/", retries=1, json={"source_info": source})
    upload_url, publish_id = init.get("upload_url"), init.get("publish_id")
    if not upload_url or not publish_id:
        raise sc.SocialError("TikTok did not return an upload address")

    with video.open("rb") as fh:
        for i in range(total):
            start = i * chunk
            length = chunk if i < total - 1 else size - start
            data = fh.read(length)
            sc.request("PUT", upload_url, data=data, retries=3, timeout=600, ok_statuses=(206,), headers={
                "Content-Type": sc.mime_for(video), "Content-Length": str(len(data)),
                "Content-Range": f"bytes {start}-{start + len(data) - 1}/{size}"})

    status = ""
    for _ in range(int(cfg.get("poll_tries", 30))):
        st = _api("POST", "/v2/post/publish/status/fetch/", json={"publish_id": publish_id})
        status = st.get("status", "")
        if status in ("PUBLISH_COMPLETE", "SEND_TO_USER_INBOX"):
            return {"ok": True, "publish_id": publish_id, "status": status, "mode": mode,
                    "post_ids": st.get("publicaly_available_post_id") or st.get("publicly_available_post_id") or [],
                    "note": "Draft is in your TikTok app inbox." if mode == "inbox" else
                            f"Posted with privacy {privacy}. Unaudited apps always post as SELF_ONLY."}
        if status == "FAILED":
            raise sc.SocialError(f"TikTok rejected the video: {st.get('fail_reason', 'unknown reason')}")
        time.sleep(float(cfg.get("poll_seconds", 6)))
    return {"ok": True, "publish_id": publish_id, "status": status or "PROCESSING", "mode": mode,
            "note": "Still processing at TikTok. Check your TikTok app in a few minutes."}


def health() -> tuple[bool, str]:
    u = _api("GET", "/v2/user/info/", params={"fields": "display_name"})
    return True, f"signed in as {(u.get('user') or {}).get('display_name', 'unknown')}"
