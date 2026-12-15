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

## Vision

Cameras and `/vision/ask` send images through the same `chat()`. Use a vision model: for example
`moondream` or `llava` on Ollama, or any multimodal cloud model.
