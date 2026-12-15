import time

import pytest

from nymrax import config, tools


@pytest.fixture()
def cams(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    config.load(reload=True)
    from nymrax.integrations import cameras
    return cameras


def test_integration_fields(cams):
    i = cams.INTEGRATION
    assert i.name == "cameras" and i.pip_extra == "vision"
    assert i.settings["enabled"] is False and i.settings["interval_seconds"] == 300
    assert i.settings["history_days"] == 14 and i.settings["alert_on_change"] is True
    assert i.docs == "integrations/cameras.md"


def test_tools_registered_and_not_gated(cams):
    for name in ("look", "camera_history", "camera_digest"):
        t = tools.get(name)
        assert t is not None and not t.outward


def test_demo_look_and_history(cams):
    out = cams.look()
    assert "front door" in out and "living room" in out
    assert "front door" in cams.look("front door")
    hist = cams.camera_history("front door", 1)
    assert "front door" in hist
    assert "digest" in cams.camera_digest(24).lower()
    assert cams.snapshot("front door")[:2] == b"\xff\xd8"


def test_env_expansion_and_redaction(cams, monkeypatch):
    monkeypatch.setenv("CAM1_PASSWORD", "s3cret")
    url = cams.expand_env("rtsp://admin:${CAM1_PASSWORD}@10.0.0.5/stream")
    assert url == "rtsp://admin:s3cret@10.0.0.5/stream"
    assert "s3cret" not in cams.redact(url)


def test_prune_and_unknown_camera(cams):
    cams.record("front door", "old", ts=time.time() - 60 * 86400)
    cams.record("front door", "new")
    texts = [r["description"] for r in cams.history("front door", hours=24 * 90)]
    assert texts == ["new"]
    with pytest.raises(ValueError):
        cams.snapshot("nope")


def test_change_detection_and_watch(cams, monkeypatch):
    assert not cams.significant_change("A quiet porch.", "A quiet porch.")
    assert cams.significant_change("A quiet porch with a bike.", "A delivery driver walks up carrying boxes.")
    sent = []
    monkeypatch.setattr(cams, "_alert", sent.append)
    last = {"front door": "Somebody is standing at a totally different spot with a red car."}
    alerts = cams.watch_once(last)
    assert alerts and sent and "front door" in sent[0]
    cams.run_camera_watch(max_cycles=2, sleep=lambda s: None)


def test_health_demo(cams):
    ok, _ = cams.health()
    assert ok
