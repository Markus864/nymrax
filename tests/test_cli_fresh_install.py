"""Fixes from the fresh-install (stranger) test: demo must not touch the real home,
and setup must not hang on hidden prompts when there is no console."""
from __future__ import annotations

import io
import os
from pathlib import Path

import pytest

from nymrax import cli, config


def _files(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*")} if root.exists() else set()


def test_demo_leaves_real_home_untouched(tmp_path, monkeypatch):
    real = tmp_path / "real"
    real.mkdir()
    (real / "config.yaml").write_text("assistant_name: Ada\n", encoding="utf-8")
    monkeypatch.setenv("NYMRAX_HOME", str(real))
    monkeypatch.delenv("NYMRAX_DEMO", raising=False)
    before = _files(real)
    scratch = tmp_path / "demo-scratch"
    monkeypatch.setattr("tempfile.mkdtemp", lambda **k: (scratch.mkdir() or str(scratch)))

    assert cli.cmd_demo(None) == 0

    assert _files(real) == before, "demo wrote into the real NYMRAX_HOME"
    assert os.environ["NYMRAX_HOME"] == str(real)
    assert "NYMRAX_DEMO" not in os.environ
    assert config.load().root == real
    config.load(reload=True)


def test_demo_env_without_home_uses_separate_folder(monkeypatch):
    monkeypatch.delenv("NYMRAX_HOME", raising=False)
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    assert config.home() == Path.home() / ".nymrax-demo"
    monkeypatch.setenv("NYMRAX_DEMO", "0")
    assert config.home() == Path.home() / ".nymrax"


def test_nul_stdin_is_not_a_console(monkeypatch):
    # `nymrax setup < NUL` on Windows: isatty() is True but it is not a keyboard.
    with open(os.devnull) as nul:
        monkeypatch.setattr("sys.stdin", nul)
        assert cli._console_input() is False


def test_secret_prompt_reads_stdin_without_console(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("getpass must not be used without a console")

    monkeypatch.setattr(cli.getpass, "getpass", boom)
    monkeypatch.setattr("sys.stdin", io.StringIO("sk-test\n"))
    assert cli._secret_prompt("KEY") == "sk-test"
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert cli._secret_prompt("KEY") == ""


def test_setup_completes_with_piped_answers(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.delenv("NYMRAX_DEMO", raising=False)
    monkeypatch.setattr(cli.getpass, "getpass", lambda *a, **k: pytest.fail("getpass called"))
    monkeypatch.setattr("sys.stdin", io.StringIO(""))  # EOF: every answer takes its default
    config.load(reload=True)
    assert cli.cmd_setup(None) == 0
    assert (tmp_path / "config.yaml").exists()
    config.load(reload=True)


def test_demo_removes_its_temp_folder_when_home_is_set(tmp_path, monkeypatch):
    # The VM rerun found %TEMP%\nymrax-demo-* left behind when NYMRAX_HOME was set: cost.db was
    # still open, and Windows cannot delete an open file. Use the real mkdtemp in a temp dir we watch.
    real = tmp_path / "real"
    real.mkdir()
    temp_root = tmp_path / "tmp"
    temp_root.mkdir()
    monkeypatch.setenv("NYMRAX_HOME", str(real))
    monkeypatch.delenv("NYMRAX_DEMO", raising=False)
    monkeypatch.setattr("tempfile.tempdir", str(temp_root))
    # CI also caught the memory thread: each turn is saved on a background thread, and one that
    # finished after cleanup recreated the folder. Slow the save down so that race always happens.
    import time

    from nymrax.memory import conversation

    real_log_turn = conversation.log_turn

    def slow_log_turn(*a, **k):
        time.sleep(0.3)
        return real_log_turn(*a, **k)

    monkeypatch.setattr(conversation, "log_turn", slow_log_turn)
    before = _files(real)

    assert cli.cmd_demo(None) == 0
    time.sleep(0.5)  # anything still running after the demo would write now

    left = sorted(p.name for p in temp_root.glob("nymrax-demo-*"))
    assert left == [], f"demo left its temp folder behind: {left}"
    assert _files(real) == before, "a late demo write landed in the real NYMRAX_HOME"
    assert os.environ["NYMRAX_HOME"] == str(real)
    config.load(reload=True)


def test_cost_db_connection_is_closed_after_use(tmp_path, monkeypatch):
    import sqlite3

    from nymrax.cost import guard

    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    config.load(reload=True)
    with guard._db() as conn:
        conn.execute("SELECT 1")
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
    guard.record(agent_id="t", provider="ollama", model="m", tokens_in=1, tokens_out=1, seconds=0.1)
    assert guard.today_total() == 0.0
    (tmp_path / "data" / "cost.db").unlink()  # fails on Windows if anything left it open
    config.load(reload=True)


def test_flush_waits_for_memory_threads():
    import threading
    import time

    from nymrax.memory import conversation

    done = threading.Event()
    conversation._start_tracked(lambda: (time.sleep(0.2), done.set()))
    assert conversation.flush(timeout=5.0) is True
    assert done.is_set()
