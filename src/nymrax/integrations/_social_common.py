"""Shared helpers for the social integrations (YouTube, Meta, Threads, LinkedIn, X, TikTok).

Underscore-prefixed on purpose: the integration loader skips this file, so it is
a library, not an integration.

What lives here
* media file checks (exists, extension, size) so a bad file fails before an upload starts
* a tiny OAuth token store: one JSON file per platform under ``<data_dir>/tokens/``
* a retry wrapper for HTTP calls (rate limits and 5xx), with secrets scrubbed from errors
* the pieces of an OAuth "log in once in the browser" flow: PKCE, a one-shot local
  redirect server on 127.0.0.1, and a paste-the-URL fallback
* OAuth 1.0a request signing (X still supports it) using only the standard library

Nothing here talks to a social network by itself, and nothing here posts anything.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets as _secrets
import threading
import time
import urllib.parse
import uuid
import webbrowser
from collections.abc import Callable, Iterable
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from .. import config

# --------------------------------------------------------------------------
# errors
# --------------------------------------------------------------------------


class SocialError(RuntimeError):
    """A social API call failed. The message never contains tokens."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class MediaError(ValueError):
    """The file the owner asked to upload is missing or not allowed."""


# --------------------------------------------------------------------------
# demo helpers
# --------------------------------------------------------------------------


def is_demo() -> bool:
    return bool(config.load().demo)


def demo_id(prefix: str) -> str:
    return f"{prefix}_demo_{uuid.uuid4().hex[:8]}"


def not_connected(platform: str, hint: str) -> dict[str, Any]:
    """Uniform answer when a read tool runs without credentials."""
    return {"ok": False, "platform": platform, "error": f"{platform} is not connected. {hint}"}


# --------------------------------------------------------------------------
# media checks
# --------------------------------------------------------------------------

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm"}
MB = 1024 * 1024


def check_media(path: str | os.PathLike[str], kind: str, max_mb: float) -> Path:
    """Validate a local media file and return its resolved path.

    ``kind`` is ``"image"`` or ``"video"``. Raises :class:`MediaError`.
    """
    p = Path(path).expanduser()
    if not p.is_file():
        raise MediaError(f"file not found: {p}")
    allowed = IMAGE_EXT if kind == "image" else VIDEO_EXT
    if p.suffix.lower() not in allowed:
        raise MediaError(f"{p.name}: a {kind} must be one of {', '.join(sorted(allowed))}")
    size = p.stat().st_size
    if size == 0:
        raise MediaError(f"{p.name} is empty")
    if size > max_mb * MB:
        raise MediaError(f"{p.name} is {size / MB:.1f} MB; the limit here is {max_mb:g} MB")
    return p.resolve()


def check_public_url(url: str) -> str:
    """Instagram, Threads and TikTok pull media from a public https URL."""
    parsed = urllib.parse.urlparse(url or "")
    if parsed.scheme != "https" or not parsed.netloc:
        raise MediaError("media_url must be a public https:// address that the platform can download")
    return url


def mime_for(path: Path) -> str:
    return {
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif",
        ".webp": "image/webp", ".mp4": "video/mp4", ".mov": "video/quicktime",
        ".m4v": "video/mp4", ".webm": "video/webm",
    }.get(path.suffix.lower(), "application/octet-stream")


# --------------------------------------------------------------------------
# token store
# --------------------------------------------------------------------------


def tokens_dir() -> Path:
    d = config.load().data_dir / "tokens"
    d.mkdir(parents=True, exist_ok=True)
    return d


def token_path(platform: str) -> Path:
    safe = "".join(c for c in platform.lower() if c.isalnum() or c in "-_")
    return tokens_dir() / f"{safe}.json"


def load_token(platform: str) -> dict[str, Any]:
    p = token_path(platform)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return {}


def save_token(platform: str, data: dict[str, Any]) -> Path:
    """Write the token file atomically and keep it private to the owner."""
    p = token_path(platform)
    payload = dict(data)
    payload.setdefault("saved_at", int(time.time()))
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8", newline="\n")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)
    return p


def update_token(platform: str, **fields: Any) -> dict[str, Any]:
    data = load_token(platform)
    data.update({k: v for k, v in fields.items() if v is not None})
    save_token(platform, data)
    return data


def with_expiry(data: dict[str, Any], expires_in: Any) -> dict[str, Any]:
    """Add an absolute ``expires_at`` (epoch seconds) from a relative ``expires_in``."""
    out = dict(data)
    try:
        out["expires_at"] = int(time.time()) + int(expires_in)
    except (TypeError, ValueError):
        out.pop("expires_at", None)
    return out


