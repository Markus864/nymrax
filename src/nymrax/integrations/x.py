"""X (Twitter) through the official API v2: post, reply, delete, read your own post stats.

Two ways to sign in, pick one:
* OAuth 1.0a keys: X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN, X_ACCESS_TOKEN_SECRET (simplest).
* OAuth 2.0 user sign-in: X_CLIENT_ID (+ X_CLIENT_SECRET) then ``nymrax connect x``.

Posting through the API needs a paid X developer plan with write access. Every post, reply and
delete waits in the approval queue.
"""
from __future__ import annotations

import base64
import time
from typing import Any

from .. import config
from ..approvals.gate import requires_approval
from ..tools import tool
from . import _social_common as sc
from .base import Integration, Secret

INTEGRATION = Integration(
    name="x",
    label="X (Twitter)",
    category="social",
    description="Post, reply to and delete posts on X, and read your own post stats. Everything outward waits for your approval.",
    secrets=(
        Secret("X_API_KEY", "API key (consumer key), OAuth 1.0a", "https://developer.x.com/en/portal/dashboard", optional=True),
        Secret("X_API_SECRET", "API key secret, OAuth 1.0a", "https://developer.x.com/en/portal/dashboard", optional=True),
        Secret("X_ACCESS_TOKEN", "Access token, OAuth 1.0a (must have Read and Write)", "https://developer.x.com/en/portal/dashboard", optional=True),
        Secret("X_ACCESS_TOKEN_SECRET", "Access token secret, OAuth 1.0a", "https://developer.x.com/en/portal/dashboard", optional=True),
        Secret("X_CLIENT_ID", "OAuth 2.0 client ID (only for `nymrax connect x`)", "https://developer.x.com/en/portal/dashboard", optional=True),
        Secret("X_CLIENT_SECRET", "OAuth 2.0 client secret (only for `nymrax connect x`)", "https://developer.x.com/en/portal/dashboard", optional=True),
    ),
    pip_extra="social",
    settings={
        "enabled": False,
        "max_chars": 280,       # raise to 25000 if your X account has Premium long posts
        "redirect_port": 8769,
        "max_image_mb": 5,
    },
    docs="integrations/social.md#x-twitter",
    paid=True,
)

API = "https://api.x.com/2"
SCOPES = "tweet.read tweet.write users.read offline.access media.write"
_OAUTH1_KEYS = ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_TOKEN_SECRET")


def _cfg() -> dict[str, Any]:
    return config.load().integration("x")


def _oauth1() -> dict[str, str] | None:
    vals = {k: config.secret(k) for k in _OAUTH1_KEYS}
    return vals if all(vals.values()) else None


def _hide() -> list[str]:
    out = [v for v in (config.secret(k) for k in (*_OAUTH1_KEYS, "X_CLIENT_SECRET")) if v]
    tok = sc.load_token("x")
    out += [str(tok[k]) for k in ("access_token", "refresh_token") if tok.get(k)]
    return out


def _oauth2_access() -> str:
    tok = sc.load_token("x")
    if not tok.get("access_token"):
        raise sc.SocialError("X is not connected. Set the four X_ OAuth 1.0a keys, or run: nymrax connect x")
    if not sc.expired(tok):
        return str(tok["access_token"])
    if not tok.get("refresh_token"):
        raise sc.SocialError("X token expired. Run: nymrax connect x")
    cid, secret = config.secret("X_CLIENT_ID"), config.secret("X_CLIENT_SECRET")
    headers = {}
    if secret:
        headers["Authorization"] = "Basic " + base64.b64encode(f"{cid}:{secret}".encode()).decode()
    d = sc.request_json("POST", f"{API}/oauth2/token", headers=headers, hide=_hide(), data={
        "grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": cid})
    new = sc.with_expiry({**tok, "access_token": d["access_token"],
                          "refresh_token": d.get("refresh_token", tok["refresh_token"])}, d.get("expires_in"))
    sc.save_token("x", new)
    return str(new["access_token"])


