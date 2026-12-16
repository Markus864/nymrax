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
