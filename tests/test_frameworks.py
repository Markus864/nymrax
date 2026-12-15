"""CrewAI departments, the LangGraph planner and briefing, the LangChain bridge. Offline."""
from __future__ import annotations

import pytest

from nymrax import config, tools
from nymrax.approvals import queue, requires_approval
from nymrax.departments import crewai_runtime as rt
from nymrax.departments import registry
from nymrax.models.providers import resolve
from nymrax.toolschema import json_schema, validate


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    config.load(reload=True)
    yield
    config.load(reload=True)


# ------------------------------------------------------------------ test tools
@tools.tool("fw_read", "read something. Args: n (int)", integration="core")
def fw_read(n: int, label: str = "") -> str:
    return f"read {n} {label}".strip()


@tools.tool("fw_write", "write a note. Args: text", integration="core", writes=True)
def fw_write(text: str) -> str:
    return f"wrote {text}"


SENT: list[str] = []


@tools.tool("fw_post", "post publicly. Args: text", integration="core")
@requires_approval("post_content", summary=lambda text: f"post {text}", name="tests.fw.post")
def fw_post(text: str) -> str:
    SENT.append(text)
    return "posted"


# ------------------------------------------------------------------ schemas
def test_toolschema_validates_and_describes():
    t = tools.get("fw_read")
    assert validate(t, {"n": "3"}) == {"n": 3}
    with pytest.raises(ValueError, match="bad arguments"):
        validate(t, {"n": "three"})
    with pytest.raises(ValueError):
        validate(t, {"n": 1, "evil": True})  # unknown arguments are refused
    with pytest.raises(ValueError):
        validate(t, ["n", 1])
    schema = json_schema(t)
    assert schema["required"] == ["n"] and schema["additionalProperties"] is False


def test_tool_kinds():
    assert tools.is_read_only(tools.get("fw_read"))
    assert not tools.is_read_only(tools.get("fw_write"))
    assert tools.get("fw_post").outward and not tools.is_read_only(tools.get("fw_post"))


# ------------------------------------------------------------------ CrewAI bridge
def _enabled(monkeypatch):
    from nymrax.router import core
    monkeypatch.setattr(core, "_enabled_tools", lambda: tools.all_tools())


def test_tier_decides_which_tools_a_crew_gets(monkeypatch):
    _enabled(monkeypatch)
    names = ["fw_*"]
    ro = {t.name for t in rt.tools_for("readonly", names)}
    pr = {t.name for t in rt.tools_for("propose", names)}
    ex = {t.name for t in rt.tools_for("execute", names)}
    assert ro == pr == {"fw_read"}
    assert ex == {"fw_read", "fw_write", "fw_post"}
    assert {t.name for t in rt.tools_for("execute", ["fw_r*"])} == {"fw_read"}


@pytest.mark.skipif(not rt.CREWAI_AVAILABLE, reason="crewai not installed")
def test_crewai_tool_validates_and_outward_only_files_a_request(monkeypatch):
    read = rt.to_crewai_tool(tools.get("fw_read"))
    assert read.name == "fw_read" and read._run(n=2) == "read 2"
    assert "tool error" in read._run(n="x")
    post = rt.to_crewai_tool(tools.get("fw_post"))
    assert "approval" in post.description
    out = post._run(text="hello world")
    assert "approve" in out and SENT == []
    assert any(r.action_kind == "post_content" for r in queue.list_pending())


def test_departments_have_tool_lists():
    depts = registry.all_departments()
    assert "calendar_list" in depts["executive"].tools
    assert "vault_search" in depts["finance"].tools
    assert "x_post" in depts["marketing"].tools


def test_transient_errors():
    assert rt.is_transient(TimeoutError())
    assert rt.is_transient(RuntimeError("503 Service Unavailable"))
    assert not rt.is_transient(ValueError("bad prompt"))


def test_demo_department_run_and_tiers():
    from nymrax.departments import crew
    res = crew.run_department("finance", "check my subscriptions")
    assert res["ok"] and res["tier"] == "propose" and res["queue_id"]
    assert res["engine"] == "demo_pipeline"


# ------------------------------------------------------------------ provider resolution
def test_review_model_on_other_provider_does_not_inherit_main_base_url(tmp_path):
    (tmp_path / "config.yaml").write_text(
        "model:\n  provider: ollama\n  name: m1\n  base_url: http://192.0.2.5:11434\n"
        "  review_provider: anthropic\n  review_name: claude-haiku-5-5\n", encoding="utf-8")
    import os
    os.environ.pop("NYMRAX_DEMO")
    try:
        config.load(reload=True)
        assert resolve("main") == ("ollama", "m1", "http://192.0.2.5:11434")
        p, m, base = resolve("review")
        assert (p, m) == ("anthropic", "claude-haiku-5-5") and "192.0.2.5" not in base
    finally:
        os.environ["NYMRAX_DEMO"] = "1"
        config.load(reload=True)


# ------------------------------------------------------------------ LangChain bridge
def test_langchain_bridge():
    from nymrax.langchain_tools import LANGCHAIN_AVAILABLE, to_langchain_tool
    if not LANGCHAIN_AVAILABLE:
        pytest.skip("langchain-core not installed")
    lt = to_langchain_tool(tools.get("fw_read"))
    assert lt.name == "fw_read" and lt.invoke({"n": 5}) == "read 5"


