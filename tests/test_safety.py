"""The safety rules that keep Nymrax approve-first. Offline, demo mode."""
from __future__ import annotations

import threading

import pytest

from nymrax import config, tools
from nymrax.approvals import gate, queue, requires_approval
from nymrax.router import core, server


@pytest.fixture(autouse=True)
def demo_home(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    monkeypatch.delenv("NYMRAX_API_TOKEN", raising=False)
    config.load(reload=True)
    yield
    config.load(reload=True)


CALLS: list[str] = []


@requires_approval("other", summary=lambda note: f"test action {note}", name="tests.safety.count")
def counted_action(note: str) -> str:
    CALLS.append(note)
    return "done"


# ------------------------------------------------------------------ surfaces
def test_coding_agents_refused_from_untrusted_surfaces():
    out = core.handle("ask claude to delete my repo", surface="mcp")
    assert out.get("refused") and "owner" in out["answer"]
    assert core.handle("ask claude to tidy notes", surface="cli")["route"] == "delegate"


def test_untrusted_surface_cannot_approve():
    rec = queue.enqueue(action_kind="other", summary="x", requested_by="t", payload={})
    out = core.handle(f"approve {rec.queue_id}", surface="n8n")
    assert "can't be decided" in out["answer"]
    assert queue.get(rec.queue_id).status == queue.PENDING


def test_billed_avatar_hidden_from_model_and_mcp():
    core._ensure_loaded()
    t = tools.get("start_avatar_session")
    assert t is not None and not t.model_callable
    assert t not in core._model_tools()
    from nymrax import mcp_server

    assert "start_avatar_session" not in {s["name"] for s in mcp_server.tool_specs()}
    assert core.handle("start an avatar session", surface="mcp").get("refused")


# ------------------------------------------------------------------ gate
def test_secret_shaped_content_is_never_queued():
    fake_key = "sk-" + "x" * 32  # built at runtime so secret scanners stay quiet
    out = counted_action(f"my api_key={fake_key}")
    assert out["status"] == "held"
    assert queue.list_pending() == []


def test_approved_action_runs_at_most_once_even_when_racing():
    CALLS.clear()
    qid = counted_action("race")["queue_id"]
    queue.approve(qid, via="cli")
    results = []
    threads = [threading.Thread(target=lambda: results.append(gate.execute_approved(qid))) for _ in range(5)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert CALLS == ["race"]
    assert sum(1 for r in results if r.get("result") == "done") >= 1
    assert gate.execute_approved(qid)["note"] == "already executed"


def test_failed_action_can_be_retried():
    state = {"fail": True}

    @requires_approval("other", summary=lambda: "flaky", name="tests.safety.flaky")
    def flaky() -> str:
        if state["fail"]:
            raise RuntimeError("service down")
        return "ok"

    qid = flaky()["queue_id"]
    queue.approve(qid, via="cli")
    assert gate.execute_approved(qid)["ok"] is False
    state["fail"] = False
    assert gate.execute_approved(qid) == {"ok": True, "result": "ok"}


def test_expiry_never_approves():
    rec = queue.enqueue(action_kind="other", summary="old", requested_by="t", payload={})
    import time

    path = queue._find(rec.queue_id)
    rec.created_at = time.time() - 365 * 86400
    queue._write(rec, path)
    queue.housekeep()
    assert queue.get(rec.queue_id).status != queue.APPROVED


# ------------------------------------------------------------------ HTTP
@pytest.fixture()
def http():
    return server.create_app().test_client()


def test_cross_site_requests_refused(http):
    r = http.post("/ask", json={"text": "hi"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_non_json_posts_refused(http):
    r = http.post("/ask", data='{"text":"hi"}', content_type="text/plain")
    assert r.status_code == 415


def test_forwarded_calls_need_a_token(http):
    assert http.get("/status").status_code == 200
    assert http.get("/status", headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 401


def test_token_required_when_set(http, monkeypatch):
    monkeypatch.setenv("NYMRAX_API_TOKEN", "t" * 32)
    assert http.get("/status").status_code == 401
    assert http.get("/status", headers={"Authorization": "Bearer " + "t" * 32}).status_code == 200
    assert http.get("/health").status_code == 200


def test_serve_refuses_open_host_without_token():
    with pytest.raises(SystemExit):
        server.serve(host="0.0.0.0", port=9999)


def test_secret_in_dict_value_is_caught():
    @requires_approval("other", summary=lambda config: "cfg", name="tests.safety.cfg")
    def push_config(config: dict) -> str:
        return "ok"

    out = push_config({"token": "abcd1234efgh5678"})  # gitleaks:allow (fake value)
    assert out["status"] == "held"


def test_unfinished_approved_request_is_not_archived():
    state = {"fail": True}

    @requires_approval("other", summary=lambda: "keep me", name="tests.safety.keep")
    def keep() -> str:
        raise RuntimeError("down")

    qid = keep()["queue_id"]
    queue.approve(qid, via="cli")
    gate.execute_approved(qid)
    queue.housekeep(now=__import__("time").time() + 365 * 86400)
    assert any(r.queue_id == qid for r in queue._all_in_queue())


def test_preview_ends_on_a_whole_word():
    from nymrax.integrations import _social_common as sc

    text = "Three things I learned building my own AI assistant this month: start with one daily job, " * 3
    out = sc.summarize_text(text)
    assert out.endswith("...") and text.startswith(out[:-3]) and text[len(out) - 3] == " "
