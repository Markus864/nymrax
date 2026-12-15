![Nymrax: your own AI company, on your own machine](assets/banner.png)

# Nymrax

**Your own AI company, running on your own machine.**

Nymrax is one assistant you can reach from your terminal, a web dashboard, Slack, your phone,
your voice or a live video avatar. Behind it sits a team of AI departments, a scheduler, a memory
vault you can open in Obsidian, and an approval gate that stops anything outward until you say yes.

It is a template. Take it as it is, or hand it to your own AI coding agent and let it build the
version that fits your accounts, tools and habits.

<div class="grid cards" markdown>

- **[Install](install.md)**: one command on Windows, macOS, Linux or Docker.
- **[Build it with your AI](build-with-ai.md)**: let Claude Code, Codex, Gemini CLI or Cursor set it up with you.
- **[Checklist](checklist.md)**: every account, key and program, per integration.
- **[Extend](extending.md)**: add a service in one file.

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
