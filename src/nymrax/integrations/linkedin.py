"""LinkedIn through the official Posts API: publish text, image or link posts as yourself.

Run ``nymrax connect linkedin`` once (the token lasts about 60 days, then connect again).
Posts wait in the approval queue.

Note on stats: LinkedIn only gives post analytics for a personal profile to apps approved for
restricted permissions. ``linkedin_stats`` tells you what it can and cannot see.
"""
from __future__ import annotations

import json
from typing import Any

from .. import config
from ..approvals.gate import requires_approval
from ..tools import tool
from . import _social_common as sc
from .base import Integration, Secret

INTEGRATION = Integration(
    name="linkedin",
    label="LinkedIn",
    category="social",
    description="Publish text, image or link posts to your LinkedIn profile. Posting waits for your approval.",
    secrets=(
        Secret("LINKEDIN_CLIENT_ID", "LinkedIn app client ID", "https://www.linkedin.com/developers/apps"),
        Secret("LINKEDIN_CLIENT_SECRET", "LinkedIn app client secret", "https://www.linkedin.com/developers/apps"),
    ),
    pip_extra="social",
    settings={
        "enabled": False,
        "api_version": "202606",   # LinkedIn-Version header, YYYYMM. Raise it if LinkedIn says the version is retired.
        "visibility": "PUBLIC",    # PUBLIC | CONNECTIONS
        "redirect_port": 8768,
        "max_image_mb": 8,
    },
    docs="integrations/social.md#linkedin",
    paid=False,
)

API = "https://api.linkedin.com"
TEXT_MAX = 3000
SCOPES = "openid profile w_member_social"


def _cfg() -> dict[str, Any]:
    return config.load().integration("linkedin")


def _token() -> dict[str, Any]:
    tok = sc.load_token("linkedin")
    if not tok.get("access_token"):
        raise sc.SocialError("LinkedIn is not connected. Run: nymrax connect linkedin")
    if sc.expired(tok, skew=0):
        raise sc.SocialError("LinkedIn token expired (they last about 60 days). Run: nymrax connect linkedin")
    return tok


def _headers(tok: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok['access_token']}",
            "LinkedIn-Version": str(_cfg().get("api_version", "202606")),
            "X-Restli-Protocol-Version": "2.0.0"}


def connect(platform: str = "linkedin", manual: bool = False, show: Any = print) -> dict[str, Any]:
    from urllib.parse import urlencode
    keys = sc.require_secrets("LINKEDIN_CLIENT_ID", "LINKEDIN_CLIENT_SECRET")
    port = int(_cfg().get("redirect_port", 8768))
    redirect = sc.redirect_uri(port)
    state = sc.new_state()
    url = "https://www.linkedin.com/oauth/v2/authorization?" + urlencode({
        "response_type": "code", "client_id": keys["LINKEDIN_CLIENT_ID"], "redirect_uri": redirect,
        "state": state, "scope": SCOPES})
    params = sc.browser_sign_in(url, port=port, state=state, manual=manual, show=show)
    hide = list(keys.values())
    data = sc.request_json("POST", "https://www.linkedin.com/oauth/v2/accessToken", data={
        "grant_type": "authorization_code", "code": params["code"], "redirect_uri": redirect,
        "client_id": keys["LINKEDIN_CLIENT_ID"], "client_secret": keys["LINKEDIN_CLIENT_SECRET"]}, hide=hide)
    access = data["access_token"]
    info = sc.request_json("GET", f"{API}/v2/userinfo", headers={"Authorization": f"Bearer {access}"}, hide=[access])
    sc.save_token("linkedin", sc.with_expiry(
        {"access_token": access, "person_id": info.get("sub", ""), "name": info.get("name", ""),
         "refresh_token": data.get("refresh_token", "")}, data.get("expires_in")))
    return {"ok": True, "platform": "linkedin", "name": info.get("name", ""),
            "note": "Token lasts about 60 days; run `nymrax connect linkedin` again before it ends."}


def _history_path():
    return sc.tokens_dir() / "linkedin_posts.json"


def _remember(urn: str, text: str) -> None:
    p = _history_path()
    try:
        items = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    except ValueError:
        items = []
    items.append({"urn": urn, "title": sc.clip(text, 60)})
    p.write_text(json.dumps(items[-100:], indent=2), encoding="utf-8", newline="\n")


@tool("linkedin_post",
      "Publish a LinkedIn post. Args: text (up to 3000 characters), image_path (optional), link (optional article URL), "
      "alt_text (optional). Needs approval.", integration="linkedin")
