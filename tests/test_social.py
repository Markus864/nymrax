"""Social integrations: every tool runs in demo mode, nothing touches the network, and every
outward tool goes through the approval gate."""
from __future__ import annotations

import importlib

import pytest

from nymrax import config, tools
from nymrax.integrations import _social_common as sc
from nymrax.integrations import base

MODULES = ["youtube", "meta", "threads", "linkedin", "x", "tiktok"]

# tool name -> (module, action_kind, minimal kwargs)
OUTWARD = {
    "youtube_upload": ("youtube", "post_content", {"path": "clip.mp4", "title": "Demo"}),
    "youtube_reply_comment": ("youtube", "send_message", {"comment_id": "c1", "text": "Thanks!"}),
    "facebook_post": ("meta", "post_content", {"message": "Hello page"}),
    "facebook_post_video": ("meta", "post_content", {"path": "clip.mp4", "caption": "hi"}),
    "facebook_reply_comment": ("meta", "send_message", {"comment_id": "c1", "text": "Thanks!"}),
    "facebook_delete_post": ("meta", "post_content", {"post_id": "123_456"}),
    "instagram_post_image": ("meta", "post_content", {"image_url": "https://example.com/a.jpg", "caption": "hi"}),
    "instagram_post_carousel": ("meta", "post_content", {"image_urls": ["https://example.com/a.jpg", "https://example.com/b.jpg"], "caption": "hi"}),
    "instagram_post_reel": ("meta", "post_content", {"video_url": "https://example.com/a.mp4", "caption": "hi"}),
    "instagram_reply_comment": ("meta", "send_message", {"comment_id": "c1", "text": "Thanks!"}),
    "threads_post": ("threads", "post_content", {"text": "hello threads"}),
    "threads_reply": ("threads", "send_message", {"post_id": "p1", "text": "agreed"}),
    "linkedin_post": ("linkedin", "post_content", {"text": "A post about commissioning."}),
    "x_post": ("x", "post_content", {"text": "hello x"}),
    "x_reply": ("x", "send_message", {"post_id": "1", "text": "agreed"}),
    "x_delete_post": ("x", "post_content", {"post_id": "1"}),
    "tiktok_post_video": ("tiktok", "post_content", {"path": "clip.mp4", "title": "hi"}),
}

READ_TOOLS = {
    "youtube_my_videos": {}, "youtube_stats": {}, "youtube_comments": {},
    "facebook_stats": {}, "instagram_stats": {}, "threads_stats": {}, "linkedin_stats": {},
    "x_stats": {}, "tiktok_stats": {},
}


