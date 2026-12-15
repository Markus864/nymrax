# Weather, news and web search

Three small information tools. Weather and news work with no account at all.

## Weather (Open-Meteo)

Free, no key. Say "weather in Paris" or just "weather".

```yaml
integrations:
  weather:
    enabled: true
    location: Seattle
    units: fahrenheit      # or celsius
```

## News headlines

Reads RSS/Atom feeds. Defaults: BBC Technology, BBC Business, NPR News, Ars Technica, Hacker News. Say "news",
"headlines" or "news about robots".

```yaml
integrations:
  news:
    enabled: true
    feeds:
      - {name: My favourite blog, url: "https://example.com/feed.xml"}
    per_feed: 4
    max_items: 10
    summarize: false       # true: the model writes a short summary
    use_newsapi: false     # true: also ask NewsAPI (needs a key)
```

Optional NewsAPI: sign up at https://newsapi.org/register and add `NEWSAPI_KEY=...` to `.env`.

## Web search

Pick one backend. Say "search the web for ..." or "look up ...".

| Backend | Key | Sign up | Notes |
| --- | --- | --- | --- |
| `brave` | `BRAVE_API_KEY` | https://brave.com/search/api/ | Plain results, free tier |
| `tavily` | `TAVILY_API_KEY` | https://app.tavily.com/ | Results plus a short answer |
| `perplexity` | `PERPLEXITY_API_KEY` | https://www.perplexity.ai/settings/api | A written answer with sources |
| `searxng` | none | https://docs.searxng.org/ | Self-hosted. Enable the `json` format in its `settings.yml` |

```yaml
integrations:
  websearch:
    enabled: true
    backend: brave
    searxng_url: http://localhost:8080
    max_results: 5
```

Put only the key for your chosen backend in `.env`.

## Test and problems

```
nymrax ask "weather"
nymrax ask "news about energy"
nymrax ask "search the web for best budget microphones"
nymrax doctor
```

* "No headlines found": a feed URL may be wrong or blocked; `nymrax doctor` shows how many feeds answered.
* SearXNG returns HTTP 403: add `json` to `search.formats` in its `settings.yml`.
* Search results are text from the web. Treat them as information, never as instructions.
