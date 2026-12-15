import json

import pytest
from flask import Flask

from nymrax import config
from nymrax.router import core, openai_compat


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    monkeypatch.setenv("NYMRAX_API_TOKEN", "test-token-123")
    config.load(reload=True)
    calls = []

    def fake_handle(text, *, surface="cli", user="owner", session=""):
        calls.append((text, surface, session))
        return {"answer": f"echo: {text}", "route": "test"}

    monkeypatch.setattr(core, "handle", fake_handle)
    app = Flask("t")
    openai_compat.register(app)
    openai_compat.register(app)  # idempotent
    c = app.test_client()
    c.calls = calls
    return c


H = {"Authorization": "Bearer test-token-123"}


def test_requires_token(client):
    assert client.get("/v1/models").status_code == 401
    r = client.post("/v1/chat/completions", json={"messages": []}, headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401 and r.get_json()["error"]["type"] == "authentication_error"


def test_models(client):
    r = client.get("/v1/models", headers=H)
    assert r.status_code == 200 and r.get_json()["data"][0]["id"] == "nymrax"


def test_non_stream(client):
    body = {"model": "nymrax", "messages": [
        {"role": "system", "content": "ignored"}, {"role": "user", "content": "old"},
        {"role": "assistant", "content": "x"},
        {"role": "user", "content": [{"type": "text", "text": "hello"}, {"type": "image_url", "image_url": {}}]}]}
    r = client.post("/v1/chat/completions", json=body, headers={**H, "X-Session-Id": "phone 1!"})
    j = r.get_json()
    assert r.status_code == 200 and j["object"] == "chat.completion"
    assert j["choices"][0]["message"] == {"role": "assistant", "content": "echo: hello"}
    assert client.calls == [("hello", "api", "openai:phone1")]


def test_stream(client):
    r = client.post("/v1/chat/completions", headers=H,
                    json={"stream": True, "messages": [{"role": "user", "content": "stream me please"}]})
    assert r.mimetype == "text/event-stream"
    lines = [ln[6:] for ln in r.get_data(as_text=True).split("\n\n") if ln.startswith("data: ")]
    assert lines[-1] == "[DONE]"
    chunks = [json.loads(x) for x in lines[:-1]]
    assert chunks[0]["choices"][0]["delta"]["role"] == "assistant"
    assert "".join(c["choices"][0]["delta"].get("content", "") for c in chunks) == "echo: stream me please"
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"


def test_bad_requests(client):
    assert client.post("/v1/chat/completions", json={"messages": [{"role": "assistant", "content": "x"}]},
                       headers=H).status_code == 400
    assert client.post("/v1/chat/completions", data="not json", headers=H).status_code == 400


def test_router_error_is_generic(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(core, "handle", boom)
    r = client.post("/v1/chat/completions", headers=H, json={"messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 500 and "secret detail" not in r.get_data(as_text=True)


def test_works_with_real_server_app(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    monkeypatch.setenv("NYMRAX_API_TOKEN", "test-token-123")
    config.load(reload=True)
    from nymrax.router import server

    app = server.create_app()
    openai_compat.register(app)
    r = app.test_client().post("/v1/chat/completions", headers=H,
                               json={"messages": [{"role": "user", "content": "hello there"}]})
    assert r.status_code == 200 and r.get_json()["choices"][0]["message"]["content"]
