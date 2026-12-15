# Models

Pick one with `nymrax setup` or `nymrax model <provider> [name]`.

| Provider | Key | Notes |
|---|---|---|
| `ollama` | none | Free, local. Install from ollama.com, then `ollama pull llama3.1:8b` (or any model). |
| `anthropic` | `ANTHROPIC_API_KEY` | Claude models. |
| `openai` | `OPENAI_API_KEY` | GPT models. |
| `gemini` | `GEMINI_API_KEY` | Google Gemini. |
| `openrouter` | `OPENROUTER_API_KEY` | Hundreds of models with one key. |
| `openai_compatible` | `OPENAI_COMPATIBLE_API_KEY` (if needed) | LM Studio, vLLM, llama.cpp server, Groq, Together and others. Set `model.base_url`. |
| `claude_cli` | none (uses your Claude Code sign-in) | Runs the installed `claude -p` headless. Text only. See below. |
| `demo` | none | Canned answers for trying things out. |

## Three jobs, three models (optional)

```yaml
model:
  provider: ollama          # main: chat and routing
  name: llama3.1:8b
  crew_provider: openrouter # departments (long drafts)
  crew_name: some/cheap-model
  review_provider: anthropic  # reviewer for posts: use your strongest model
  review_name: claude-sonnet-5-5
```

Blank `crew_*` or `review_*` fall back to the main model.

## Claude Code as the model

If you have Claude Code installed and signed in, you can use it as the chat model without an API key:

```yaml
model:
  provider: claude_cli
  name: sonnet        # an alias (sonnet, opus, haiku) or a full model name; "default" = the CLI's own choice
```

Each call runs `claude -p --output-format json --tools ""` with the prompt on standard input (nothing on the command
line), in an empty temporary folder, with no tools, no saved session, none of your MCP servers or skills, and an
environment scrubbed down to Claude's own sign-in variables. The JSON reply carries token usage and the cost Claude
Code reports; the spend guard records that cost. No images (use a vision model for those). `model.claude_cli_path` and
`model.claude_cli_args` are optional overrides. A usage-limit message from the CLI is shown as the error, so a
fallback chain (below) moves on. The planner and CrewAI departments need an API-style provider; use `claude_cli`
for chat, review and fallback, and an API provider for the agent loop.

## If the main model fails

```yaml
model:
  provider: anthropic
  fallback:
    - openai/gpt-4o-mini            # provider/model
    - claude_cli                    # or a provider alone (its default model)
    - {provider: ollama, name: llama3.1:8b}
```

When the main provider errors (HTTP error, network down, a malformed reply), the entries are tried in order. The
spend cap is checked before every hop, so a chain never reaches a paid provider once the day's cap is hit; local
Ollama and demo calls are never blocked. A call that names its own provider or model, a reviewer call, and a call
with images never use the chain (a reviewer or vision model is never swapped for a weaker one unannounced). With no
`fallback` list, errors are raised unchanged.

## Spend cap and the local fallback

```yaml
cost:
  daily_cap_usd: 5.0
  fallback_threshold: 0.8          # at 80% of the cap, paid agents switch to the local model
  fallback_provider: ollama        # default
  fallback_model: llama3.1:8b      # default: the provider's default model
  exempt_agents: ["security_*"]    # never switched, never stopped (fnmatch patterns on the agent id)
  alert_levels: [0.5, 0.8, 1.0]    # notifications, each once a day
  pricing: {"openai/gpt-4o": [0.005, 0.015]}   # per 1000 tokens (input, output); beats a reported cost
```

At the threshold, calls from paid, non-exempt agents go to the local model instead of stopping. At 100% paid calls
stop until tomorrow (local keeps working). You are told through `notify` at 50, 80 and 100 percent, once each per
day. `nymrax` status views show spend by model, by agent and by provider, and how many calls were switched.

## Vision

Cameras and `/vision/ask` send images through the same `chat()`. Use a vision model: for example
`moondream` or `llava` on Ollama, or any multimodal cloud model.
