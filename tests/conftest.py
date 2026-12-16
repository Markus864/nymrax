"""Keep every test away from the real install of whoever runs the suite.

Without this, a machine with ~/.nymrax/.env leaks its API and owner tokens (and its config) into
the tests: server tests then get 401 and the open-host check sees a token and starts serving.
"""
from __future__ import annotations

import os
import tempfile

_ISOLATED_HOME = tempfile.mkdtemp(prefix="nymrax-tests-")
os.environ["NYMRAX_HOME"] = _ISOLATED_HOME
for _key in ("NYMRAX_API_TOKEN", "NYMRAX_OWNER_TOKEN", "NYMRAX_DEMO"):
    os.environ.pop(_key, None)


import pytest


@pytest.fixture(autouse=True)
def _restore_environ():
    """Put os.environ back after every test.

    config.load() copies .env values into os.environ with setdefault, outside monkeypatch, so a test
    that runs setup (which writes fresh API/owner tokens) would hand those tokens to every later test.
    """
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)
    from nymrax import config

    config._SETTINGS = None


def pytest_sessionfinish(session, exitstatus):
    import shutil

    shutil.rmtree(_ISOLATED_HOME, ignore_errors=True)
