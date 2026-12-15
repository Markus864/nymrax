"""Web search with your choice of backend: Brave, Tavily, Perplexity or SearXNG.

Pick one in ``config.yaml`` (``integrations.websearch.backend``). SearXNG is
self-hosted and needs no key. Results are untrusted web text: Nymrax returns them
as data for you or the model to read, and never runs instructions found in them.
"""
from __future__ import annotations

import re
from typing import Any

import requests

from .. import config
from ..tools import tool
from .base import Integration, Secret

BACKENDS = ("brave", "tavily", "perplexity", "searxng")
_KEY_FOR = {"brave": "BRAVE_API_KEY", "tavily": "TAVILY_API_KEY", "perplexity": "PERPLEXITY_API_KEY"}

INTEGRATION = Integration(
    name="websearch",
    label="Web search (Brave, Tavily, Perplexity, SearXNG)",
    category="info",
    description="Search the web and get results (or a cited answer from Perplexity). You choose the backend.",
    secrets=(
        Secret("BRAVE_API_KEY", "Brave Search API key", "https://brave.com/search/api/", optional=True),
        Secret("TAVILY_API_KEY", "Tavily API key", "https://app.tavily.com/", optional=True),
        Secret("PERPLEXITY_API_KEY", "Perplexity API key", "https://www.perplexity.ai/settings/api", optional=True),
    ),
    software=("SearXNG (only if you pick that backend; self-hosted, no key)",),
    settings={
        "enabled": False,
        "backend": "brave",                       # brave | tavily | perplexity | searxng
        "searxng_url": "http://localhost:8080",  # SearXNG needs json enabled in its settings.yml
        "perplexity_model": "sonar",
        "max_results": 5,
    },
    docs="integrations/info.md",
    paid=True,  # the API backends have free tiers but can cost money
)


def _cfg() -> dict[str, Any]:
    return config.load().integration("websearch")


def _fmt(results: list[dict[str, str]], answer: str = "") -> str:
    parts = []
    if answer:
        parts.append(answer.strip())
    for i, r in enumerate(results, 1):
        snippet = (r.get("snippet") or "").strip().replace("\n", " ")[:240]
        parts.append(f"{i}. {r.get('title', '').strip()} - {r.get('url', '')}" + (f"\n   {snippet}" if snippet else ""))
    return "\n".join(parts) if parts else "No results."


def _brave(query: str, n: int) -> str:
    r = requests.get("https://api.search.brave.com/res/v1/web/search", params={"q": query, "count": n},
                     headers={"X-Subscription-Token": config.secret("BRAVE_API_KEY"), "Accept": "application/json"},
                     timeout=20)
    r.raise_for_status()
    hits = (r.json().get("web") or {}).get("results", [])[:n]
    return _fmt([{"title": h.get("title", ""), "url": h.get("url", ""), "snippet": re.sub(r"<[^>]+>", "", h.get("description", ""))}
                 for h in hits])


def _tavily(query: str, n: int) -> str:
    r = requests.post("https://api.tavily.com/search", json={"query": query, "max_results": n, "include_answer": True},
                      headers={"Authorization": f"Bearer {config.secret('TAVILY_API_KEY')}"}, timeout=30)
    r.raise_for_status()
    j = r.json()
    return _fmt([{"title": h.get("title", ""), "url": h.get("url", ""), "snippet": h.get("content", "")}
                 for h in j.get("results", [])[:n]], answer=j.get("answer") or "")


def _perplexity(query: str, n: int) -> str:
    r = requests.post("https://api.perplexity.ai/chat/completions",
                      headers={"Authorization": f"Bearer {config.secret('PERPLEXITY_API_KEY')}"},
                      json={"model": _cfg().get("perplexity_model", "sonar"),
                            "messages": [{"role": "user", "content": query}]}, timeout=60)
    r.raise_for_status()
    j = r.json()
    answer = ((j.get("choices") or [{}])[0].get("message") or {}).get("content", "")
    cites = j.get("citations") or []
    out = answer.strip()
    if cites:
        out += "\n\nSources:\n" + "\n".join(f"[{i}] {c}" for i, c in enumerate(cites[:n], 1))
    return out or "No answer."


def _searxng(query: str, n: int) -> str:
    base = str(_cfg().get("searxng_url") or "http://localhost:8080").rstrip("/")
    r = requests.get(f"{base}/search", params={"q": query, "format": "json"}, timeout=20)
    r.raise_for_status()
    return _fmt([{"title": h.get("title", ""), "url": h.get("url", ""), "snippet": h.get("content", "")}
                 for h in r.json().get("results", [])[:n]])


_RUN = {"brave": _brave, "tavily": _tavily, "perplexity": _perplexity, "searxng": _searxng}


def _query_from_text(text: str, m: re.Match[str]) -> dict[str, Any]:
    return {"query": (m.groupdict().get("q") or "").strip(" ?.!")}


@tool("web_search", "Search the web. Args: query.", integration="websearch",
      triggers=(r"\bsearch (?:the )?(?:web|internet|online)(?: for)?\s+(?P<q>.+)",
                r"^\s*look\s+up\s+(?P<q>.+)",
                r"^\s*google\s+(?P<q>.+)"),
      args_from_text=_query_from_text)
def web_search(query: str) -> str:
    query = (query or "").strip()
    if not query:
        return "What should I search for?"
    if config.load().demo:
        return _fmt([{"title": f"Demo result about {query}", "url": "https://example.com/1", "snippet": "Sample text."},
                     {"title": "Another demo result", "url": "https://example.com/2", "snippet": "More sample text."}]) \
            + "\n(demo data)"
    backend = str(_cfg().get("backend", "brave")).lower()
    if backend not in _RUN:
        return f"Unknown backend '{backend}'. Use one of: {', '.join(BACKENDS)}."
    if backend in _KEY_FOR and not config.secret(_KEY_FOR[backend]):
        return f"{_KEY_FOR[backend]} is not set. Add it to your .env or pick another backend."
    return _RUN[backend](query, int(_cfg().get("max_results", 5)))


def health() -> tuple[bool, str]:
    backend = str(_cfg().get("backend", "brave")).lower()
    if backend not in _RUN:
        return False, f"unknown backend '{backend}'"
    if backend in _KEY_FOR and not config.secret(_KEY_FOR[backend]):
        return False, f"missing {_KEY_FOR[backend]}"
    if backend == "searxng":
        _searxng("test", 1)
    return True, f"{backend} configured"
