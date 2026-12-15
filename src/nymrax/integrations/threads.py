"""Threads through the official Threads API: text and image posts, replies, stats.

Run ``nymrax connect threads`` once. Posts and replies wait in the approval queue.
The access token lasts 60 days and is refreshed automatically each time it is used.
"""
from __future__ import annotations

import time
from typing import Any

from .. import config
from ..approvals.gate import requires_approval
from ..tools import tool
from . import _social_common as sc
from .base import Integration, Secret

INTEGRATION = Integration(
    name="threads",
    label="Threads",
    category="social",
    description="Post text or an image to Threads, reply to posts, read per-post stats. Posting waits for your approval.",
    secrets=(
        Secret("THREADS_APP_ID", "Threads app ID (Meta developer dashboard, Threads use case)",
               "https://developers.facebook.com/apps/", optional=True),
        Secret("THREADS_APP_SECRET", "Threads app secret", "https://developers.facebook.com/apps/", optional=True),
        Secret("THREADS_ACCESS_TOKEN", "Long-lived Threads token (skip if you use `nymrax connect threads`)",
               "https://developers.facebook.com/docs/threads/get-started/long-lived-tokens", optional=True),
    ),
    pip_extra="social",
    settings={"enabled": False, "user_id": "", "redirect_port": 8767, "poll_seconds": 3, "poll_tries": 10},
    docs="integrations/social.md#threads",
    paid=False,
)

API = "https://graph.threads.net/v1.0"
TEXT_MAX = 500
SCOPES = "threads_basic,threads_content_publish,threads_manage_replies,threads_read_replies,threads_manage_insights"


def _cfg() -> dict[str, Any]:
    return config.load().integration("threads")


def _token_and_user() -> tuple[str, str]:
    env_tok = config.secret("THREADS_ACCESS_TOKEN")
    stored = sc.load_token("threads")
    tok = env_tok or str(stored.get("access_token") or "")
    if not tok:
        raise sc.SocialError("Threads is not connected. Run: nymrax connect threads (or set THREADS_ACCESS_TOKEN)")
    user = str(_cfg().get("user_id") or stored.get("user_id") or "me")
    # Refresh a stored token when it is within 7 days of expiring.
    if not env_tok and stored.get("expires_at") and sc.expired(stored, skew=7 * 86400):
        try:
            d = sc.request_json("GET", "https://graph.threads.net/refresh_access_token",
                                params={"grant_type": "th_refresh_token", "access_token": tok}, hide=[tok])
            stored = sc.with_expiry({**stored, "access_token": d["access_token"]}, d.get("expires_in"))
            sc.save_token("threads", stored)
            tok = d["access_token"]
        except (sc.SocialError, KeyError):
            pass  # use the old token; it may still work
    return tok, user


def _call(method: str, path: str, retries: int = 3, **fields: Any) -> dict[str, Any]:
    tok, _ = _token_and_user()
    fields = {k: v for k, v in fields.items() if v is not None}
    if method == "GET":
        kw: dict[str, Any] = {"params": {**fields, "access_token": tok}}
    else:
        kw = {"data": {**fields, "access_token": tok}}
    data = sc.request_json(method, f"{API}/{path}", hide=[tok], retries=retries, **kw)
    if data.get("error"):
        raise sc.SocialError(sc.scrub(f"Threads error: {data['error']}", tok))
    return data


# ---------------------------------------------------------------- connect

def connect(platform: str = "threads", manual: bool = False, show: Any = print) -> dict[str, Any]:
    from urllib.parse import urlencode
    keys = sc.require_secrets("THREADS_APP_ID", "THREADS_APP_SECRET")
    port = int(_cfg().get("redirect_port", 8767))
    redirect = sc.redirect_uri(port)
    state = sc.new_state()
    url = "https://threads.net/oauth/authorize?" + urlencode({
        "client_id": keys["THREADS_APP_ID"], "redirect_uri": redirect, "scope": SCOPES,
        "response_type": "code", "state": state})
    params = sc.browser_sign_in(url, port=port, state=state, manual=manual, show=show)
    hide = list(keys.values())
    short = sc.request_json("POST", "https://graph.threads.net/oauth/access_token", data={
        "client_id": keys["THREADS_APP_ID"], "client_secret": keys["THREADS_APP_SECRET"],
        "grant_type": "authorization_code", "redirect_uri": redirect,
        "code": params["code"].split("#")[0]}, hide=hide)
    long = sc.request_json("GET", "https://graph.threads.net/access_token", params={
        "grant_type": "th_exchange_token", "client_secret": keys["THREADS_APP_SECRET"],
        "access_token": short["access_token"]}, hide=[*hide, short["access_token"]])
    sc.save_token("threads", sc.with_expiry(
        {"access_token": long["access_token"], "user_id": str(short.get("user_id", ""))}, long.get("expires_in")))
    return {"ok": True, "platform": "threads", "user_id": str(short.get("user_id", ""))}


