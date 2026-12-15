"""Cost guard (threshold fallback, exempt agents, alerts, breakdown), the claude_cli provider and the
provider fallback chain. Offline: providers and subprocess are mocked."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from nymrax import config, models, notify
from nymrax.cost import guard
from nymrax.models import providers


def _setup(tmp_path, monkeypatch, yaml=""):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    (tmp_path / "config.yaml").write_text(
        "model:\n  provider: openai\n  name: big\ncost:\n  daily_cap_usd: 1.0\n" + yaml, encoding="utf-8")
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    config.load(reload=True)


@pytest.fixture()
def alerts(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "notify", lambda text, level="info": sent.append((level, text)))
    return sent


def stub(monkeypatch, name, reply="ok", err=None, usage=None, calls=None):
    def fn(msgs, *, system, model, base_url, temperature, max_tokens, images, timeout):
        if calls is not None:
            calls.append((name, model))
        if err:
            raise err
        return reply, usage or {"in": 100, "out": 100}
    monkeypatch.setitem(providers.PROVIDERS, name, fn)


# ------------------------------------------------------------------ cost guard
def test_threshold_routes_paid_agents_to_local_model(tmp_path, monkeypatch, alerts):
    _setup(tmp_path, monkeypatch, "  fallback_model: llama-test\n")
    calls = []
    stub(monkeypatch, "openai", "paid", calls=calls)
    stub(monkeypatch, "ollama", "local", calls=calls)
    assert models.chat("hi", agent_id="writer") == "paid"
    guard.record(agent_id="x", provider="openai", model="big", cost_usd=0.85)
    assert guard.should_use_local("writer") and not guard.is_suspended("writer")
    r = models.chat_full("hi", agent_id="writer")
    assert r.text == "local" and r.routed_local and calls[-1] == ("ollama", "llama-test")
    assert guard.status()["local_calls_routed"] == 1 and guard.status()["fallback_active"]


def test_cap_stops_paid_but_never_local(tmp_path, monkeypatch, alerts):
    _setup(tmp_path, monkeypatch)
    stub(monkeypatch, "openai")
    stub(monkeypatch, "ollama", "local")
    guard.record(agent_id="x", provider="openai", model="big", cost_usd=1.5)
    assert models.chat("hi", agent_id="writer") == "local"  # chain goes local at the cap
    with pytest.raises(models.SpendCapError):
        models.chat("hi", agent_id="writer", fallback=False)
    assert models.chat("hi", provider="ollama", model="m", agent_id="writer") == "local"


def test_exempt_agents_keep_their_model(tmp_path, monkeypatch, alerts):
    _setup(tmp_path, monkeypatch, "  exempt_agents: ['security_*', review]\n")
    calls = []
    stub(monkeypatch, "openai", "paid", calls=calls)
    stub(monkeypatch, "ollama", "local", calls=calls)
    guard.record(agent_id="x", provider="openai", model="big", cost_usd=1.5)
    assert guard.is_exempt("security_watch") and not guard.is_exempt("writer")
    assert not guard.should_use_local("security_watch") and not guard.is_suspended("security_watch")
    assert models.chat("hi", agent_id="security_watch") == "paid"


def test_alerts_fire_once_per_level_per_day(tmp_path, monkeypatch, alerts):
    _setup(tmp_path, monkeypatch)
    guard.record(agent_id="a", provider="openai", model="big", cost_usd=0.3)
    assert alerts == []
    guard.record(agent_id="a", provider="openai", model="big", cost_usd=0.25)   # 0.55: the 50% alert
    guard.record(agent_id="a", provider="openai", model="big", cost_usd=0.05)
    assert [lv for lv, _ in alerts] == ["warning"] and "50%" in alerts[0][1]
    guard.record(agent_id="a", provider="openai", model="big", cost_usd=0.3)    # 0.9: 80%
    guard.record(agent_id="a", provider="openai", model="big", cost_usd=0.2)    # 1.1: 100%
    guard.record(agent_id="a", provider="openai", model="big", cost_usd=0.2)
    assert len(alerts) == 3 and "80%" in alerts[1][1] and "100%" in alerts[2][1]
    assert "paused" in alerts[2][1] and guard.status()["alerts_sent"] == ["0.5", "0.8", "1"]


def test_alert_failure_never_breaks_a_call(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(notify, "notify", lambda *a, **k: 1 / 0)
    assert guard.record(agent_id="a", provider="openai", model="big", cost_usd=0.6) == 0.6


def test_breakdown_and_cost_rules(tmp_path, monkeypatch, alerts):
    _setup(tmp_path, monkeypatch, "  pricing:\n    openai/priced: [1.0, 1.0]\n")
    guard.record(agent_id="a", provider="openai", model="big", cost_usd=0.2)
    guard.record(agent_id="b", provider="openai", model="priced", tokens_in=100, tokens_out=100, cost_usd=0.0001)
    guard.record(agent_id="b", provider="ollama", model="m", tokens_in=999, tokens_out=999, cost_usd=5)
    st = guard.status()
    assert {a["agent"]: a["usd"] for a in st["by_agent"]} == {"a": 0.2, "b": 0.2}  # own price wins; free is free
    assert {p["provider"] for p in st["by_provider"]} == {"openai", "ollama"}
    assert st["total_usd"] == 0.4 and {"day", "cap_usd", "used_fraction", "by_model"} <= set(st)


def test_old_database_without_routed_column_is_upgraded(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    import sqlite3
    con = sqlite3.connect(str(tmp_path / "cost.db"))
    con.execute("CREATE TABLE spend (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, day TEXT, agent_id TEXT, "
                "provider TEXT, model TEXT, tokens_in INTEGER, tokens_out INTEGER, seconds REAL, cost_usd REAL)")
    con.commit()
    con.close()
    guard.record(agent_id="a", provider="openai", model="big", cost_usd=0.1)
    assert guard.status()["total_usd"] == 0.1


def test_review_calls_never_get_swapped_to_a_weaker_model(tmp_path, monkeypatch, alerts):
    _setup(tmp_path, monkeypatch)
    stub(monkeypatch, "openai", err=models.ModelError("down"))
    stub(monkeypatch, "ollama", "local")
    guard.record(agent_id="x", provider="openai", model="big", cost_usd=0.9)
    with pytest.raises(models.ModelError, match="down"):
        models.chat("hi", purpose="review", agent_id="review")


# ------------------------------------------------------------------ fallback chain
def test_model_fallback_chain_on_error(tmp_path, monkeypatch, alerts):
    _setup(tmp_path, monkeypatch, "model_unused: 1\n")
    (tmp_path / "config.yaml").write_text(
        "model:\n  provider: openai\n  name: big\n  fallback:\n    - gemini/g-model\n    - {provider: ollama, name: tiny}\n"
        "cost:\n  daily_cap_usd: 100\n", encoding="utf-8")
    config.load(reload=True)
    calls = []
    stub(monkeypatch, "openai", err=models.ModelError("HTTP 500"), calls=calls)
    monkeypatch.setitem(providers.PROVIDERS, "gemini", lambda *a, **k: (_ for _ in ()).throw(ValueError("bad json")))
    stub(monkeypatch, "ollama", "from ollama", calls=calls)
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    r = models.chat_full("hi")
    assert r.text == "from ollama" and r.provider == "ollama" and len(r.tried) == 2
    assert [c[0] for c in calls] == ["openai", "ollama"]


def test_single_candidate_error_is_unchanged_and_explicit_provider_skips_chain(tmp_path, monkeypatch, alerts):
    _setup(tmp_path, monkeypatch)
    stub(monkeypatch, "openai", err=models.ModelError("exact message"))
    with pytest.raises(models.ModelError, match="^exact message$"):
        models.chat("hi")
    (tmp_path / "config.yaml").write_text("model:\n  provider: openai\n  fallback: [ollama]\n", encoding="utf-8")
    config.load(reload=True)
    stub(monkeypatch, "ollama", "local")
    with pytest.raises(models.ModelError, match="^exact message$"):
        models.chat("hi", provider="openai")  # naming the provider means exactly that provider


def test_chain_never_reaches_paid_provider_after_cap(tmp_path, monkeypatch, alerts):
    _setup(tmp_path, monkeypatch)
    (tmp_path / "config.yaml").write_text(
        "model:\n  provider: ollama\n  fallback: [openai]\ncost:\n  daily_cap_usd: 1\n", encoding="utf-8")
    config.load(reload=True)
    calls = []
    stub(monkeypatch, "ollama", err=models.ModelError("ollama down"), calls=calls)
    stub(monkeypatch, "openai", "paid", calls=calls)
    guard.record(agent_id="x", provider="openai", model="big", cost_usd=2)
    with pytest.raises(models.ModelError):
        models.chat("hi", agent_id="writer")
    assert [c[0] for c in calls] == ["ollama"]  # the paid hop was refused by the cap check


def test_bad_fallback_entries_are_skipped(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    (tmp_path / "config.yaml").write_text("model:\n  fallback: [nonsense, 'openai/x']\n", encoding="utf-8")
    config.load(reload=True)
    assert providers.fallback_chain() == [("openai", "x", providers.CATALOG["openai"].default_base_url)]


# ------------------------------------------------------------------ claude_cli
def _cli_setup(tmp_path, monkeypatch, extra=""):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    (tmp_path / "config.yaml").write_text("model:\n  provider: claude_cli\n  name: sonnet\ncost:\n  daily_cap_usd: 5\n" + extra,
                                          encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda n: "/bin/claude" if n == "claude" else None)
    config.load(reload=True)


def test_claude_cli_headless_json_usage_and_cost(tmp_path, monkeypatch, alerts):
    _cli_setup(tmp_path, monkeypatch)
    seen = {}

    def run(cmd, **kw):
        seen.update(cmd=cmd, **kw)
        out = {"type": "result", "subtype": "success", "is_error": False, "result": "Hello back",
               "total_cost_usd": 0.0123, "usage": {"input_tokens": 10, "cache_read_input_tokens": 5, "output_tokens": 7}}
        return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")
    monkeypatch.setattr(subprocess, "run", run)
    r = models.chat_full([{"role": "user", "content": "Hello"}], system="Be brief", agent_id="a1")
    assert r.text == "Hello back" and r.provider == "claude_cli"
    c = seen["cmd"]
    assert c[:4] == ["/bin/claude", "-p", "--output-format", "json"] and c[c.index("--tools") + 1] == ""
    assert {"--strict-mcp-config", "--disable-slash-commands"} <= set(c) and c[c.index("--setting-sources") + 1] == "project"
    assert "--no-session-persistence" in c and c[c.index("--model") + 1] == "sonnet"
    assert "Hello" in seen["input"] and "Be brief" in seen["input"] and "Hello" not in " ".join(c)
    assert guard.status()["total_usd"] == 0.0123  # the CLI's own reported cost is what gets recorded
    row = guard.status()["by_agent"][0]
    assert row["agent"] == "a1"


def test_claude_cli_errors(tmp_path, monkeypatch, alerts):
    _cli_setup(tmp_path, monkeypatch)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(
        cmd, 1, json.dumps({"type": "result", "is_error": True, "result": "Claude usage limit reached"}), ""))
    with pytest.raises(models.ModelError, match="usage limit"):
        models.chat("x")
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(cmd, 2, "", "boom"))
    with pytest.raises(models.ModelError, match="exit 2"):
        models.chat("x")
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd, 1)))
    with pytest.raises(models.ModelError, match="timed out"):
        models.chat("x")
    monkeypatch.setattr(shutil, "which", lambda n: None)
    with pytest.raises(models.ModelError, match="not found"):
        models.chat("x")
    monkeypatch.setattr(shutil, "which", lambda n: "/bin/claude")
    with pytest.raises(models.ModelError, match="images"):
        models.chat("x", images=[b"x"])


def test_claude_cli_plain_text_and_chain_fallback(tmp_path, monkeypatch, alerts):
    _cli_setup(tmp_path, monkeypatch, "model_x: 1\n")
    (tmp_path / "config.yaml").write_text("model:\n  provider: claude_cli\n  fallback: [ollama]\ncost:\n  daily_cap_usd: 5\n",
                                          encoding="utf-8")
    config.load(reload=True)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(cmd, 0, "plain words\n", ""))
    assert models.chat("x") == "plain words"
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(cmd, 1, "", "limit"))
    stub(monkeypatch, "ollama", "local answer")
    assert models.chat("x") == "local answer"


def test_claude_cli_env_is_scrubbed(tmp_path, monkeypatch, alerts):
    _cli_setup(tmp_path, monkeypatch)
    monkeypatch.setenv("SLACK_BOT_TOKEN", "should-not-leak")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ok-to-pass")
    got = {}

    def run(cmd, **kw):
        got.update(kw)
        return subprocess.CompletedProcess(cmd, 0, '{"result": "x", "usage": {}}', "")
    monkeypatch.setattr(subprocess, "run", run)
    models.chat("x")
    assert "SLACK_BOT_TOKEN" not in got["env"] and got["env"].get("ANTHROPIC_API_KEY") == "ok-to-pass"


def test_claude_cli_in_catalog_and_needs_no_key():
    info = providers.CATALOG["claude_cli"]
    assert info.env_key == "" and "claude_cli" in providers.PROVIDERS


def test_image_mime_is_sniffed():
    import base64
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 30).decode()
    jpg = base64.b64encode(b"\xff\xd8\xff" + b"0" * 30).decode()
    webp = base64.b64encode(b"RIFF\x00\x00\x00\x00WEBPVP8 ").decode()
    assert [providers._mime(x) for x in (png, jpg, webp)] == ["image/png", "image/jpeg", "image/webp"]