# ------------------------------------------------------------------ LangGraph planner
class FakeChat:
    """Scripted chat model: returns queued AIMessages, records what it saw."""

    def __init__(self, replies):
        self.replies, self.seen, self.bound = list(replies), [], None

    def bind_tools(self, tool_list):
        self.bound = [t.name for t in tool_list]
        return self

    def invoke(self, messages):
        self.seen.append(messages)
        return self.replies.pop(0)


def _planner(monkeypatch, replies, tier="default"):
    from langchain_core.messages import AIMessage  # noqa: F401
    from nymrax.planner import loop
    _enabled(monkeypatch)
    fake = FakeChat(replies)
    monkeypatch.setitem(loop._MODEL_OVERRIDE, "model", fake)
    loop.reset()
    return loop, fake


def test_planner_runs_tools_and_recovers(monkeypatch):
    pytest.importorskip("langgraph")
    from langchain_core.messages import AIMessage
    loop, fake = _planner(monkeypatch, [
        AIMessage(content="", tool_calls=[{"name": "nope", "args": {}, "id": "1"}]),
        AIMessage(content="", tool_calls=[{"name": "fw_read", "args": {"n": "x"}, "id": "2"}]),
        AIMessage(content="", tool_calls=[{"name": "fw_read", "args": {"n": 7}, "id": "3"}]),
        AIMessage(content="The answer is 7."),
    ])
    out = loop.run("read seven", session="s1", max_rounds=5)
    assert out["answer"] == "The answer is 7." and out["route"] == "planner+tools"
    oks = [c["ok"] for c in out["tool_calls"]]
    assert oks == [False, False, True]
    assert "fw_read" in fake.bound


def test_planner_salvages_inline_json_and_keeps_history(monkeypatch):
    pytest.importorskip("langgraph")
    from langchain_core.messages import AIMessage
    loop, fake = _planner(monkeypatch, [
        AIMessage(content='{"name": "fw_read", "arguments": {"n": 4}}'),
        AIMessage(content="Four."),
        AIMessage(content="You asked about four."),
    ])
    assert loop.run("read four", session="s2")["answer"] == "Four."
    assert loop.run("what did I ask?", session="s2")["answer"] == "You asked about four."
    history = [getattr(m, "content", "") for m in fake.seen[-1]]
    assert "read four" in history


def test_planner_untrusted_surface_gets_read_tools_only(monkeypatch):
    pytest.importorskip("langgraph")
    from langchain_core.messages import AIMessage
    loop, fake = _planner(monkeypatch, [
        AIMessage(content="", tool_calls=[{"name": "fw_post", "args": {"text": "hi"}, "id": "1"}]),
        AIMessage(content="ok"),
    ])
    out = loop.run("post hi", session="s3", site_tier="low_trust")
    assert "fw_post" not in fake.bound and out["tool_calls"][0]["ok"] is False
    assert SENT == [] and not queue.list_pending()


def test_planner_outward_tool_only_files_request(monkeypatch):
    pytest.importorskip("langgraph")
    from langchain_core.messages import AIMessage
    loop, _ = _planner(monkeypatch, [
        AIMessage(content="", tool_calls=[{"name": "fw_post", "args": {"text": "launch"}, "id": "1"}]),
        AIMessage(content="Filed for approval."),
    ])
    loop.run("post launch", session="s4")
    assert SENT == [] and any(r.action_kind == "post_content" for r in queue.list_pending())


def test_fast_path():
    from nymrax.planner.fast_path import fast_path
    assert fast_path("thanks") == "Anytime."
    assert fast_path("what time is it?").startswith("It's")
    assert fast_path("what time does the store open on sunday and where is it?") is None


# ------------------------------------------------------------------ briefing graph + job kinds
def test_briefing_graph_posts_and_lists_missing_sources(monkeypatch):
    pytest.importorskip("langgraph")
    from nymrax import notify
    from nymrax.work import briefing
    sent = []
    monkeypatch.setattr(notify, "SINKS", [lambda text, level: sent.append(text)])
    res = briefing.morning_brief()
    assert res["ok"] and sent and sent[0] == res["answer"]


def test_dispatcher_kinds(monkeypatch):
    from nymrax.work import dispatcher
    from nymrax.work import queue as wq
    called = []
    dispatcher.KINDS["fw_kind"] = lambda item: called.append(item["id"]) or {"ok": True, "answer": "x"}
    jid = wq.enqueue(dept="agent_ops", goal="g", title="t", meta={"kind": "fw_kind"})
    dispatcher.run_item(wq.get(jid))
    assert called == [jid]
    bad = wq.enqueue(dept="agent_ops", goal="g", title="t2", meta={"kind": "tool", "tool": "fw_post"})
    assert dispatcher.run_item(wq.get(bad))["ok"] is False  # scheduled tools must be read-only


def test_not_before_defers_execution_until_due(monkeypatch):
    import time as _t
    from nymrax.approvals import gate
    SENT.clear()
    res = fw_post("later", not_before=_t.time() + 3600)
    qid = res["queue_id"]
    rec = queue.get(qid)
    assert rec.payload["not_before"] > _t.time()
    queue.approve(qid, by="owner", via="cli")
    out = gate.execute_approved(qid)
    assert out["deferred"] and SENT == []
    assert gate.run_deferred() == [] and SENT == []
    real = _t.time
    monkeypatch.setattr(gate.time, "time", lambda: real() + 7200)
    ran = gate.run_deferred()
    assert ran and ran[0]["ok"] and SENT == ["later"]
    assert gate.run_deferred() == []  # at most once
