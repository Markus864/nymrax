"""Facebook Pages and Instagram (professional accounts) through the official Meta Graph API.

Facebook: text, link, photo, video and Reel posts to a Page you manage, comment replies, stats.
Instagram: image, carousel and Reel publishing, comment replies, stats.

Every post, reply and delete waits in the approval queue. Instagram and Reels pull media
from a public https address, so host the file somewhere public first.
Run ``nymrax connect meta`` once to sign in with Facebook and store a Page token.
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
    name="meta",
    label="Meta (Facebook Page + Instagram)",
    category="social",
    description="Post to a Facebook Page and an Instagram professional account, reply to comments, "
                "read post stats. Everything outward waits for your approval.",
    secrets=(
        Secret("META_APP_ID", "Meta app ID (only needed for `nymrax connect meta`)",
               "https://developers.facebook.com/apps/", optional=True),
        Secret("META_APP_SECRET", "Meta app secret (only needed for `nymrax connect meta`)",
               "https://developers.facebook.com/apps/", optional=True),
        Secret("META_PAGE_ACCESS_TOKEN", "Page access token (skip if you use `nymrax connect meta`)",
               "https://developers.facebook.com/tools/explorer/", optional=True),
    ),
    pip_extra="social",
    settings={
        "enabled": False,
        "graph_version": "v23.0",
        "page_id": "",        # your Facebook Page id
        "ig_user_id": "",     # your Instagram professional account id (linked to the Page)
        "redirect_port": 8766,
        "max_video_mb": 1024,
        "max_image_mb": 8,
        "poll_seconds": 10,
        "poll_tries": 30,
    },
    docs="integrations/social.md#meta-facebook-page-and-instagram",
    paid=False,
)

CAPTION_MAX = 2200  # Instagram caption limit


def _cfg() -> dict[str, Any]:
    return config.load().integration("meta")


def _graph() -> str:
    return f"https://graph.facebook.com/{_cfg().get('graph_version', 'v23.0')}"


def _ids() -> tuple[str, str]:
    stored = sc.load_token("meta")
    cfg = _cfg()
    return (str(cfg.get("page_id") or stored.get("page_id") or ""),
            str(cfg.get("ig_user_id") or stored.get("ig_user_id") or ""))


def _token() -> str:
    tok = config.secret("META_PAGE_ACCESS_TOKEN") or str(sc.load_token("meta").get("page_access_token") or "")
    if not tok:
        raise sc.SocialError("Meta is not connected. Run: nymrax connect meta (or set META_PAGE_ACCESS_TOKEN)")
    return tok


def _need(which: str) -> str:
    page, ig = _ids()
    val = page if which == "page" else ig
    if not val:
        key = "page_id" if which == "page" else "ig_user_id"
        raise sc.SocialError(f"{key} is not set. Add it under integrations.meta in config.yaml or run: nymrax connect meta")
    return val


def _call(method: str, path: str, *, retries: int = 3, timeout: float = 60, **fields: Any) -> dict[str, Any]:
    tok = _token()
    url = path if path.startswith("http") else f"{_graph()}/{path}"
    files = fields.pop("files", None)
    params = {"access_token": tok}
    kw: dict[str, Any] = {"hide": [tok], "retries": retries, "timeout": timeout}
    if method == "GET":
        params.update({k: v for k, v in fields.items() if v is not None})
        kw["params"] = params
    elif method == "DELETE":
        kw["params"] = params
    else:
        kw["data"] = {**{k: v for k, v in fields.items() if v is not None}, "access_token": tok}
        if files:
            kw["files"] = files
    data = sc.request_json(method, url, **kw)
    if isinstance(data, dict) and data.get("error"):
        raise sc.SocialError(sc.scrub(f"Graph error: {data['error']}", tok))
    return data


# ---------------------------------------------------------------- connect

def connect(platform: str = "meta", manual: bool = False, show: Any = print) -> dict[str, Any]:
    """Sign in with Facebook, then store a never-expiring Page token plus the Page and Instagram ids."""
    from urllib.parse import urlencode
    keys = sc.require_secrets("META_APP_ID", "META_APP_SECRET")
    cfg = _cfg()
    port = int(cfg.get("redirect_port", 8766))
    redirect = sc.redirect_uri(port)
    ver = cfg.get("graph_version", "v23.0")
    scopes = ",".join([
        "pages_show_list", "pages_read_engagement", "pages_manage_posts", "pages_manage_engagement",
        "read_insights", "instagram_basic", "instagram_content_publish", "instagram_manage_comments",
        "instagram_manage_insights", "business_management"])
    state = sc.new_state()
    url = f"https://www.facebook.com/{ver}/dialog/oauth?" + urlencode({
        "client_id": keys["META_APP_ID"], "redirect_uri": redirect, "state": state,
        "scope": scopes, "response_type": "code"})
    params = sc.browser_sign_in(url, port=port, state=state, manual=manual, show=show)
    hide = list(keys.values())
    short = sc.request_json("GET", f"https://graph.facebook.com/{ver}/oauth/access_token", params={
        "client_id": keys["META_APP_ID"], "client_secret": keys["META_APP_SECRET"],
        "redirect_uri": redirect, "code": params["code"]}, hide=hide)
    long = sc.request_json("GET", f"https://graph.facebook.com/{ver}/oauth/access_token", params={
        "grant_type": "fb_exchange_token", "client_id": keys["META_APP_ID"],
        "client_secret": keys["META_APP_SECRET"], "fb_exchange_token": short["access_token"]}, hide=hide)
    user_tok = long["access_token"]
    pages = sc.request_json("GET", f"https://graph.facebook.com/{ver}/me/accounts", params={
        "fields": "id,name,access_token,instagram_business_account", "access_token": user_tok},
        hide=[*hide, user_tok]).get("data", [])
    if not pages:
        raise sc.SocialError("this Facebook login manages no Pages. Use an account that is an admin of your Page.")
    wanted = str(cfg.get("page_id") or "")
    page = next((p for p in pages if p["id"] == wanted), None) if wanted else (pages[0] if len(pages) == 1 else None)
    if page is None:
        names = ", ".join(f"{p['name']} ({p['id']})" for p in pages)
        raise sc.SocialError(f"more than one Page found: {names}. Put the one you want in integrations.meta.page_id and run connect again.")
    ig = (page.get("instagram_business_account") or {}).get("id", "")
    sc.save_token("meta", {"page_access_token": page["access_token"], "page_id": page["id"],
                           "page_name": page["name"], "ig_user_id": ig})
    return {"ok": True, "platform": "meta", "page": page["name"], "instagram_linked": bool(ig),
            "note": "" if ig else "No Instagram professional account is linked to this Page yet."}


# ---------------------------------------------------------------- Facebook reads

def _demo_posts(kind: str) -> list[dict[str, Any]]:
    return [{"id": f"demo_{kind}_1", "title": "Demo post about a sensor swap", "url": "https://example.com/demo1",
             "metrics": {"reactions": 42, "comments": 6, "shares": 3}},
            {"id": f"demo_{kind}_2", "title": "Demo carousel", "url": "https://example.com/demo2",
             "metrics": {"reactions": 130, "comments": 11, "shares": 9}}]


@tool("facebook_stats", "Reactions, comments and shares on your latest Facebook Page posts. Args: limit (default 10).",
      integration="meta", triggers=(r"\bfacebook\s+(?:post\s+)?(?:stats|insights|analytics|engagement)\b",))
def facebook_stats(limit: int = 10) -> dict[str, Any]:
    limit = max(1, min(int(limit), 50))
    if sc.is_demo():
        return {"ok": True, "demo": True, "posts": _demo_posts("fb")[:limit]}
    try:
        page = _need("page")
        rows = _call("GET", f"{page}/published_posts", limit=limit, fields=(
            "id,created_time,message,permalink_url,shares,"
            "reactions.summary(true).limit(0),comments.summary(true).limit(0)")).get("data", [])
    except sc.SocialError as exc:
        return {"ok": False, "error": str(exc)}
    posts = [{"id": r["id"], "title": sc.clip(r.get("message", ""), 60), "url": r.get("permalink_url"),
              "published": r.get("created_time"),
              "metrics": {"reactions": ((r.get("reactions") or {}).get("summary") or {}).get("total_count"),
                          "comments": ((r.get("comments") or {}).get("summary") or {}).get("total_count"),
                          "shares": (r.get("shares") or {}).get("count", 0)}} for r in rows]
    return {"ok": True, "posts": posts}


@tool("instagram_stats", "Likes and comments on your latest Instagram posts, plus follower count. Args: limit (default 10).",
      integration="meta", triggers=(r"\binstagram\s+(?:post\s+)?(?:stats|insights|analytics|engagement)\b",))
def instagram_stats(limit: int = 10) -> dict[str, Any]:
    limit = max(1, min(int(limit), 50))
    if sc.is_demo():
        return {"ok": True, "demo": True, "followers": 1280, "posts": [
            dict(p, metrics={"likes": p["metrics"]["reactions"], "comments": p["metrics"]["comments"]})
            for p in _demo_posts("ig")[:limit]]}
    try:
        ig = _need("ig")
        acct = _call("GET", ig, fields="username,followers_count,media_count")
        rows = _call("GET", f"{ig}/media", limit=limit,
                     fields="id,caption,media_type,permalink,timestamp,like_count,comments_count").get("data", [])
    except sc.SocialError as exc:
        return {"ok": False, "error": str(exc)}
    posts = [{"id": r["id"], "title": sc.clip(r.get("caption", ""), 60), "url": r.get("permalink"),
              "published": r.get("timestamp"), "type": r.get("media_type"),
              "metrics": {"likes": r.get("like_count"), "comments": r.get("comments_count")}} for r in rows]
    return {"ok": True, "account": acct.get("username"), "followers": acct.get("followers_count"), "posts": posts}


# ---------------------------------------------------------------- Facebook outward

@tool("facebook_post",
      "Post to your Facebook Page. Args: message, link (optional), image_path or image_url (optional). Needs approval.",
      integration="meta")
@requires_approval("post_content", summary=lambda message="", image_path="", image_url="", link="", **_:
                   f"Facebook Page post{' with photo' if image_path or image_url else ''}: {sc.summarize_text(message)}")
def facebook_post(message: str = "", link: str = "", image_path: str = "", image_url: str = "") -> dict[str, Any]:
    if not (message or link or image_path or image_url):
        raise ValueError("nothing to post")
    if sc.is_demo():
        return {"ok": True, "demo": True, "post_id": sc.demo_id("fbpost"), "url": "https://www.facebook.com/demo"}
    page = _need("page")
    cfg = _cfg()
    if image_path:
        img = sc.check_media(image_path, "image", float(cfg.get("max_image_mb", 8)))
        with img.open("rb") as fh:
            d = _call("POST", f"{page}/photos", retries=1, timeout=300, message=message,
                      files={"source": (img.name, fh, sc.mime_for(img))})
    elif image_url:
        d = _call("POST", f"{page}/photos", retries=1, url=sc.check_public_url(image_url), message=message)
    else:
        d = _call("POST", f"{page}/feed", retries=1, message=message, link=link or None)
    pid = d.get("post_id") or d.get("id", "")
    return {"ok": True, "post_id": pid, "url": f"https://www.facebook.com/{pid}" if pid else ""}


def _video_summary(path: str = "", caption: str = "", reel: bool = True, **_: Any) -> str:
    return f"Facebook {'Reel' if reel else 'video'} from {Path(path).name}: {sc.summarize_text(caption)}"


@tool("facebook_post_video",
      "Post a video file to your Facebook Page, as a Reel (vertical, up to 90 s) or a normal video. "
      "Args: path, caption, reel (default true). Needs approval.", integration="meta")
@requires_approval("post_content", summary=_video_summary)
def facebook_post_video(path: str, caption: str = "", reel: bool = True) -> dict[str, Any]:
    if sc.is_demo():
        vid = sc.demo_id("fbvid")
        return {"ok": True, "demo": True, "video_id": vid, "url": f"https://www.facebook.com/reel/{vid}"}
    cfg = _cfg()
    page = _need("page")
    video = sc.check_media(path, "video", float(cfg.get("max_video_mb", 1024)))
    if not reel:
        with video.open("rb") as fh:
            d = _call("POST", f"{page}/videos", retries=1, timeout=900, description=caption,
                      files={"source": (video.name, fh, sc.mime_for(video))})
        vid = str(d.get("id", ""))
        return {"ok": bool(vid), "video_id": vid, "url": f"https://www.facebook.com/{page}/videos/{vid}"}
    tok = _token()
    start = _call("POST", f"{page}/video_reels", retries=2, upload_phase="start")
    vid = str(start.get("video_id") or "")
    if not vid:
        raise sc.SocialError("Facebook did not start the Reel upload")
    upload_url = str(start.get("upload_url") or f"https://rupload.facebook.com/video-upload/{vid}")
    if not upload_url.startswith("https://rupload.facebook.com/"):
        upload_url = f"https://rupload.facebook.com/video-upload/{vid}"
    size = video.stat().st_size
    with video.open("rb") as fh:
        up = sc.request_json("POST", upload_url, data=fh, retries=1, timeout=900, hide=[tok], headers={
            "Authorization": f"OAuth {tok}", "offset": "0", "file_size": str(size)})
    if not up.get("success"):
        raise sc.SocialError("Reel upload was not accepted")
    fin = _call("POST", f"{page}/video_reels", retries=1, video_id=vid, upload_phase="finish",
                video_state="PUBLISHED", description=caption)
    out = {"ok": bool(fin.get("success")), "video_id": vid, "url": f"https://www.facebook.com/reel/{vid}", "state": "processing"}
    for _ in range(int(cfg.get("poll_tries", 30))):
        time.sleep(float(cfg.get("poll_seconds", 10)))
        try:
            st = _call("GET", vid, fields="status,permalink_url")
        except sc.SocialError:
            continue
        state = (st.get("status") or {}).get("video_status", "")
        out["state"] = state or out["state"]
        if st.get("permalink_url"):
            link = st["permalink_url"]
            out["url"] = link if link.startswith("http") else "https://www.facebook.com" + link
        if state in ("ready", "error"):
            break
    return out


@tool("facebook_reply_comment", "Reply to a comment on your Facebook Page. Args: comment_id, text. Needs approval.",
      integration="meta")
@requires_approval("send_message", summary=lambda comment_id, text, **_: f"Facebook reply to {comment_id}: {sc.summarize_text(text)}")
def facebook_reply_comment(comment_id: str, text: str) -> dict[str, Any]:
    if not text.strip():
        raise ValueError("reply text is empty")
    if sc.is_demo():
        return {"ok": True, "demo": True, "reply_id": sc.demo_id("fbc")}
    d = _call("POST", f"{comment_id}/comments", retries=1, message=text)
    return {"ok": True, "reply_id": d.get("id")}


@tool("facebook_delete_post", "Delete one of your Facebook Page posts. Args: post_id. Needs approval.", integration="meta")
@requires_approval("post_content", summary=lambda post_id, **_: f"DELETE Facebook post {post_id}")
def facebook_delete_post(post_id: str) -> dict[str, Any]:
    if sc.is_demo():
        return {"ok": True, "demo": True, "deleted": post_id}
    d = _call("DELETE", post_id, retries=1)
    return {"ok": bool(d.get("success")), "deleted": post_id}


# ---------------------------------------------------------------- Instagram outward

def _wait_container(cid: str) -> None:
    cfg = _cfg()
    status = ""
    for _ in range(int(cfg.get("poll_tries", 30))):
        s = _call("GET", cid, fields="status_code,status")
        status = s.get("status_code", "")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise sc.SocialError(f"Instagram could not process the media ({status}): {s.get('status', '')}")
        time.sleep(float(cfg.get("poll_seconds", 10)))
    raise sc.SocialError(f"Instagram media not ready in time (last state {status or 'unknown'})")


def _publish_container(ig: str, cid: str) -> dict[str, Any]:
    _wait_container(cid)
    pub = _call("POST", f"{ig}/media_publish", retries=1, creation_id=cid)  # never retry: could double post
    mid = pub.get("id", "")
    link = ""
    try:
        link = _call("GET", mid, fields="permalink").get("permalink", "")
    except sc.SocialError:
        pass
    return {"ok": bool(mid), "media_id": mid, "url": link}


@tool("instagram_post_image",
      "Publish one image to Instagram. Args: image_url (public https JPEG), caption. Needs approval.", integration="meta")
@requires_approval("post_content", summary=lambda image_url="", caption="", **_: f"Instagram image post: {sc.summarize_text(caption)}")
def instagram_post_image(image_url: str, caption: str = "") -> dict[str, Any]:
    if sc.is_demo():
        return {"ok": True, "demo": True, "media_id": sc.demo_id("igmedia"), "url": "https://www.instagram.com/p/demo/"}
    ig = _need("ig")
    c = _call("POST", f"{ig}/media", retries=2, image_url=sc.check_public_url(image_url), caption=sc.clip(caption, CAPTION_MAX))
    return _publish_container(ig, c["id"])


@tool("instagram_post_carousel",
      "Publish a swipeable carousel of 2 to 10 images to Instagram. Args: image_urls (list of public https JPEGs), caption. Needs approval.",
      integration="meta")
@requires_approval("post_content", summary=lambda image_urls=(), caption="", **_: f"Instagram carousel ({len(image_urls)} slides): {sc.summarize_text(caption)}")
def instagram_post_carousel(image_urls: list[str], caption: str = "") -> dict[str, Any]:
    if not 2 <= len(image_urls) <= 10:
        raise ValueError("a carousel needs 2 to 10 images")
    if sc.is_demo():
        return {"ok": True, "demo": True, "media_id": sc.demo_id("igcar"), "slides": len(image_urls),
                "url": "https://www.instagram.com/p/demo/"}
    ig = _need("ig")
    children = []
    for u in image_urls:
        ch = _call("POST", f"{ig}/media", retries=2, image_url=sc.check_public_url(u), is_carousel_item="true")
        children.append(ch["id"])
    for cid in children:
        _wait_container(cid)
    parent = _call("POST", f"{ig}/media", retries=2, media_type="CAROUSEL",
                   children=",".join(children), caption=sc.clip(caption, CAPTION_MAX))
    out = _publish_container(ig, parent["id"])
    out["slides"] = len(children)
    return out


@tool("instagram_post_reel",
      "Publish a Reel to Instagram. Args: video_url (public https MP4, vertical, 3 to 90 s), caption, share_to_feed (default true). Needs approval.",
      integration="meta")
@requires_approval("post_content", summary=lambda video_url="", caption="", **_: f"Instagram Reel: {sc.summarize_text(caption)}")
def instagram_post_reel(video_url: str, caption: str = "", share_to_feed: bool = True) -> dict[str, Any]:
    if sc.is_demo():
        return {"ok": True, "demo": True, "media_id": sc.demo_id("igreel"), "url": "https://www.instagram.com/reel/demo/"}
    ig = _need("ig")
    c = _call("POST", f"{ig}/media", retries=2, media_type="REELS", video_url=sc.check_public_url(video_url),
              caption=sc.clip(caption, CAPTION_MAX), share_to_feed="true" if share_to_feed else "false")
    return _publish_container(ig, c["id"])


@tool("instagram_reply_comment", "Reply to a comment on your Instagram post. Args: comment_id, text. Needs approval.",
      integration="meta")
@requires_approval("send_message", summary=lambda comment_id, text, **_: f"Instagram reply to {comment_id}: {sc.summarize_text(text)}")
def instagram_reply_comment(comment_id: str, text: str) -> dict[str, Any]:
    if not text.strip():
        raise ValueError("reply text is empty")
    if sc.is_demo():
        return {"ok": True, "demo": True, "reply_id": sc.demo_id("igc")}
    d = _call("POST", f"{comment_id}/replies", retries=1, message=text)
    return {"ok": True, "reply_id": d.get("id")}


def health() -> tuple[bool, str]:
    page, ig = _ids()
    parts = []
    if page:
        p = _call("GET", page, fields="name")
        parts.append(f"page: {p.get('name', page)}")
    else:
        return False, "page_id not set (config.yaml integrations.meta.page_id or run: nymrax connect meta)"
    if ig:
        parts.append(f"instagram: {_call('GET', ig, fields='username').get('username', ig)}")
    else:
        parts.append("instagram: not linked")
    return True, ", ".join(parts)
