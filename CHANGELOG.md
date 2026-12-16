# Changelog

## 0.1.0 (2026-12-18)

First public release.

- Router: deterministic routing first (approvals, delegation, departments, tool triggers), then a
  LangGraph planner with native tool calling, argument checks and saved sessions
- Models: Ollama, Anthropic, OpenAI, Gemini, OpenRouter, any OpenAI-compatible server, the Claude CLI
  and a demo provider; fallback chains and a daily spend cap
- 11 departments as CrewAI crews with execute / propose / readonly tiers enforced in code, plus a
  chief of staff crew
- Approve-first gate: signed requests in the vault, a second model reviews every post, decisions from
  Slack, the dashboard, the terminal or the phone; expiry cancels, never approves
- Morning brief (LangGraph) that only reports sources that returned data, scheduled jobs
- Obsidian-compatible memory vault, hybrid search, conversation memory and remembered preferences
- Integrations: Slack, Telegram, Google Workspace, voice, live avatar, cameras, weather, news, web
  search, n8n, YouTube, Facebook + Instagram, Threads, LinkedIn, X, TikTok (official APIs)
- Coding work handed to Claude Code, Codex, Gemini CLI, Antigravity and Cursor with secrets stripped
- MCP server, HTTP API, OpenAI-compatible endpoint, web dashboard, phone app
- Agent skills and skills catalog; AGENTS.md so your own AI builds your version
- Setup wizard, doctor, checklist, demo mode, Docker, install scripts for Windows, macOS and Linux
