# Architecture

```
 terminal  dashboard  Slack  phone  voice  avatar  n8n  MCP
     \         |        |      |      |      |      |    /
      +--------------- router.handle(text) ---------------+
        |           |             |              |
   approvals   departments    tool triggers    model (+1 real tool call)
        |           |             |
   approval queue  vault      integrations
        |
   you approve  ->  the gated action runs once
```

## The router (`router/core.py`)

Every surface calls `handle(text, surface=..., user=..., session=...)` and gets back
`{"answer", "route", ...}`. It tries, in order:

1. **Approval commands**: `approve apv-...`, `reject apv-... because ...`
2. **Delegation**: `ask claude to ...`, `have codex ...` → [coding agents](agents.md)
3. **Departments**: `marketing: three post ideas about ...` → [departments](departments.md)
4. **Tool triggers**: regular expressions on each tool ("weather in Denver", "check my email")
5. **The model**, with the tool list, your profile and rules, matching vault notes and the last
   few turns. It may ask for one tool with a JSON line; Nymrax runs the tool and gives the model
   the real output to answer from.

Why this order: small models that pick tools freely make up results. Rules are fast, free and
exact; the model handles the rest.

## The HTTP server (`router/server.py`)

`nymrax serve` runs the API and dashboard (waitress), and starts the scheduler plus any
always-on integration you set `run_with_server: true` for (Slack by default; cameras and voice
on request). See [HTTP API](api.md).

## Modules

| Path | Job |
|---|---|
| `config.py` | Settings, secrets, paths |
| `models/` | One `chat()` for every provider; spend tracking |
| `cost/` | Spend log and daily cap |
| `tools.py` | Tool registry and triggers |
| `approvals/` | Queue (vault files) and the `@requires_approval` gate, review for posts |
| `review/` | Second-model review: PASS / FIXED / HOLD |
| `departments/` | Departments, tiers, team pipelines |
| `work/` | Job queue, schedules, dispatcher |
| `memory/` | Vault read, write, search |
| `agents/` | Coding-agent delegation |
| `integrations/` | One module per service |
| `notify.py` | Alerts to the log, vault and Slack |
| `mcp_server.py` | Nymrax as an MCP server |