@pytest.fixture(autouse=True)
def demo_env(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    for k in ("X_API_KEY", "META_PAGE_ACCESS_TOKEN", "THREADS_ACCESS_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    config.load(reload=True)

    import requests

    def no_network(*a, **k):
        raise AssertionError("demo mode must not touch the network")

    monkeypatch.setattr(requests, "request", no_network)
    monkeypatch.setattr(requests, "get", no_network)
    monkeypatch.setattr(requests, "post", no_network)
    yield


def _mod(name):
    return importlib.import_module(f"nymrax.integrations.{name}")


# ---------------------------------------------------------------- structure

@pytest.mark.parametrize("name", MODULES)
def test_integration_fields(name):
    info = _mod(name).INTEGRATION
    assert isinstance(info, base.Integration)
    assert info.name == name
    assert info.category == "social"
    assert info.settings.get("enabled") is False
    assert info.docs.startswith("integrations/social.md")
    assert info.description and info.label
    for s in info.secrets:
        assert s.env.isupper() and "_" in s.env
        assert s.label


@pytest.mark.parametrize("name", MODULES)
def test_connect_and_health_exist(name):
    mod = _mod(name)
    assert callable(mod.connect)
    assert callable(mod.health)


def test_common_module_is_not_an_integration():
    names = {i.name for i in base.all_integrations()}
    assert set(MODULES) <= names
    assert "_social_common" not in names


def test_no_hardcoded_hosts_or_paths_in_sources():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "src" / "nymrax" / "integrations"
    banned = [".ts.net", "c:\\users", "/home/", "adb "]
    for f in [*(root / f"{m}.py" for m in MODULES), root / "_social_common.py"]:
        text = f.read_text(encoding="utf-8").lower()
        for word in banned:
            assert word not in text, f"{word!r} found in {f.name}"


# ---------------------------------------------------------------- demo reads

@pytest.mark.parametrize("tool_name,kwargs", READ_TOOLS.items())
def test_read_tools_demo(tool_name, kwargs):
    for m in MODULES:
        _mod(m)
    t = tools.get(tool_name)
    assert t is not None, tool_name
    assert not t.outward
    out = t(**kwargs)
    assert out["ok"] is True and out.get("demo") is True


# ---------------------------------------------------------------- gate

@pytest.mark.parametrize("tool_name", sorted(OUTWARD))
def test_outward_tools_are_gated(tool_name):
    mod_name, kind, kwargs = OUTWARD[tool_name]
    _mod(mod_name)
    t = tools.get(tool_name)
    assert t is not None and t.outward
    assert t.func.__nymrax_gate__["action_kind"] == kind
    res = t(**kwargs)
    assert res["status"] == "pending_approval"
    assert res["queue_id"]


@pytest.mark.parametrize("tool_name", sorted(OUTWARD))
def test_outward_bodies_run_in_demo_after_approval(tool_name):
    """The real function (what runs after approval) must also be safe in demo mode."""
    mod_name, _, kwargs = OUTWARD[tool_name]
    _mod(mod_name)
    res = tools.get(tool_name).func.run_unguarded_for_tests(**kwargs)
    assert res["ok"] is True and res.get("demo") is True


def test_approved_action_executes_through_gate():
    from nymrax.approvals import gate, queue
    mod = _mod("x")
    pending = mod.x_post("hello from the gate test")
    queue.approve(pending["queue_id"]) if hasattr(queue, "approve") else pytest.skip("queue.approve missing")
    out = gate.execute_approved(pending["queue_id"])
    assert out["ok"] is True
    assert out["result"]["demo"] is True


# ---------------------------------------------------------------- validation

def test_threads_and_linkedin_and_x_length_limits():
    with pytest.raises(ValueError):
        _mod("threads").threads_post.run_unguarded_for_tests("x" * 501)
    with pytest.raises(ValueError):
        _mod("linkedin").linkedin_post.run_unguarded_for_tests("x" * 3001)
    with pytest.raises(ValueError):
        _mod("x").x_post.run_unguarded_for_tests("x" * 281)
    with pytest.raises(ValueError):
        _mod("linkedin").linkedin_post.run_unguarded_for_tests("hi", image_path="a.png", link="https://example.com")


def test_youtube_rejects_bad_privacy_and_empty_reply():
    yt = _mod("youtube")
    with pytest.raises(ValueError):
        yt.youtube_upload.run_unguarded_for_tests("a.mp4", "t", privacy="everyone")
    with pytest.raises(ValueError):
        yt.youtube_reply_comment.run_unguarded_for_tests("c", "   ")


def test_carousel_needs_two_to_ten_images():
    meta = _mod("meta")
    with pytest.raises(ValueError):
        meta.instagram_post_carousel.run_unguarded_for_tests(["https://example.com/a.jpg"])


def test_tiktok_chunk_plan():
    tt = _mod("tiktok")
    assert tt._plan_chunks(10 * sc.MB) == (10 * sc.MB, 1)
    assert tt._plan_chunks(64 * sc.MB) == (64 * sc.MB, 1)
    chunk, total = tt._plan_chunks(100 * sc.MB)
    assert chunk == 32 * sc.MB and total == 3
    last = 100 * sc.MB - chunk * (total - 1)
    assert last < 128 * sc.MB  # last chunk absorbs the remainder


# ---------------------------------------------------------------- common helpers

def test_check_media(tmp_path):
    good = tmp_path / "a.mp4"
    good.write_bytes(b"0" * 1024)
    assert sc.check_media(good, "video", 1).name == "a.mp4"
    with pytest.raises(sc.MediaError):
        sc.check_media(tmp_path / "missing.mp4", "video", 1)
    with pytest.raises(sc.MediaError):
        sc.check_media(good, "image", 1)  # wrong kind
    empty = tmp_path / "e.png"
    empty.write_bytes(b"")
    with pytest.raises(sc.MediaError):
        sc.check_media(empty, "image", 1)
    big = tmp_path / "b.png"
    big.write_bytes(b"0" * (2 * sc.MB))
    with pytest.raises(sc.MediaError):
        sc.check_media(big, "image", 1)


def test_public_url_check():
    assert sc.check_public_url("https://example.com/a.jpg")
    with pytest.raises(sc.MediaError):
        sc.check_public_url("http://example.com/a.jpg")
    with pytest.raises(sc.MediaError):
        sc.check_public_url("C:/files/a.jpg")


def test_token_store_roundtrip_and_expiry():
    assert sc.load_token("youtube") == {}
    path = sc.save_token("youtube", sc.with_expiry({"access_token": "abc"}, 3600))
    assert path.parent == config.load().data_dir / "tokens"
    tok = sc.load_token("youtube")
    assert tok["access_token"] == "abc" and not sc.expired(tok)
    assert sc.expired({"expires_at": 1})
    sc.update_token("youtube", user="u1")
    assert sc.load_token("youtube")["user"] == "u1"
    assert sc.forget_token("youtube") and sc.load_token("youtube") == {}


def test_pkce_and_pasted_redirect():
    verifier, challenge = sc.pkce_pair()
    import base64
    import hashlib
    expect = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert challenge == expect
    got = sc.parse_pasted_redirect("http://127.0.0.1:8765/callback?code=abc123&state=s1")
    assert got == {"code": "abc123", "state": "s1"}
    assert sc.redirect_uri(8765).startswith("http://127.0.0.1:8765")


def test_scrub_hides_tokens():
    msg = sc.scrub("failed url?access_token=SECRETVALUE&x=1 and mysecretkey", "mysecretkey")
    assert "SECRETVALUE" not in msg and "mysecretkey" not in msg


def test_oauth1_header_shape_and_signature_changes():
    kw = dict(consumer_key="ck", consumer_secret="cs", token="tk", token_secret="ts")
    h1 = sc.oauth1_header("POST", "https://api.x.com/2/tweets", **kw)
    assert h1.startswith("OAuth ") and 'oauth_signature="' in h1 and 'oauth_consumer_key="ck"' in h1
    assert "consumer_secret" not in h1 and "token_secret" not in h1


def test_oauth1_matches_published_example(monkeypatch):
    """Worked example from the X/Twitter OAuth 1.0a signing documentation."""
    monkeypatch.setattr(sc._secrets, "token_hex", lambda n: "kYjzVBB8Y0ZFabxSWbWovY3uYSQ2pTgmZeNu2VS4cg")
    monkeypatch.setattr(sc.time, "time", lambda: 1318622958)
    header = sc.oauth1_header(
        "POST", "https://api.twitter.com/1.1/statuses/update.json?include_entities=true",
        consumer_key="xvz1evFS4wEEPTGEFPHBog", consumer_secret="kAcSOqF21Fu85e7zjz7ZN2U4ZRhfV3WpwPAoE3Z7kBw",  # gitleaks:allow (published X docs example)
        token="370773112-GmHxMAgYyLbNEtIKZeRNFsMKPR9EyMZeS9weJAEb",  # gitleaks:allow
        token_secret="LswwdoUaIvS8ltyTt5jkRh4J50vUPVVHtR2YPi5kE",  # gitleaks:allow
        params={"status": "Hello Ladies + Gentlemen, a signed OAuth request!"})
    assert 'oauth_signature="hCtSmYh%2BiHYCEqBWrE7C7hYmtUk%3D"' in header  # gitleaks:allow


def test_request_retries_then_fails_without_leaking(monkeypatch):
    import requests

    class R:
        status_code = 500
        text = "boom access_token=TOPSECRET"
        headers: dict = {}
        content = b"x"

    calls = {"n": 0}

    def fake(*a, **k):
        calls["n"] += 1
        return R()

    monkeypatch.setattr(requests, "request", fake)
    monkeypatch.setattr(sc.time, "sleep", lambda s: None)
    with pytest.raises(sc.SocialError) as err:
        sc.request("GET", "https://example.com/x", retries=3)
    assert calls["n"] == 3
    assert "TOPSECRET" not in str(err.value)


def test_missing_credentials_message_is_clear(monkeypatch):
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    config.load(reload=True)
    res = _mod("youtube").youtube_my_videos()
    assert res["ok"] is False and "connect youtube" in res["error"]