def expired(data: dict[str, Any], skew: int = 120) -> bool:
    exp = data.get("expires_at")
    if not exp:
        return False
    return time.time() >= float(exp) - skew


def forget_token(platform: str) -> bool:
    p = token_path(platform)
    if p.exists():
        p.unlink()
        return True
    return False


# --------------------------------------------------------------------------
# HTTP with retry
# --------------------------------------------------------------------------

_RETRY_STATUS = {429, 500, 502, 503, 504}


def scrub(text: str, *secrets_to_hide: str) -> str:
    """Remove token-looking strings and any known secret values from a message."""
    out = str(text)
    for s in secrets_to_hide:
        if s and len(s) > 6:
            out = out.replace(s, "***")
    for key in ("access_token", "client_secret", "refresh_token", "code_verifier"):
        marker = f"{key}="
        pos = 0
        while True:
            at = out.find(marker, pos)
            if at < 0:
                break
            i = at + len(marker)
            j = i
            while j < len(out) and out[j] not in "&\"' ,}":
                j += 1
            out = out[:i] + "***" + out[j:]
            pos = i + 3
    return out


def request(method: str, url: str, *, retries: int = 3, backoff: float = 1.5, timeout: float = 60,
            hide: Iterable[str] = (), ok_statuses: Iterable[int] = (), **kwargs: Any) -> Any:
    """requests.request with retries on 429/5xx/network errors.

    Returns the ``requests.Response``. Raises :class:`SocialError` (token-free) on a
    final failure. Never retry a call that could double-post: the publish tools
    pass ``retries=1`` for the step that creates the post.
    """
    import requests  # lazy

    hide_list = list(hide)
    last: Exception | None = None
    resp = None
    for attempt in range(max(1, retries)):
        try:
            resp = requests.request(method, url, timeout=timeout, **kwargs)
        except requests.RequestException as exc:  # network problem
            last = exc
            resp = None
        else:
            if resp.status_code not in _RETRY_STATUS or attempt == retries - 1:
                break
            retry_after = resp.headers.get("Retry-After", "")
            time.sleep(min(float(retry_after) if retry_after.isdigit() else backoff ** (attempt + 1), 30))
            continue
        if attempt < retries - 1:
            time.sleep(backoff ** (attempt + 1))
    if resp is None:
        raise SocialError(scrub(f"{method} {_host(url)} failed: {last}", *hide_list))
    if resp.status_code >= 400 and resp.status_code not in set(ok_statuses):
        raise SocialError(scrub(f"{method} {_host(url)} -> HTTP {resp.status_code}: {resp.text[:400]}", *hide_list),
                          status=resp.status_code)
    return resp


