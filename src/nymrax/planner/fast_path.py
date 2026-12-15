"""Trivial messages answered without a model round-trip.

Only tight matches: a phrase goes here only if it ALWAYS deserves the same
reply. Everything else goes to the planner. Off with ``planner.fast_path: false``.
"""
from __future__ import annotations

import time
from typing import Optional

from .. import config

_TIME = ("what time", "what's the time", "current time", "what date", "what's the date", "what day is it",
         "today's date", "todays date")
_GREETINGS = {"hi", "hello", "hey", "yo", "what's up", "whats up", "sup", "good morning", "good evening"}
_THANKS = {"thanks", "thank you", "appreciate it", "cool thanks", "got it", "ok thanks", "perfect", "nice"}
_VAGUE = {"ok", "okay", "go ahead", "do it", "sure", "yep", "yeah", "let's go", "let's do this"}


def fast_path(text: str) -> Optional[str]:
    if not config.load().get("planner.fast_path", True):
        return None
    t = (text or "").lower().strip().rstrip("?!. ")
    name = str(config.load().get("assistant_name", "Nymrax")).lower()
    if t.startswith(f"hey {name}") and t == f"hey {name}":
        t = "hey"
    if any(t.startswith(p) for p in _TIME) and len(t) < 40:
        return time.strftime("It's %A, %B %d %Y, %H:%M.")
    if t in _GREETINGS:
        return "Hey. What do you need?"
    if t in _THANKS:
        return "Anytime."
    if t in _VAGUE:
        return "What should I do? Tell me the task."
    return None
