"""The LangGraph planner: a bounded tool-calling agent loop.

``run(text, surface=..., session=...)`` is what the router calls when a request
is not an approval command, a delegation, a department job or a direct tool
trigger. See ``loop.py`` for the graph.
"""
from .loop import run

__all__ = ["run"]