def _x(method: str, path: str, *, params: dict[str, Any] | None = None, json: Any = None,
       files: Any = None, retries: int = 3) -> dict[str, Any]:
    url = f"{API}/{path}"
    o1 = _oauth1()
    if o1:
        qs = {k: v for k, v in (params or {}).items() if v is not None}
        from urllib.parse import urlencode
        full = url + ("?" + urlencode(qs) if qs else "")
        headers = {"Authorization": sc.oauth1_header(
            method, full, consumer_key=o1["X_API_KEY"], consumer_secret=o1["X_API_SECRET"],
            token=o1["X_ACCESS_TOKEN"], token_secret=o1["X_ACCESS_TOKEN_SECRET"])}
        call_url = full
        kw: dict[str, Any] = {}
    else:
        headers = {"Authorization": f"Bearer {_oauth2_access()}"}
        call_url, kw = url, {"params": params}
    if json is not None:
        kw["json"] = json
    if files is not None:
        kw["files"] = files
    return sc.request_json(method, call_url, headers=headers, hide=_hide(), retries=retries, **kw)


# ---------------------------------------------------------------- connect

def connect(platform: str = "x", manual: bool = False, show: Any = print) -> dict[str, Any]:
    from urllib.parse import urlencode
    cid = sc.require_secrets("X_CLIENT_ID")["X_CLIENT_ID"]
    secret = config.secret("X_CLIENT_SECRET")
    port = int(_cfg().get("redirect_port", 8769))
    redirect = sc.redirect_uri(port)
    verifier, challenge = sc.pkce_pair()
    state = sc.new_state()
    url = "https://x.com/i/oauth2/authorize?" + urlencode({
        "response_type": "code", "client_id": cid, "redirect_uri": redirect, "scope": SCOPES,
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
    params = sc.browser_sign_in(url, port=port, state=state, manual=manual, show=show)
    headers = {}
    if secret:
        headers["Authorization"] = "Basic " + base64.b64encode(f"{cid}:{secret}".encode()).decode()
    d = sc.request_json("POST", f"{API}/oauth2/token", headers=headers, hide=[secret], data={
        "code": params["code"], "grant_type": "authorization_code", "client_id": cid,
        "redirect_uri": redirect, "code_verifier": verifier})
    sc.save_token("x", sc.with_expiry(
        {"access_token": d["access_token"], "refresh_token": d.get("refresh_token", ""), "scope": d.get("scope", "")},
        d.get("expires_in")))
    me = _x("GET", "users/me").get("data", {})
    sc.update_token("x", user_id=me.get("id"), username=me.get("username"))
    return {"ok": True, "platform": "x", "username": me.get("username", "")}


# ---------------------------------------------------------------- helpers

def _check_len(text: str) -> str:
    text = (text or "").strip()
    if not text:
        raise ValueError("post text is empty")
    limit = int(_cfg().get("max_chars", 280))
    if len(text) > limit:
        raise ValueError(f"this post is {len(text)} characters; your limit is {limit} "
                         "(raise integrations.x.max_chars if your account allows long posts)")
    return text


def _upload_image(image_path: str) -> str:
    img = sc.check_media(image_path, "image", float(_cfg().get("max_image_mb", 5)))
    # The v2 media endpoint takes multipart fields; multipart bodies are not part of the OAuth 1.0a signature.
    with img.open("rb") as fh:
        d = _x("POST", "media/upload", retries=1, files={
            "media": (img.name, fh, sc.mime_for(img)),
            "media_category": (None, "tweet_image"),
            "media_type": (None, sc.mime_for(img))})
    mid = (d.get("data") or {}).get("id") or d.get("media_id_string")
    if not mid:
        raise sc.SocialError("X did not return a media id for the image")
    return str(mid)


def _me_id() -> str:
    stored = sc.load_token("x").get("user_id")
    if stored:
        return str(stored)
    uid = (_x("GET", "users/me").get("data") or {}).get("id")
    if not uid:
        raise sc.SocialError("could not look up your X user id")
    sc.update_token("x", user_id=uid)
    return str(uid)


# ---------------------------------------------------------------- tools

@tool("x_stats", "Impressions, likes, replies, reposts for your latest X posts. Args: limit (default 10).",
      integration="x", triggers=(r"\bx\s+(?:post\s+)?(?:stats|analytics)\b", r"\btwitter\s+(?:post\s+)?(?:stats|analytics)\b"))
def x_stats(limit: int = 10) -> dict[str, Any]:
    limit = max(5, min(int(limit), 100))  # the API minimum for max_results is 5
    if sc.is_demo():
        return {"ok": True, "demo": True, "posts": [
            {"id": "1000000000000000001", "title": "Demo post about relays", "url": "https://x.com/i/status/1000000000000000001",
             "metrics": {"impressions": 2100, "likes": 33, "replies": 4, "reposts": 5}}]}
    try:
        rows = _x("GET", f"users/{_me_id()}/tweets", params={
            "max_results": limit, "tweet.fields": "created_at,public_metrics"}).get("data", [])
    except sc.SocialError as exc:
        return {"ok": False, "error": str(exc)}
    posts = []
    for r in rows:
        m = r.get("public_metrics", {})
        posts.append({"id": r["id"], "title": sc.clip(r.get("text", ""), 60), "url": f"https://x.com/i/status/{r['id']}",
                      "published": r.get("created_at"),
                      "metrics": {"impressions": m.get("impression_count"), "likes": m.get("like_count"),
                                  "replies": m.get("reply_count"), "reposts": m.get("retweet_count")}})
    return {"ok": True, "posts": posts}


@tool("x_post", "Post to X. Args: text, image_path (optional). Needs approval.", integration="x")
@requires_approval("post_content", summary=lambda text="", image_path="", **_: f"X post{' with image' if image_path else ''}: {sc.summarize_text(text)}")
def x_post(text: str, image_path: str = "") -> dict[str, Any]:
    text = _check_len(text)
    if sc.is_demo():
        pid = str(int(time.time() * 1000))
        return {"ok": True, "demo": True, "post_id": pid, "url": f"https://x.com/i/status/{pid}"}
    body: dict[str, Any] = {"text": text}
    if image_path:
        body["media"] = {"media_ids": [_upload_image(image_path)]}
    d = _x("POST", "tweets", json=body, retries=1).get("data", {})  # no retry: could double post
    return {"ok": bool(d.get("id")), "post_id": d.get("id"), "url": f"https://x.com/i/status/{d.get('id')}"}


@tool("x_reply", "Reply to an X post. Args: post_id, text. Needs approval.", integration="x")
@requires_approval("send_message", summary=lambda post_id, text, **_: f"X reply to {post_id}: {sc.summarize_text(text)}")
def x_reply(post_id: str, text: str) -> dict[str, Any]:
    text = _check_len(text)
    if sc.is_demo():
        pid = str(int(time.time() * 1000))
        return {"ok": True, "demo": True, "post_id": pid, "url": f"https://x.com/i/status/{pid}"}
    d = _x("POST", "tweets", json={"text": text, "reply": {"in_reply_to_tweet_id": post_id}}, retries=1).get("data", {})
    return {"ok": bool(d.get("id")), "post_id": d.get("id"), "url": f"https://x.com/i/status/{d.get('id')}"}


@tool("x_delete_post", "Delete one of your X posts. Args: post_id. Needs approval.", integration="x")
@requires_approval("post_content", summary=lambda post_id, **_: f"DELETE X post {post_id}")
def x_delete_post(post_id: str) -> dict[str, Any]:
    if sc.is_demo():
        return {"ok": True, "demo": True, "deleted": post_id}
    d = _x("DELETE", f"tweets/{post_id}", retries=1).get("data", {})
    return {"ok": bool(d.get("deleted")), "deleted": post_id}


def health() -> tuple[bool, str]:
    me = _x("GET", "users/me").get("data", {})
    return bool(me), f"@{me.get('username', 'unknown')}"
