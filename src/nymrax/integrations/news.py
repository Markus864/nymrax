"""News headlines from RSS/Atom feeds you list in config, plus an optional NewsAPI key.

No key is needed by default: a few general tech and business feeds with official
RSS URLs are built in. Replace ``feeds`` in ``config.yaml`` with your own list.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from html import unescape
from typing import Any

import requests

from .. import config
from ..tools import tool
from .base import Integration, Secret

DEFAULT_FEEDS = [
    {"name": "BBC Technology", "url": "https://feeds.bbci.co.uk/news/technology/rss.xml"},
    {"name": "BBC Business", "url": "https://feeds.bbci.co.uk/news/business/rss.xml"},
    {"name": "NPR News", "url": "https://feeds.npr.org/1001/rss.xml"},
    {"name": "Ars Technica", "url": "https://feeds.arstechnica.com/arstechnica/index"},
    {"name": "Hacker News", "url": "https://news.ycombinator.com/rss"},
]

INTEGRATION = Integration(
    name="news",
    label="News headlines (RSS and NewsAPI)",
    category="info",
    description="Latest headlines from the RSS/Atom feeds you choose. Optional NewsAPI key for topic search.",
    secrets=(Secret("NEWSAPI_KEY", "NewsAPI key (optional, for topic search)", "https://newsapi.org/register",
                    optional=True),),
    settings={
        "enabled": True,
        "feeds": DEFAULT_FEEDS,
        "per_feed": 4,        # headlines taken from each feed
        "max_items": 10,      # headlines in one answer
        "use_newsapi": False,  # when true and NEWSAPI_KEY is set, a topic search also asks NewsAPI
        "summarize": False,   # when true, the model writes a short spoken-style summary
    },
    docs="integrations/info.md",
)

_MAX_BYTES = 2_000_000
_TAG = re.compile(r"<[^>]+>")

_DEMO = [
    {"title": "Chipmaker unveils faster, cheaper AI accelerator", "url": "https://example.com/a", "source": "Demo Tech"},
    {"title": "Open-source assistant tools gain business users", "url": "https://example.com/b", "source": "Demo Tech"},
    {"title": "Markets steady ahead of central bank meeting", "url": "https://example.com/c", "source": "Demo Business"},
    {"title": "Small manufacturers adopt low-code automation", "url": "https://example.com/d", "source": "Demo Business"},
]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_feed(xml_text: str, source: str = "", limit: int = 10) -> list[dict[str, str]]:
    """Parse RSS 2.0 or Atom into [{title, url, source, summary}]. Refuses DTD/entity tricks."""
    head = xml_text[:4000].upper()
    if "<!ENTITY" in head or "<!DOCTYPE" in head and "[" in head:
        raise ValueError("feed uses a DTD with entities; refused")
    root = ET.fromstring(xml_text)
    items: list[dict[str, str]] = []
    for el in root.iter():
        if _local(el.tag) not in {"item", "entry"}:
            continue
        title = url = summary = ""
        for ch in el:
            name = _local(ch.tag)
            if name == "title":
                title = "".join(ch.itertext()).strip()
            elif name == "link":
                url = (ch.get("href") or ch.text or url or "").strip()
            elif name in {"description", "summary", "content"} and not summary:
                summary = unescape(_TAG.sub("", "".join(ch.itertext()))).strip()
        if title:
            items.append({"title": unescape(title), "url": url, "source": source, "summary": summary[:300]})
        if len(items) >= limit:
            break
    return items


def _fetch_feed(feed: dict[str, str], limit: int) -> list[dict[str, str]]:
    r = requests.get(feed["url"], timeout=12, headers={"User-Agent": "nymrax-news/1.0"})
    r.raise_for_status()
    if len(r.content) > _MAX_BYTES:
        raise ValueError("feed too large")
    return parse_feed(r.text, feed.get("name", ""), limit)


def _newsapi(topic: str, limit: int) -> list[dict[str, str]]:
    key = config.secret("NEWSAPI_KEY")
    if not key:
        return []
    url = "https://newsapi.org/v2/everything" if topic else "https://newsapi.org/v2/top-headlines"
    params: dict[str, Any] = {"pageSize": limit, "language": "en"}
    if topic:
        params.update(q=topic, sortBy="publishedAt")
    else:
        params["country"] = "us"
    r = requests.get(url, params=params, headers={"X-Api-Key": key}, timeout=12)
    r.raise_for_status()
    return [{"title": a.get("title") or "", "url": a.get("url") or "", "source": (a.get("source") or {}).get("name", "NewsAPI"),
             "summary": (a.get("description") or "")[:300]} for a in r.json().get("articles", []) if a.get("title")]


def _matches(item: dict[str, str], words: list[str]) -> bool:
    hay = f"{item['title']} {item.get('summary', '')}".lower()
    return all(w in hay for w in words)


def gather(topic: str = "") -> list[dict[str, str]]:
    cfg = config.load().integration("news")
    feeds = cfg.get("feeds") or DEFAULT_FEEDS
    per_feed = int(cfg.get("per_feed", 4))
    max_items = int(cfg.get("max_items", 10))
    words = [w for w in re.findall(r"\w{3,}", topic.lower())]
    out: list[dict[str, str]] = []
    if config.load().demo:
        out = list(_DEMO)
    else:
        for feed in feeds:
            try:
                got = _fetch_feed(feed, 40 if words else per_feed)
            except Exception:
                continue  # one broken feed must not hide the rest
            if words:
                got = [i for i in got if _matches(i, words)][:per_feed]
            out.extend(got)
        if cfg.get("use_newsapi") and config.secret("NEWSAPI_KEY"):
            try:
                out.extend(_newsapi(topic, per_feed))
            except Exception:
                pass
    if words:
        out = [i for i in out if _matches(i, words)]
    seen: set[str] = set()
    unique = []
    for i in out:
        k = i["title"].lower()
        if k not in seen:
            seen.add(k)
            unique.append(i)
    return unique[:max_items]


def _topic_from_text(text: str, m: re.Match[str]) -> dict[str, Any]:
    topic = (m.groupdict().get("topic") or "").strip(" ?.!")
    return {"topic": topic} if topic else {}


_LEAD = r"^\s*(?:(?:what(?:'s| is| are)|give me|show me|read me|tell me|any|get me)\s+(?:the |some |any )?)?"


@tool("news", "Latest headlines from your feeds. Args: topic (optional keyword filter).",
      integration="news",
      triggers=(_LEAD + r"(?:latest |top |today'?s |today )?(?:news|headlines)\b(?:\s+(?:about|on|for|regarding)\s+(?P<topic>[\w ,.'-]+))?\s*[?.!]*$",),
      args_from_text=_topic_from_text)
def news(topic: str = "") -> str:
    if topic.strip().lower() in {"general", "top", "latest", "all", "news", "headlines", "today"}:
        topic = ""
    items = gather(topic)
    note = ""
    if not items and topic:
        items, note = gather(""), f"Nothing matched '{topic}', so here are the latest headlines.\n"
        topic = ""
    if not items:
        return "No headlines found."
    lines = [f"- {i['title']} ({i['source']})" + (f" {i['url']}" if i.get("url") else "") for i in items]
    body = note + "Headlines" + (f" about {topic}" if topic else "") + ":\n" + "\n".join(lines)
    cfg = config.load().integration("news")
    if cfg.get("summarize") and not config.load().demo:
        from ..models import chat

        body = chat("Summarize these headlines in four short, plain sentences for someone listening:\n" + body,
                    purpose="crew")
    if config.load().demo:
        body += "\n(demo data)"
    return body


def health() -> tuple[bool, str]:
    feeds = config.load().integration("news").get("feeds") or DEFAULT_FEEDS
    ok = 0
    for f in feeds:
        try:
            _fetch_feed(f, 1)
            ok += 1
        except Exception:
            pass
    return ok > 0, f"{ok}/{len(feeds)} feeds reachable"
