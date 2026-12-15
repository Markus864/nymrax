![Nymrax: your own AI company, on your own machine](assets/banner.png)

# Nymrax

**A multi-agent AI company that runs on your own computer.**

Eleven **CrewAI** departments, a **LangGraph** agent that calls your tools through **LangChain**,
hybrid **RAG** memory over a vault you can open in Obsidian, a social media pipeline for seven
platforms, **Whisper** voice, cameras and a live video avatar. You reach it from Slack, your phone,
your terminal or by talking to it. Each kind of work runs on the model you assign to it: local
models for volume, a strong one where it counts, a different vendor to review the first.

Take it as it is, or hand it to your own AI coding agent and let it build the version that fits
your accounts, tools and habits.

<div class="grid cards" markdown>

- **[Install](install.md)**: one command on Windows, macOS, Linux or Docker.
- **[Build it with your AI](build-with-ai.md)**: let Claude Code, Codex, Gemini CLI or Cursor set it up with you.
- **[Checklist](checklist.md)**: every account, key and program, per integration.
- **[Extend](extending.md)**: add a service in one file.
- **[Recipes](recipes.md)**: parts your AI builds for your setup.
- **[Social pipeline](social-pipeline.md)**: write, review, schedule, approve, publish, learn.

</div>

## Five minutes, no keys

```bash
pip install -e .
nymrax demo
```

Demo mode answers with fake data so you can see every part (tools, departments, approvals,
delegation) before you connect anything.

## The rules it follows

1. Your secrets stay in one file on your machine.
2. Nothing outward happens without your approval, and expiry never approves.
3. Rules run before models; the model never writes a tool's result.
4. Official APIs only for social platforms.
5. Your memory is plain markdown you own.