def request_json(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
    resp = request(method, url, **kwargs)
    if not resp.content:
        return {}
    try:
        data = resp.json()
    except ValueError:
        return {"raw": resp.text[:400]}
    return data if isinstance(data, dict) else {"data": data}


def _host(url: str) -> str:
    p = urllib.parse.urlparse(url)
    return f"{p.netloc}{p.path}"


# --------------------------------------------------------------------------
# OAuth building blocks
# --------------------------------------------------------------------------


def pkce_pair() -> tuple[str, str]:
    """Return (code_verifier, code_challenge_S256)."""
    verifier = base64.urlsafe_b64encode(_secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def new_state() -> str:
    return _secrets.token_urlsafe(24)


def redirect_uri(port: int, path: str = "/callback") -> str:
    return f"http://127.0.0.1:{port}{path}"


_DONE_PAGE = (b"<html><body style='font-family:sans-serif;max-width:32em;margin:3em auto'>"
              b"<h2>Nymrax is connected.</h2><p>You can close this tab and go back to the terminal.</p>"
              b"</body></html>")
_FAIL_PAGE = (b"<html><body style='font-family:sans-serif;max-width:32em;margin:3em auto'>"
              b"<h2>Sign-in did not finish.</h2><p>Go back to the terminal for details.</p></body></html>")


def wait_for_redirect(port: int, path: str = "/callback", timeout: int = 300) -> dict[str, str]:
    """Run a one-shot web server on 127.0.0.1 and return the query parameters it receives.

    Only binds to the loopback address, so nothing outside this computer can reach it.
    Raises :class:`SocialError` on timeout or if the port is busy.
    """
    result: dict[str, str] = {}
    got = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != path:
                self.send_response(404)
                self.end_headers()
                return
            params = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
            result.update(params)
            ok = "code" in params and "error" not in params
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(_DONE_PAGE if ok else _FAIL_PAGE)
            got.set()

        def log_message(self, *_: Any) -> None:  # silence request logging
            return

    try:
        server = HTTPServer(("127.0.0.1", port), Handler)
    except OSError as exc:
        raise SocialError(f"cannot listen on 127.0.0.1:{port} ({exc}). Pick another port in config.yaml.") from exc
    server.timeout = 1
    deadline = time.time() + timeout
    try:
        while not got.is_set() and time.time() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    if not got.is_set():
        raise SocialError("timed out waiting for the browser sign-in")
    return result


def parse_pasted_redirect(text: str) -> dict[str, str]:
    """Fallback for networks where the local server cannot be used: the owner pastes
    the full address the browser ended up on (it will not load, that is fine)."""
    text = (text or "").strip()
    query = urllib.parse.urlparse(text).query or text.lstrip("?")
    return {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}


def browser_sign_in(auth_url: str, *, port: int, path: str = "/callback", state: str = "",
                    manual: bool = False, timeout: int = 300,
                    ask: Callable[[str], str] | None = None,
                    show: Callable[[str], None] = print) -> dict[str, str]:
    """Send the owner to ``auth_url`` and return the redirect's query parameters.

    The caller exchanges the returned ``code`` for tokens. ``state`` is checked here.
    """
    show("Open this address in your browser and approve access:\n\n  " + auth_url + "\n")
    if not manual:
        try:
            webbrowser.open(auth_url)
        except Exception:  # headless machines: the printed link is enough
            pass
        params = wait_for_redirect(port, path, timeout)
    else:
        reader = ask or input
        params = parse_pasted_redirect(reader("After approving, paste the full address from the browser bar: "))
    if params.get("error"):
        raise SocialError(f"sign-in refused: {params.get('error')} {params.get('error_description', '')}".strip())
    if state and params.get("state") != state:
        raise SocialError("sign-in answer did not match this request (state mismatch); start again")
    if "code" not in params:
        raise SocialError("sign-in finished without a code")
    return params


def require_secrets(*names: str) -> dict[str, str]:
    """Read secrets and raise one clear error naming every missing one."""
    values = {n: config.secret(n) for n in names}
    missing = [n for n, v in values.items() if not v]
    if missing:
        raise SocialError("missing " + ", ".join(missing) + " (add to .env, see docs/integrations/social.md)")
    return values


# --------------------------------------------------------------------------
# OAuth 1.0a (X)
# --------------------------------------------------------------------------


def _pct(value: str) -> str:
    return urllib.parse.quote(str(value), safe="~")


def oauth1_header(method: str, url: str, *, consumer_key: str, consumer_secret: str,
                  token: str, token_secret: str,
                  params: dict[str, Any] | None = None) -> str:
    """Build an ``Authorization: OAuth ...`` header (HMAC-SHA1).

    ``params`` must hold URL query and form-encoded body fields only. JSON bodies and
    multipart uploads are NOT part of the signature, so pass nothing for those.
    """
    oauth = {
        "oauth_consumer_key": consumer_key,
        "oauth_nonce": _secrets.token_hex(16),
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": str(int(time.time())),
        "oauth_token": token,
        "oauth_version": "1.0",
    }
    parsed = urllib.parse.urlparse(url)
    all_params: list[tuple[str, str]] = [(k, str(v)) for k, v in oauth.items()]
    all_params += urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    all_params += [(k, str(v)) for k, v in (params or {}).items()]
    norm = "&".join(f"{k}={v}" for k, v in sorted((_pct(k), _pct(v)) for k, v in all_params))
    base_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    base = "&".join([method.upper(), _pct(base_url), _pct(norm)])
    key = f"{_pct(consumer_secret)}&{_pct(token_secret)}"
    sig = base64.b64encode(hmac.new(key.encode(), base.encode(), hashlib.sha1).digest()).decode()
    oauth["oauth_signature"] = sig
    return "OAuth " + ", ".join(f'{_pct(k)}="{_pct(v)}"' for k, v in sorted(oauth.items()))


# --------------------------------------------------------------------------
# small utilities
# --------------------------------------------------------------------------


def clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: max(0, limit - 1)].rstrip() + "…"


def summarize_text(text: str, n: int = 140) -> str:
    """One-line preview that ends on a whole word. The full text is in the request."""
    flat = " ".join((text or "").split())
    if len(flat) <= n:
        return flat
    return flat[:n].rsplit(" ", 1)[0].rstrip(",;:") + "..."


def metrics_table(rows: list[dict[str, Any]]) -> str:
    """A compact plain-text rendering for chat replies."""
    if not rows:
        return "(no posts found)"
    lines = []
    for r in rows:
        stats = ", ".join(f"{k} {v}" for k, v in r.get("metrics", {}).items() if v is not None)
        lines.append(f"- {r.get('title') or r.get('id')}: {stats or 'no numbers yet'}")
    return "\n".join(lines)