# ---------------------------------------------------------------- tools

@tool("threads_stats", "Views, likes, replies and reposts for your latest Threads posts. Args: limit (default 10).",
      integration="threads", triggers=(r"\bthreads\s+(?:post\s+)?(?:stats|insights|analytics)\b",))
def threads_stats(limit: int = 10) -> dict[str, Any]:
    limit = max(1, min(int(limit), 25))
    if sc.is_demo():
        return {"ok": True, "demo": True, "posts": [
            {"id": "demo_th_1", "title": "Demo thread about wiring", "url": "https://www.threads.net/@demo/post/1",
             "metrics": {"views": 900, "likes": 61, "replies": 7, "reposts": 4, "quotes": 1}}][:limit]}
    try:
        _, user = _token_and_user()
        rows = _call("GET", f"{user}/threads", fields="id,text,permalink,timestamp,media_type", limit=limit).get("data", [])
        posts = []
        for r in rows:
            metrics: dict[str, Any] = {}
            try:
                ins = _call("GET", f"{r['id']}/insights", metric="views,likes,replies,reposts,quotes").get("data", [])
                metrics = {m["name"]: (m.get("values") or [{}])[0].get("value", m.get("total_value", {}).get("value"))
                           for m in ins}
            except sc.SocialError:
                pass
            posts.append({"id": r["id"], "title": sc.clip(r.get("text", ""), 60), "url": r.get("permalink"),
                          "published": r.get("timestamp"), "metrics": metrics})
    except sc.SocialError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "posts": posts}


def _create_and_publish(fields: dict[str, Any]) -> dict[str, Any]:
    cfg = _cfg()
    _, user = _token_and_user()
    c = _call("POST", f"{user}/threads", retries=2, **fields)
    cid = c["id"]
    for _ in range(int(cfg.get("poll_tries", 10))):  # let Threads finish processing before publishing
        st = _call("GET", cid, fields="status,error_message")
        if st.get("status") in ("FINISHED", None, ""):
            break
        if st.get("status") == "ERROR":
            raise sc.SocialError(f"Threads could not process the post: {st.get('error_message', '')}")
        time.sleep(float(cfg.get("poll_seconds", 3)))
    pub = _call("POST", f"{user}/threads_publish", retries=1, creation_id=cid)  # never retry: could double post
    pid = pub.get("id", "")
    link = ""
    try:
        link = _call("GET", pid, fields="permalink").get("permalink", "")
    except sc.SocialError:
        pass
    return {"ok": bool(pid), "post_id": pid, "url": link}


@tool("threads_post", "Post to Threads. Args: text (max 500 characters), image_url (optional public https image). Needs approval.",
      integration="threads")
@requires_approval("post_content", summary=lambda text="", image_url="", **_: f"Threads post{' with image' if image_url else ''}: {sc.summarize_text(text)}")
def threads_post(text: str, image_url: str = "") -> dict[str, Any]:
    text = (text or "").strip()
    if not text and not image_url:
        raise ValueError("nothing to post")
    if len(text) > TEXT_MAX:
        raise ValueError(f"Threads posts are limited to {TEXT_MAX} characters; this one has {len(text)}")
    if sc.is_demo():
        return {"ok": True, "demo": True, "post_id": sc.demo_id("th"), "url": "https://www.threads.net/@demo/post/demo"}
    if image_url:
        fields: dict[str, Any] = {"media_type": "IMAGE", "image_url": sc.check_public_url(image_url), "text": text}
    else:
        fields = {"media_type": "TEXT", "text": text}
    return _create_and_publish(fields)


@tool("threads_reply", "Reply to a Threads post. Args: post_id, text (max 500 characters). Needs approval.",
      integration="threads")
@requires_approval("send_message", summary=lambda post_id, text, **_: f"Threads reply to {post_id}: {sc.summarize_text(text)}")
def threads_reply(post_id: str, text: str) -> dict[str, Any]:
    text = (text or "").strip()
    if not text:
        raise ValueError("reply text is empty")
    if len(text) > TEXT_MAX:
        raise ValueError(f"Threads replies are limited to {TEXT_MAX} characters; this one has {len(text)}")
    if sc.is_demo():
        return {"ok": True, "demo": True, "post_id": sc.demo_id("thr"), "url": ""}
    return _create_and_publish({"media_type": "TEXT", "text": text, "reply_to_id": post_id})


def health() -> tuple[bool, str]:
    _, user = _token_and_user()
    d = _call("GET", user, fields="username")
    return True, f"@{d.get('username', user)}"
