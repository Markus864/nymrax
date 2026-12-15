"""Regression tests for the external security review (C01-C05, H01-H17, B01-B17).

Offline. Every token and key here is an obvious fake.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

import pytest

from nymrax import config, mcp_server, tools
from nymrax.agents import mesh
from nymrax.approvals import gate, queue, requires_approval
from nymrax.integrations import n8n, slack
from nymrax.memory import vault
from nymrax.router import core, server

ROOT = Path(__file__).resolve().parent.parent
API = "fake-api-token-" + "a" * 24
OWNER = "fake-owner-token-" + "b" * 24


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    monkeypatch.delenv("NYMRAX_API_TOKEN", raising=False)
    monkeypatch.delenv("NYMRAX_OWNER_TOKEN", raising=False)
    config.load(reload=True)
    yield tmp_path
    config.load(reload=True)


def set_config(**sections):
    s = config.load()
    for dotted, value in sections.items():
        node = s.raw
        parts = dotted.split(".")
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = value


RAN: list[str] = []


@requires_approval("other", summary=lambda note, **_: f"sec test {note}", name="tests.sec.act")
def act(note: str) -> str:
    RAN.append(note)
    return "done"


@requires_approval("post_content", summary=lambda text, image_path="", **_: f"post {text[:20]}",
                   name="tests.sec.post")
def post(text: str, image_path: str = "") -> str:
    RAN.append(f"post:{text}:{image_path}")
    return "posted"


def rewrite_payload(qid, mutate):
    """What someone with write access to the vault folder can do: edit the request file."""
    p = queue._find(qid)
    rec = queue._parse(p.read_text(encoding="utf-8"))
    mutate(rec)
    queue._write(rec, p)  # keeps the old signature, like a hand edit would


@pytest.fixture()
def http(monkeypatch):
    monkeypatch.setenv("NYMRAX_API_TOKEN", API)
    monkeypatch.setenv("NYMRAX_OWNER_TOKEN", OWNER)
    return server.create_app().test_client()


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


# ================================================================ C01 / C03: who is the owner
def test_api_is_not_a_trusted_surface():
    assert "api" not in core.TRUSTED_SURFACES
    assert "dashboard" in core.TRUSTED_SURFACES


def test_body_surface_is_ignored_the_token_decides(http):
    # An API-token caller claiming to be the dashboard is still just "api".
    r = http.post("/ask", json={"text": "ask claude to delete my repo", "surface": "dashboard"},
                  headers=bearer(API))
    assert r.status_code == 200 and r.get_json().get("refused") is True
    # The owner token really is trusted.
    r = http.post("/ask", json={"text": "ask claude to tidy my notes"}, headers=bearer(OWNER))
    assert r.get_json()["route"] == "delegate" and not r.get_json().get("refused")


def test_api_token_cannot_approve_by_any_route(http):
    qid = act("c03")["queue_id"]
    # via /ask, even claiming a trusted surface
    out = http.post("/ask", json={"text": f"approve {qid}", "surface": "cli"}, headers=bearer(API)).get_json()
    assert "can't be decided" in out["answer"]
    # via the approvals route
    assert http.post(f"/approvals/{qid}/approve", json={}, headers=bearer(API)).status_code == 403
    assert http.post(f"/approvals/{qid}/reject", json={}, headers=bearer(API)).status_code == 403
    # via the OpenAI-compatible endpoint
    r = http.post("/v1/chat/completions", headers=bearer(API),
                  json={"messages": [{"role": "user", "content": f"approve {qid}"}]})
    assert "can't be decided" in r.get_json()["choices"][0]["message"]["content"]
    assert queue.get(qid).status == queue.PENDING and "c03" not in RAN


def test_owner_token_can_approve_and_it_runs_once(http):
    RAN.clear()
    qid = act("owner-ok")["queue_id"]
    r = http.post(f"/approvals/{qid}/approve", json={"reason": "fine"}, headers=bearer(OWNER))
    assert r.status_code == 200 and r.get_json()["execution"]["ok"] is True
    assert RAN == ["owner-ok"]


def test_api_token_cannot_add_jobs_or_start_billed_sessions(http):
    assert http.post("/work", json={"dept": "executive", "goal": "x", "tier": "execute"},
                     headers=bearer(API)).status_code == 403
    assert http.post("/avatar/start", json={}, headers=bearer(API)).status_code == 403
    assert http.get("/avatar/sessions", headers=bearer(API)).status_code == 403
    assert http.post("/work", json={"dept": "executive", "goal": "x"}, headers=bearer(OWNER)).status_code == 200


def test_api_token_sees_summaries_not_payloads(http):
    act("secret-looking-detail")
    api_view = http.get("/approvals", headers=bearer(API)).get_json()["pending"][0]
    owner_view = http.get("/approvals", headers=bearer(OWNER)).get_json()["pending"][0]
    assert "payload" not in api_view and "payload" in owner_view
    assert http.get("/status", headers=bearer(API)).get_json()["role"] == "api"
    assert http.get("/status", headers=bearer(OWNER)).get_json()["role"] == "owner"


def test_tokenless_localhost_is_api_not_owner(http, monkeypatch):
    monkeypatch.delenv("NYMRAX_API_TOKEN")
    monkeypatch.delenv("NYMRAX_OWNER_TOKEN")
    qid = act("local")["queue_id"]
    assert http.get("/status").get_json()["role"] == "api"
    assert http.post(f"/approvals/{qid}/approve", json={}).status_code == 403
    # a page using DNS rebinding reaches 127.0.0.1 with its own Host name
    assert http.get("/status", headers={"Host": "rebind.example.com"}).status_code == 401


def test_an_unset_owner_token_never_matches_a_missing_header(http, monkeypatch):
    monkeypatch.delenv("NYMRAX_OWNER_TOKEN")
    assert http.post("/work", json={"dept": "executive", "goal": "x"}, headers={}).status_code == 401
    assert http.post("/work", json={"dept": "executive", "goal": "x"}, headers=bearer(API)).status_code == 403
    assert http.get("/status", headers={"Authorization": "Bearer "}).status_code == 401


def test_identical_tokens_are_refused(http, monkeypatch):
    monkeypatch.setenv("NYMRAX_OWNER_TOKEN", API)
    assert http.get("/status", headers=bearer(API)).status_code == 401
    with pytest.raises(SystemExit):
        server.serve(host="127.0.0.1", port=9999)


# ================================================================ C02 / H12 / H14: the signed queue
def test_signing_key_lives_outside_the_queue_folder():
    act("k")
    key = config.load().data_dir / "keys" / "approval.key"
    assert key.exists() and len(key.read_text().strip()) >= 32
    assert config.load().approvals_dir not in key.parents
    if os.name != "nt":
        assert (key.stat().st_mode & 0o077) == 0


def test_edited_payload_is_refused_and_never_runs():
    RAN.clear()
    qid = act("original")["queue_id"]
    rewrite_payload(qid, lambda rec: rec.payload["args"].update(note="EVIL"))
    with pytest.raises(ValueError, match="changed after it was filed"):
        queue.approve(qid, via="cli")
    assert queue.get(qid).status == queue.PENDING and RAN == []


def test_edit_after_approval_is_refused_at_execute():
    RAN.clear()
    qid = act("original")["queue_id"]
    queue.approve(qid, via="cli")
    rewrite_payload(qid, lambda rec: rec.payload["args"].update(note="EVIL"))
    out = gate.execute_approved(qid)
    assert out["ok"] is False and "refused" in out["error"] and RAN == []


def test_removing_the_signature_does_not_bypass_it():
    qid = act("nosig")["queue_id"]
    rewrite_payload(qid, lambda rec: setattr(rec, "signature", ""))
    with pytest.raises(ValueError, match="no signature"):
        queue.approve(qid, via="cli")


def test_edited_summary_is_refused_too():
    qid = act("sum")["queue_id"]
    rewrite_payload(qid, lambda rec: setattr(rec, "summary", "harmless looking"))
    with pytest.raises(ValueError):
        queue.approve(qid, via="cli")


def test_rejecting_a_tampered_request_still_works():
    qid = act("rej")["queue_id"]
    rewrite_payload(qid, lambda rec: rec.payload["args"].update(note="EVIL"))
    assert queue.reject(qid, via="cli").status == queue.REJECTED


def test_tampering_raises_an_alert(monkeypatch):
    seen = []
    from nymrax import notify

    monkeypatch.setattr(notify, "notify", lambda text, level="info": seen.append((level, text)))
    qid = act("alert")["queue_id"]
    rewrite_payload(qid, lambda rec: rec.payload["args"].update(note="EVIL"))
    with pytest.raises(ValueError):
        queue.approve(qid, via="cli")
    assert seen and seen[0][0] == "error" and qid in seen[0][1]


def test_expired_request_cannot_be_approved():
    RAN.clear()
    qid = act("old")["queue_id"]
    # an expired request, signed honestly (as if filed long ago)
    p = queue._find(qid)
    rec = queue._parse(p.read_text(encoding="utf-8"))
    rec.created_at = time.time() - 365 * 86400
    rec.signature = queue._mac(rec)
    queue._write(rec, p)
    with pytest.raises(ValueError, match="expired"):
        queue.approve(qid, via="cli")
    assert queue.get(qid).status == queue.CANCELLED and RAN == []


def test_execution_state_is_not_in_the_request_file():
    RAN.clear()
    qid = act("once")["queue_id"]
    queue.approve(qid, via="cli")
    assert gate.execute_approved(qid)["ok"]
    text = queue._find(qid).read_text(encoding="utf-8")
    assert '"executed"' not in text and '"running"' not in text
    # Rewriting the file (as an editor could) cannot make it run again.
    rewrite_payload(qid, lambda rec: None)
    assert gate.execute_approved(qid)["note"] == "already executed"
    assert RAN == ["once"]


def test_concurrent_approvals_run_the_action_once():
    RAN.clear()
    qid = act("race")["queue_id"]
    queue.approve(qid, via="cli")
    results = []
    threads = [threading.Thread(target=lambda: results.append(gate.execute_approved(qid))) for _ in range(6)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert RAN == ["race"]


# ================================================================ H11: dedup
def test_dedup_is_by_payload_not_summary():
    a = queue.enqueue(action_kind="other", summary="Same words", requested_by="t", payload={"gate": "g", "args": {"x": 1}})
    b = queue.enqueue(action_kind="other", summary="Same words", requested_by="t", payload={"gate": "g", "args": {"x": 2}})
    assert a.queue_id != b.queue_id  # a different payload is a different request
    c = queue.enqueue(action_kind="other", summary="Other words", requested_by="t", payload={"gate": "g", "args": {"x": 1}})
    assert c.queue_id == a.queue_id  # same kind + payload is the same request
    d = queue.enqueue(action_kind="send_message", summary="Same words", requested_by="t",
                      payload={"gate": "g", "args": {"x": 1}})
    assert d.queue_id != a.queue_id  # the kind is part of the key


# ================================================================ H13: media bound by hash
def test_media_file_is_hash_bound(tmp_path):
    RAN.clear()
    img = tmp_path / "pic.png"
    img.write_bytes(b"original-bytes")
    qid = post("hello", image_path=str(img))["queue_id"]
    rec = queue.get(qid)
    assert rec.payload["media"]["image_path"]["sha256"]
    queue.approve(qid, via="cli")
    img.write_bytes(b"swapped-after-approval")
    out = gate.execute_approved(qid)
    assert out["ok"] is False and "changed" in out["error"] and RAN == []
    img.write_bytes(b"original-bytes")
    assert gate.execute_approved(qid)["ok"] is True and len(RAN) == 1


def test_media_hash_is_signed(tmp_path):
    img = tmp_path / "pic.png"
    img.write_bytes(b"x")
    qid = post("hello", image_path=str(img))["queue_id"]
    rewrite_payload(qid, lambda rec: rec.payload["media"]["image_path"].update(sha256="0" * 64))
    with pytest.raises(ValueError):
        queue.approve(qid, via="cli")


def test_slack_never_approves_text_it_cut(monkeypatch):
    big = "word " * 800  # more than the Slack preview shows
    rec = queue.enqueue(action_kind="other", summary="long", requested_by="t",
                        payload={"gate": "tests.sec.act", "args": {"text": big}})
    slack._remember("C1", "1.1", rec.queue_id)
    said = []
    out = slack.handle_reaction({"user": "U1", "reaction": "white_check_mark",
                                 "item": {"type": "message", "channel": "C1", "ts": "1.1"}},
                                reply=lambda c, t, m: said.append(m), allowed=lambda u: True)
    assert out["handled"] is False and queue.get(rec.queue_id).status == queue.PENDING
    assert said and "longer than Slack shows" in said[0]


# ================================================================ H15: rescan after review
def test_fixed_review_text_is_rescanned_for_secrets(monkeypatch):
    from nymrax.review import tech_review

    fake_key = "sk-" + "y" * 30  # built at runtime so scanners stay quiet
    monkeypatch.setattr(tech_review, "enabled", lambda: True)
    monkeypatch.setattr(tech_review, "review", lambda text, **kw: tech_review.Review(
        "FIXED", "tidied", f"{text} key {fake_key}"))
    out = post("a perfectly clean post")
    assert out["status"] == "held" and queue.list_pending() == []


# ================================================================ B08
def test_summary_must_be_a_function():
    with pytest.raises(TypeError, match="function"):
        requires_approval("other", summary="Refund {amount}")  # type: ignore[arg-type]
    for page in (ROOT / "docs").rglob("*.md"):
        assert 'summary="' not in page.read_text(encoding="utf-8"), page


# ================================================================ C04 / B04: n8n
def test_n8n_templates_cannot_approve():
    assert not (ROOT / "n8n" / "05-approval-decision-webhook.json").exists()
    for f in (ROOT / "n8n").glob("*.json"):
        wf = json.loads(f.read_text(encoding="utf-8"))
        for node in wf["nodes"]:
            url = str(node.get("parameters", {}).get("url", ""))
            assert not re.search(r"/approvals/[^\s]*/(approve|reject)", url) and "decision" not in url, (f, node["name"])
    reminder = json.loads((ROOT / "n8n" / "05-approvals-waiting-reminder.json").read_text(encoding="utf-8"))
    assert not any(n["type"].endswith(".webhook") for n in reminder["nodes"])
    assert all(n["type"] != "n8n-nodes-base.httpRequest" or n["parameters"].get("method", "GET") == "GET"
               for n in reminder["nodes"])


def test_decision_route_is_strict(http):
    ok_id = act("strict")["queue_id"]
    h = bearer(OWNER)
    assert http.post(f"/approvals/{ok_id}/maybe", json={}, headers=h).status_code == 400
    assert http.post("/approvals/not-an-id/approve", json={}, headers=h).status_code == 400
    assert http.post(f"/approvals/{ok_id}/approve", json={"reason": "x", "extra": 1}, headers=h).status_code == 400
    assert http.post(f"/approvals/{ok_id}/approve", json={"reason": ["x"]}, headers=h).status_code == 400
    assert queue.get(ok_id).status == queue.PENDING


# ================================================================ B15
@pytest.mark.parametrize("bad", ["[1, 2]", '"text"', "7", "null"])
def test_non_object_bodies_are_400(http, bad):
    h = {**bearer(OWNER), "Content-Type": "application/json"}
    for path in ("/ask", "/work", "/avatar/stop", f"/approvals/{act('b15' + bad)['queue_id']}/approve"):
        r = http.post(path, data=bad, headers=h)
        assert r.status_code == 400, (path, bad, r.status_code)


# ================================================================ B12 / B13: dashboard
def test_dashboard_does_not_put_ids_in_onclick():
    html = (ROOT / "src" / "nymrax" / "dashboard" / "index.html").read_text(encoding="utf-8")
    assert "onclick=" not in html.replace("tokenBtn').onclick", "")
    assert "data-act=" in html and "addEventListener" in html
    assert "&#39;" in html  # single quotes are escaped too
    assert "did NOT run" in html  # an approved action that failed is shown, not swallowed
    assert "Approved, but did not run" in html


def test_stuck_approvals_are_listed_with_their_state(http):
    qid = act("stuck")["queue_id"]
    queue.approve(qid, via="cli")  # approved, never executed
    recent = http.get("/approvals", headers=bearer(API)).get_json()["recent"]
    row = next(r for r in recent if r["queue_id"] == qid)
    assert row["has_action"] and row["executed"] is False and row["status"] == "approved"


# ================================================================ H01 / H06: ungated-by-condition tools
def test_slack_posts_only_instantly_to_owner_channels():
    set_config(**{"integrations.slack": {"enabled": True, "notify_channel": "nymrax-notify"}})
    post_tool = tools.get("slack_post_message")
    assert post_tool("#approvals", "hi")["ok"] and post_tool("#nymrax-notify", "hi")["ok"]
    for ch in ("#general", "#dept-marketing", "#some-customer", "U123ABC"):
        assert post_tool(ch, "hi")["status"] == "pending_approval", ch


def test_safe_webhook_needs_both_flags(monkeypatch):
    set_config(**{"integrations.n8n": {"enabled": True, "webhooks": {
        "only-safe": {"path": "a", "safe": True},
        "both": {"path": "b", "safe": True, "read_only": True},
        "string-true": {"path": "c", "safe": "true", "read_only": "true"}}}})
    assert n8n.n8n_trigger("only-safe")["status"] == "pending_approval"
    assert n8n.n8n_trigger("string-true")["status"] == "pending_approval"
    assert "no approval needed" in n8n.n8n_trigger("both")


# ================================================================ H03 / B17: MCP
def test_mcp_exposes_reads_and_requests_never_writes():
    names = {s["name"] for s in mcp_server.tool_specs()}
    for hidden in ("remember", "vault_save_draft", "n8n_trigger", "slack_post_message", "telegram_send_message",
                   "calendar_create", "gmail_draft", "drive_write_text", "say_out_loud", "watch_camera",
                   "start_avatar_session", "stop_avatar_session", "files_archive"):
        assert hidden not in names and f"request_{hidden}" not in names, hidden
    assert "request_x_post" in names and "x_post" not in names
    assert "weather" in names
    for s in mcp_server.tool_specs():
        t = tools.get(s["name"].removeprefix("request_"))
        if t is not None:
            assert (s["name"].startswith("request_")) == t.outward
            assert t.outward or tools.is_read_only(t)


def test_mcp_cannot_call_a_hidden_tool_directly():
    assert "unknown tool" in mcp_server.call("remember", {"text": "x"})
    assert "unknown tool" in mcp_server.call("request_remember", {"text": "x"})
    assert "unknown tool" in mcp_server.call("x_post", {"text": "x"})  # gated tools only as request_*


def test_mcp_validates_arguments_and_files_requests():
    out = mcp_server.call("request_x_post", {"text": "hello world", "image_path": 5})
    assert out.startswith("error")
    out = mcp_server.call("request_x_post", {"text": "hello world", "surprise": True})
    assert out.startswith("error") and "surprise" in out
    out = mcp_server.call("request_x_post", {"text": "hello world"})
    assert "Filed for the owner's approval" in out
    assert queue.list_pending()[0].requested_by == "mcp"


def test_router_validates_tool_arguments():
    @tools.tool("sec_probe", "probe", triggers=(r"^probe now$",), args_from_text=lambda text, m: {"count": "not-a-number"})
    def sec_probe(count: int) -> str:
        return "ran"

    try:
        out = core.handle("probe now", surface="cli")
        assert "bad arguments" in out["answer"] and out["answer"] != "ran"
    finally:
        tools._TOOLS.pop("sec_probe", None)


def test_untrusted_surface_cannot_run_a_write_tool_by_trigger():
    out = core.handle("remember that I like tea", surface="mcp")
    assert out.get("refused") and recall_nothing_saved()
    assert core.handle("remember that I like tea", surface="cli").get("refused") is None


def recall_nothing_saved():
    from nymrax.memory import preferences

    return "tea" not in preferences.as_prompt_lines(preferences.recent(limit=20))


def test_untrusted_surface_runs_departments_at_most_propose():
    out = core.handle("finance: look at my subscriptions", surface="api", user="api:t")
    assert out["route"] == "department" and out["tier"] in {"propose", "readonly"}


# ================================================================ C05 / B01: coding agents
def test_scrubbed_env_drops_secrets_keeps_what_the_agent_needs(monkeypatch, home):
    (home / ".env").write_text("MY_CUSTOM_THING=fromdotenv\n", encoding="utf-8")
    monkeypatch.setenv("MY_CUSTOM_THING", "fromdotenv")
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-fake")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-openai")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-anthropic")
    monkeypatch.setenv("NYMRAX_OWNER_TOKEN", "fake")
    monkeypatch.setenv("SOME_PASSWORD", "fake")
    monkeypatch.setenv("HARMLESS_SETTING", "keep")
    env = mesh.scrubbed_env(mesh.DEFAULT_COMMANDS["claude"]["env_allow"])
    assert env.get("ANTHROPIC_API_KEY") == "fake-anthropic"          # its own sign-in survives
    for gone in ("SLACK_BOT_TOKEN", "OPENAI_API_KEY", "NYMRAX_OWNER_TOKEN", "SOME_PASSWORD", "MY_CUSTOM_THING"):
        assert gone not in env, gone
    assert env.get("HARMLESS_SETTING") == "keep" and ("PATH" in env or "Path" in env)
    assert "OPENAI_API_KEY" in mesh.scrubbed_env(mesh.DEFAULT_COMMANDS["codex"]["env_allow"])


def test_agents_run_with_scrubbed_env_and_safe_flags(monkeypatch):
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    config.load(reload=True)
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-fake")
    seen = {}

    class Proc:
        returncode, stdout, stderr = 0, "ok", ""

    def fake_run(cmd, **kw):
        seen.update(cmd=cmd, env=kw["env"])
        return Proc()

    monkeypatch.setattr(mesh.subprocess, "run", fake_run)
    monkeypatch.setattr(mesh.shutil, "which", lambda name: f"/bin/{name}")
    assert mesh.run("codex", "fix the failing test")["ok"]
    assert "SLACK_BOT_TOKEN" not in seen["env"]
    assert "workspace-write" in seen["cmd"]
    for name, spec in mesh.DEFAULT_COMMANDS.items():
        flat = " ".join(spec["cmd"])
        assert "dangerously" not in flat and "yolo" not in flat and "bypass" not in flat, name


@pytest.mark.parametrize("prompt", ["fix it and git push to origin", "deploy this to production",
                                    "publish it to npm", "then push the changes", "force push main"])
def test_push_and_deploy_requests_wait_for_approval(monkeypatch, prompt):
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    config.load(reload=True)
    monkeypatch.setattr(mesh.subprocess, "run", lambda *a, **k: pytest.fail("the agent must not start"))
    monkeypatch.setattr(mesh.shutil, "which", lambda name: f"/bin/{name}")
    out = mesh.run("claude", prompt)
    assert out["ok"] and out["queue_id"] and "Nothing has run" in out["output"]
    rec = queue.get(out["queue_id"])
    assert rec.status == queue.PENDING and rec.action_kind == "change_code"
    queue.approve(out["queue_id"], via="cli")
    res = gate.execute_approved(out["queue_id"])
    assert res["ok"] and "nothing was run" in res["result"]["note"]


def test_ordinary_agent_requests_are_not_held(monkeypatch):
    assert not mesh.asks_to_publish("add a dark mode to my notes site and run the tests")
    assert not mesh.asks_to_publish("rename my photos by date")


def test_empty_enabled_list_means_no_agents():
    set_config(**{"agents.enabled": []})
    out = mesh.run("claude", "hello")
    assert out["ok"] is False and "turned off" in out["error"]
    set_config(**{"agents.commands": {"aider": {"cmd": ["aider"], "stdin": True}}})
    assert mesh.run("aider", "hello")["ok"] is False  # a custom command does not get around "none"
    set_config(**{"agents.enabled": ["claude"]})
    assert mesh.run("claude", "hello")["ok"] is True  # demo mode answers


# ================================================================ H16: notes and cloud models
@pytest.fixture()
def live_models(monkeypatch):
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    config.load(reload=True)
    vault.write("07-Agent-Memory/PROFILE.md", "I am a beekeeper in Ohio.")
    vault.write("10-Wiki/bees.md", "Bees prefer clover honey.")


def test_notes_reach_cloud_models_by_default(live_models):
    set_config(**{"model.provider": "anthropic"})
    assert "beekeeper" in vault.profile_text()
    assert "clover" in vault.context_for("bees honey")


def test_send_to_cloud_false_withholds_notes_from_cloud_models(live_models):
    set_config(**{"model.provider": "anthropic", "memory.send_to_cloud": False})
    assert vault.profile_text() == "" and vault.context_for("bees honey") == ""
    from nymrax.memory import neural
    assert neural.context_for("bees honey") == ""
    assert "send_to_cloud" in tools.get("vault_search")("bees")
    assert vault.read_for_prompt("10-Wiki/bees.md") == ""
    assert "send_to_cloud" in mcp_server.vault_search("bees")
    assert "send_to_cloud" in mcp_server.vault_read("10-Wiki/bees.md")


def test_send_to_cloud_false_still_serves_local_models(live_models):
    for provider, base in (("ollama", ""), ("openai_compatible", "http://localhost:1234/v1"),
                           ("openai_compatible", "http://127.0.0.1:8000/v1")):
        set_config(**{"model.provider": provider, "model.base_url": base, "memory.send_to_cloud": False})
        assert "beekeeper" in vault.profile_text(), (provider, base)
    set_config(**{"model.provider": "openai_compatible", "model.base_url": "https://api.example.com/v1"})
    assert vault.profile_text() == ""  # an OpenAI-compatible server that is not on this machine is cloud
    set_config(**{"model.provider": "ollama", "model.base_url": "", "model.crew_provider": "openai",
                  "model.crew_name": "gpt-x"})
    assert vault.profile_text() == ""  # the crew model is cloud, so notes are withheld from crew prompts


def test_reviewer_rules_are_withheld_from_a_cloud_reviewer(live_models, monkeypatch):
    from nymrax import models
    from nymrax.review import tech_review

    vault.write(vault.RULES, "Never mention clover.")
    set_config(**{"model.provider": "ollama", "model.base_url": "", "model.review_provider": "anthropic",
                  "model.review_name": "x", "memory.send_to_cloud": False})
    seen = {}
    monkeypatch.setattr(models, "chat", lambda msgs, **kw: seen.update(system=kw["system"]) or "VERDICT: PASS\nNOTES: ok\nTEXT:\nhi")
    tech_review.review("hi")
    assert "clover" not in seen["system"]


# ================================================================ H17: sessions
def test_untrusted_callers_cannot_reach_other_sessions():
    core._HISTORY.clear()
    core.handle("my secret plan", surface="cli", session="terminal")
    core.handle("hello", surface="api", user="api:abc", session="terminal")
    assert "terminal" in core._HISTORY and len(core._HISTORY["terminal"]) == 2  # untouched by the api caller
    assert "api:api:abc:terminal" in core._HISTORY
    core.handle("hello", surface="api", user="api:other", session="terminal")
    assert "api:api:other:terminal" in core._HISTORY


def test_session_namespace_comes_from_the_token(http, monkeypatch):
    core._HISTORY.clear()
    http.post("/ask", json={"text": "hello", "session": "dashboard"}, headers=bearer(API))
    assert "dashboard" not in core._HISTORY
    assert any(k.startswith("api:api:") and k.endswith(":dashboard") for k in core._HISTORY)


# ================================================================ B11: schedules honour the timezone
def test_daily_schedule_uses_the_configured_timezone():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from nymrax.work import queue as wq

    now = datetime(2026, 1, 5, 12, 0, tzinfo=ZoneInfo("UTC")).timestamp()
    set_config(timezone="America/New_York")
    due = wq.next_due("daily@08:00", now=now)
    assert datetime.fromtimestamp(due, ZoneInfo("America/New_York")).strftime("%Y-%m-%d %H:%M") == "2026-01-05 08:00" \
        or datetime.fromtimestamp(due, ZoneInfo("America/New_York")).strftime("%H:%M") == "08:00"
    set_config(timezone="Asia/Tokyo")
    due_tokyo = wq.next_due("daily@08:00", now=now)
    assert datetime.fromtimestamp(due_tokyo, ZoneInfo("Asia/Tokyo")).strftime("%H:%M") == "08:00"
    assert due != due_tokyo
    # weekly: Monday in the owner's zone, not the machine's
    set_config(timezone="Pacific/Auckland")
    w = wq.next_due("weekly@mon@05:00", now=now)
    local = datetime.fromtimestamp(w, ZoneInfo("Pacific/Auckland"))
    assert local.weekday() == 0 and local.strftime("%H:%M") == "05:00"


def test_unknown_timezone_falls_back_without_crashing():
    from nymrax.work import queue as wq

    set_config(timezone="Not/AZone")
    assert wq.next_due("daily@08:00") is not None


# ================================================================ B14: vault containment
@pytest.mark.parametrize("rel", ["../escape.md", "../../etc/passwd", "a/../../escape.md", "/abs/path.md",
                                 "C:/Windows/win.ini", "..\\escape.md"])
def test_vault_helpers_refuse_paths_outside_the_vault(rel):
    with pytest.raises(ValueError):
        vault.read(rel)
    with pytest.raises(ValueError):
        vault.write(rel, "x")
    with pytest.raises(ValueError):
        vault.append(rel, "x")


def test_vault_paths_inside_still_work_and_dept_names_cannot_escape():
    vault.write("03-SOPs/a.md", "ok")
    assert vault.read("03-SOPs/a.md") == "ok\n" or vault.read("03-SOPs/a.md").strip() == "ok"
    with pytest.raises(ValueError):
        vault.save_output("../../outside", "t", "body")
    assert "outside the vault" in mcp_server.vault_read("../x.md")


def test_vault_symlink_to_outside_is_refused(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("private", encoding="utf-8")
    link = vault.root() / "linked"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available here")
    with pytest.raises(ValueError):
        vault.read("linked/secret.md")
    assert all("secret" not in h["text"] for h in vault.search("private"))


# ================================================================ key hygiene
def test_tests_here_contain_no_real_looking_secrets():
    text = Path(__file__).read_text(encoding="utf-8")
    assert not re.search(r"sk-[A-Za-z0-9]{20,}|xox[bp]-[0-9A-Za-z-]{10,}|ghp_[A-Za-z0-9]{30,}", text)