@requires_approval("post_content", summary=lambda text="", image_path="", link="", **_:
                   f"LinkedIn post{' with image' if image_path else ''}{' with link' if link else ''}: {sc.summarize_text(text)}")
def linkedin_post(text: str, image_path: str = "", link: str = "", alt_text: str = "") -> dict[str, Any]:
    text = (text or "").strip()
    if not text:
        raise ValueError("post text is empty")
    if len(text) > TEXT_MAX:
        raise ValueError(f"LinkedIn posts are limited to {TEXT_MAX} characters; this one has {len(text)}")
    if image_path and link:
        raise ValueError("send either an image or a link, not both")
    if sc.is_demo():
        return {"ok": True, "demo": True, "post_urn": sc.demo_id("urn:li:share"),
                "url": "https://www.linkedin.com/feed/update/urn:li:share:demo"}
    tok = _token()
    hdr = _headers(tok)
    hide = [tok["access_token"]]
    author = f"urn:li:person:{tok['person_id']}"
    body: dict[str, Any] = {
        "author": author, "commentary": text,
        "visibility": str(_cfg().get("visibility", "PUBLIC")),
        "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [], "thirdPartyDistributionChannels": []},
        "lifecycleState": "PUBLISHED", "isReshareDisabledByAuthor": False}
    if image_path:
        img = sc.check_media(image_path, "image", float(_cfg().get("max_image_mb", 8)))
        init = sc.request_json("POST", f"{API}/rest/images", params={"action": "initializeUpload"}, headers=hdr,
                               json={"initializeUploadRequest": {"owner": author}}, hide=hide)["value"]
        sc.request("PUT", init["uploadUrl"], data=img.read_bytes(), hide=hide,
                   headers={"Authorization": f"Bearer {tok['access_token']}", "Content-Type": sc.mime_for(img)})
        body["content"] = {"media": {"id": init["image"], "altText": sc.clip(alt_text, 4086)}}
    elif link:
        body["content"] = {"article": {"source": link, "title": sc.clip(text.splitlines()[0], 100)}}
    resp = sc.request("POST", f"{API}/rest/posts", headers=hdr, json=body, hide=hide, retries=1)  # no retry: could double post
    urn = resp.headers.get("x-restli-id", "")
    _remember(urn, text)
    return {"ok": True, "post_urn": urn, "url": f"https://www.linkedin.com/feed/update/{urn}" if urn else ""}


@tool("linkedin_stats", "Likes and comments on posts Nymrax made to LinkedIn, where LinkedIn allows it. Args: limit.",
      integration="linkedin", triggers=(r"\blinkedin\s+(?:post\s+)?(?:stats|analytics|engagement)\b",))
def linkedin_stats(limit: int = 10) -> dict[str, Any]:
    if sc.is_demo():
        return {"ok": True, "demo": True, "posts": [
            {"id": "urn:li:share:demo", "title": "Demo post about commissioning",
             "metrics": {"likes": 54, "comments": 8}}]}
    try:
        tok = _token()
    except sc.SocialError as exc:
        return {"ok": False, "error": str(exc)}
    p = _history_path()
    items = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    posts, blocked = [], False
    for it in items[-max(1, min(int(limit), 25)):][::-1]:
        row: dict[str, Any] = {"id": it["urn"], "title": it["title"], "metrics": {}}
        try:
            d = sc.request_json("GET", f"{API}/rest/socialActions/{it['urn']}", headers=_headers(tok), retries=1,
                                hide=[tok["access_token"]])
            row["metrics"] = {"likes": (d.get("likesSummary") or {}).get("totalLikes"),
                              "comments": (d.get("commentsSummary") or {}).get("totalFirstLevelComments")}
        except sc.SocialError as exc:
            blocked = blocked or exc.status in (401, 403)
        posts.append(row)
    out: dict[str, Any] = {"ok": True, "posts": posts}
    if blocked:
        out["note"] = ("LinkedIn blocks post analytics for this app. Reading them needs the restricted "
                       "r_member_social permission, which LinkedIn grants only to approved apps.")
    return out


def health() -> tuple[bool, str]:
    tok = _token()
    info = sc.request_json("GET", f"{API}/v2/userinfo", headers={"Authorization": f"Bearer {tok['access_token']}"},
                           hide=[tok["access_token"]])
    return True, f"signed in as {info.get('name', 'unknown')}"
