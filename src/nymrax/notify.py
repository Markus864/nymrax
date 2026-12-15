"""Tell the owner something: briefings, alerts, failures.

Every message goes to the log and today's vault log. If Slack is enabled it is
also posted to ``integrations.slack.notify_channel`` (default: the approvals
channel). Add your own channel by appending a function to ``SINKS``.
"""
from __future__ import annotations

import logging
from typing import Callable

from . import config

log = logging.getLogger("nymrax")


def _vault(text: str, level: str) -> None:
    from .memory import vault

    vault.log(text.splitlines()[0][:300] if text else "", source=f"notify.{level}")


def _slack(text: str, level: str) -> None:
    s = config.load()
    if s.demo or not s.integration_enabled("slack"):
        return
    from .integrations import slack

    cfg = s.integration("slack")
    channel = cfg.get("notify_channel") or cfg.get("approvals_channel") or "approvals"
    slack.post_message(channel, text)


def _telegram(text: str, level: str) -> None:
    s = config.load()
    if s.demo or not s.integration_enabled("telegram"):
        return
    from .integrations import telegram

    telegram.notify_sink(text, level)


SINKS: list[Callable[[str, str], None]] = [_vault, _slack, _telegram]


def notify(text: str, level: str = "info") -> None:
    getattr(log, level if level in ("error", "warning") else "info")(text)
    for sink in SINKS:
        try:
            sink(text, level)
        except Exception as exc:  # one broken channel must not silence the rest
            log.warning("notify sink %s failed: %s", getattr(sink, "__name__", sink), exc)
