import json
import re

import pytest

from nymrax import config, mcp_server, tools
from nymrax.integrations import base, n8n, news, websearch


@pytest.fixture(autouse=True)
def demo(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    config.load(reload=True)
    base.load_enabled()
    yield


def _live(monkeypatch, tmp_path, integ):
    """Leave demo mode with a config for one integration."""
    import yaml
    (tmp_path / "config.yaml").write_text(yaml.safe_dump({"integrations": integ}), encoding="utf-8")
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    config.load(reload=True)


class Resp:
    def __init__(self, data=None, text="", status=200):
        self._d, self.text, self.status_code = data, text or (json.dumps(data) if data is not None else ""), status
        self.ok = status < 400
        self.content = self.text.encode()

    def json(self):
        return self._d

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(self.status_code)


def test_integration_fields():
    assert n8n.INTEGRATION.category == "automation" and n8n.INTEGRATION.docs == "integrations/n8n.md"
    assert any(s.env == "N8N_API_KEY" and not s.optional for s in n8n.INTEGRATION.secrets)
    assert n8n.INTEGRATION.settings["enabled"] is False and "base_url" in n8n.INTEGRATION.settings
    assert news.INTEGRATION.category == "info" and news.INTEGRATION.settings["enabled"] is True
    assert {s.env for s in websearch.INTEGRATION.secrets} == {"BRAVE_API_KEY", "TAVILY_API_KEY", "PERPLEXITY_API_KEY"}
    assert all(s.optional for s in websearch.INTEGRATION.secrets)
    for name in ("n8n", "news", "websearch"):
        assert base.get(name) is not None


def test_n8n_read_tools_demo():
    assert "Morning news digest" in tools.get("n8n_list_workflows")()
    assert "error" in tools.get("n8n_executions")(status="error")
    assert not tools.get("n8n_list_workflows").outward


def test_n8n_gated_tools_pending():
    for name, args in (("n8n_set_active", {"workflow_id": "w1", "active": True}),
                       ("n8n_reactivate", {"workflow_id": "w1"})):
        t = tools.get(name)
        assert t.outward
        res = t(**args)
        assert res["status"] == "pending_approval"


def test_n8n_trigger_safe_and_unsafe(tmp_path, monkeypatch):
    _live(monkeypatch, tmp_path, {"n8n": {"enabled": True, "webhooks": {
        "ask-nymrax": {"path": "ask-nymrax", "safe": True, "read_only": True}, "sync": {"url": "https://n8n.example.com/webhook/sync"}}}})
    monkeypatch.setenv("N8N_WEBHOOK_SECRET", "s3cret")
    seen = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        seen.update(url=url, headers=headers, json=json)
        return Resp(text="ok")

    monkeypatch.setattr(n8n.requests, "post", fake_post)
    assert n8n.n8n_trigger("ask-nymrax", {"a": 1}) == "ok"
    assert seen["url"] == "http://localhost:5678/webhook/ask-nymrax"
    assert seen["headers"]["X-Nymrax-Key"] == "s3cret"
    seen.clear()
    res = n8n.n8n_trigger("sync")
    assert res["status"] == "pending_approval" and not seen
    assert "don't know" in n8n.n8n_trigger("nope")


def test_n8n_api_calls(tmp_path, monkeypatch):
    _live(monkeypatch, tmp_path, {"n8n": {"enabled": True, "base_url": "http://n8n.test:5678/"}})
    monkeypatch.setenv("N8N_API_KEY", "k")
    calls = []

    def fake_request(method, url, headers=None, timeout=None, **kw):
        calls.append((method, url, headers["X-N8N-API-KEY"]))
        if url.endswith("/workflows"):
            return Resp({"data": [{"id": "1", "name": "A", "active": True}]})
        return Resp({})

    monkeypatch.setattr(n8n.requests, "request", fake_request)
    assert "A (id 1)" in n8n.n8n_list_workflows()
    n8n.n8n_reactivate.run_unguarded_for_tests("1")
    assert [c[1].rsplit("/", 1)[-1] for c in calls[1:]] == ["deactivate", "activate"]
    assert calls[0][2] == "k" and calls[0][1].startswith("http://n8n.test:5678/api/v1/")
    assert n8n.health()[0]


def test_news_parse_rss_and_atom():
    rss = "<rss><channel><item><title>One</title><link>http://a</link><description>&lt;b&gt;hi&lt;/b&gt;</description></item></channel></rss>"
    atom = '<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Two</title><link href="http://b"/></entry></feed>'
    assert news.parse_feed(rss, "S")[0]["url"] == "http://a"
    assert news.parse_feed(atom, "S")[0]["title"] == "Two"
    with pytest.raises(ValueError):
        news.parse_feed('<!DOCTYPE x [<!ENTITY a "b">]><rss/>')


def test_news_demo_and_triggers():
    assert "demo data" in tools.get("news")()
    hit = tools.match("what's the latest news about automation")
    assert hit and hit[0].name == "news" and hit[1] == {"topic": "automation"}
    assert tools.match("headlines")[0].name == "news"
    assert tools.match("search the web for news on cats")[0].name == "web_search"


def test_news_live_filters(tmp_path, monkeypatch):
    _live(monkeypatch, tmp_path, {"news": {"enabled": True, "feeds": [{"name": "T", "url": "http://f"}]}})
    xml = "<rss><channel><item><title>Robots arrive</title></item><item><title>Cooking tips</title></item></channel></rss>"
    monkeypatch.setattr(news.requests, "get", lambda *a, **k: Resp(text=xml))
    out = news.news("robots")
    assert "Robots arrive" in out and "Cooking" not in out


def test_web_search_demo_and_trigger():
    assert "demo data" in tools.get("web_search")("cats")
    hit = tools.match("look up the best router for home")
    assert hit[0].name == "web_search" and hit[1]["query"] == "the best router for home"


@pytest.mark.parametrize("backend,key", [("brave", "BRAVE_API_KEY"), ("tavily", "TAVILY_API_KEY"),
                                         ("perplexity", "PERPLEXITY_API_KEY"), ("searxng", "")])
def test_web_search_backends(tmp_path, monkeypatch, backend, key):
    _live(monkeypatch, tmp_path, {"websearch": {"enabled": True, "backend": backend}})
    if key:
        monkeypatch.setenv(key, "k")
    payloads = {
        "brave": {"web": {"results": [{"title": "T1", "url": "http://u1", "description": "<b>d</b>"}]}},
        "tavily": {"answer": "ANS", "results": [{"title": "T1", "url": "http://u1", "content": "d"}]},
        "perplexity": {"choices": [{"message": {"content": "ANS"}}], "citations": ["http://u1"]},
        "searxng": {"results": [{"title": "T1", "url": "http://u1", "content": "d"}]},
    }
    monkeypatch.setattr(websearch.requests, "get", lambda *a, **k: Resp(payloads[backend]))
    monkeypatch.setattr(websearch.requests, "post", lambda *a, **k: Resp(payloads[backend]))
    out = websearch.web_search("q")
    assert "http://u1" in out
    if backend in {"tavily", "perplexity"}:
        assert "ANS" in out


def test_web_search_missing_key(tmp_path, monkeypatch):
    _live(monkeypatch, tmp_path, {"websearch": {"enabled": True, "backend": "tavily"}})
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    assert "TAVILY_API_KEY" in websearch.web_search("q")


# ---------------------------------------------------------------- MCP (SDK not required)
def test_mcp_specs_and_gated_request_tools():
    specs = {s["name"]: s for s in mcp_server.tool_specs()}
    assert {"ask_nymrax", "list_approvals", "vault_search", "vault_read", "run_department"} <= set(specs)
    assert "weather" in specs and "news" in specs
    assert "n8n_set_active" not in specs and "request_n8n_set_active" in specs
    assert specs["request_n8n_set_active"]["inputSchema"]["required"] == ["workflow_id"]
    for s in specs.values():
        assert re.fullmatch(r"[A-Za-z0-9_-]+", s["name"]) and s["inputSchema"]["type"] == "object"


def test_mcp_call_handlers(tmp_path):
    assert "demo data" in mcp_server.call("news", {})
    out = mcp_server.call("request_n8n_set_active", {"workflow_id": "w9", "active": False})
    assert "Filed for the owner's approval" in out and "Nothing has been done" in out
    assert "w9" in mcp_server.call("list_approvals", {})
    assert mcp_server.call("n8n_set_active", {"workflow_id": "w9"}).startswith("error: unknown tool")
    assert mcp_server.call("nope", {}).startswith("error")


def test_mcp_vault_read_is_confined(tmp_path):
    from nymrax.memory import vault
    vault.write("notes/a.md", "hello vault")
    assert mcp_server.vault_read("notes/a.md") == "hello vault\n" or "hello vault" in mcp_server.vault_read("notes/a.md")
    assert "outside the vault" in mcp_server.vault_read("../config.yaml")
    assert "outside the vault" in mcp_server.vault_read("../../etc/passwd")
    assert "hello" in mcp_server.call("vault_search", {"query": "hello vault"})


def test_mcp_ask_and_department():
    assert mcp_server.call("ask_nymrax", {"text": "weather"})
    assert mcp_server.call("run_department", {"dept": "executive", "goal": "brief me"})
