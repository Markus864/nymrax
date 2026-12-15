"""Vision endpoint tests. Offline, demo mode."""
from __future__ import annotations

import io

import pytest

from nymrax import config
from nymrax.router import server, vision_api

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    monkeypatch.delenv("NYMRAX_API_TOKEN", raising=False)
    config.load(reload=True)
    app = server.create_app()
    # create_app() already registers /vision/ask
    yield app.test_client()
    config.load(reload=True)


def _post(client, image=JPEG, question="what is this?"):
    data = {"question": question}
    if image is not None:
        data["image"] = (io.BytesIO(image), "frame.jpg", "image/jpeg")
    return client.post("/vision/ask", data=data, content_type="multipart/form-data")


def test_demo_answer(client):
    r = _post(client)
    assert r.status_code == 200
    body = r.get_json()
    assert isinstance(body["answer"], str) and body["answer"]
    assert body.get("demo") is True


def test_missing_image(client):
    r = _post(client, image=None)
    assert r.status_code == 400


def test_empty_image(client):
    assert _post(client, image=b"").status_code == 400


def test_too_large(client, monkeypatch):
    monkeypatch.setattr(vision_api, "MAX_IMAGE_BYTES", 100)
    assert _post(client, image=JPEG + b"\x00" * 200).status_code == 413


def test_live_mode_calls_model(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    monkeypatch.delenv("NYMRAX_API_TOKEN", raising=False)
    config.load(reload=True)
    seen = {}

    def fake_chat(text, **kw):
        seen["text"], seen["kw"] = text, kw
        return "a red mug on a desk"

    monkeypatch.setattr("nymrax.models.chat", fake_chat)
    app = server.create_app()
    # create_app() already registers /vision/ask
    r = _post(app.test_client(), question="what is this?")
    assert r.get_json() == {"answer": "a red mug on a desk"}
    assert seen["kw"]["images"] == [JPEG] and seen["kw"]["purpose"] == "main"
    config.load(reload=True)


def test_live_rejects_non_image(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    monkeypatch.delenv("NYMRAX_API_TOKEN", raising=False)
    config.load(reload=True)
    app = server.create_app()
    # create_app() already registers /vision/ask
    assert _post(app.test_client(), image=b"not an image").status_code == 400
    config.load(reload=True)


def test_token_required_when_set(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    monkeypatch.setenv("NYMRAX_API_TOKEN", "secret-token")
    config.load(reload=True)
    app = server.create_app()
    # create_app() already registers /vision/ask
    c = app.test_client()
    assert _post(c).status_code == 401
    data = {"image": (io.BytesIO(JPEG), "f.jpg", "image/jpeg")}
    r = c.post("/vision/ask", data=data, content_type="multipart/form-data",
               headers={"Authorization": "Bearer secret-token"})
    assert r.status_code == 200
    config.load(reload=True)
