# Architecture

```
 terminal  dashboard  Slack  Telegram  phone  voice  avatar  n8n  MCP  OpenAI-compatible API
      \         |        |       |        |      |      |      |    |     /
       +------------------------ router.handle(text) ----------------------+
          |            |               |               |              |
     approvals   coding agents   departments      tool triggers   LangGraph planner
          |      (Claude Code,   (CrewAI crews)   (regex, exact)  (LangChain tools,
          |       Codex, Gemini)      |                             native tool calls,
          |                           |                             SQLite checkpoints)
   approval queue  <-- outward tools only ever file requests here --+
          |
   you approve  ->  the gated action runs once
```

Memory feeds every step: hybrid RAG over your vault (embeddings + keywords + recency),
remembered preferences, and recent conversations.

## The router (`router/core.py`)

Every surface calls `handle(text, surface=..., user=..., session=...)` and gets back
`{"answer", "route", ...}`. It tries, in order:

1. **Approval commands**: `approve apv-...`, `reject apv-... because ...` (trusted surfaces only)
2. **Delegation**: `ask claude to ...`, `have codex ...` → [coding agents](agents.md)
3. **Departments**: `marketing: three post ideas about ...` → a [CrewAI crew](departments.md)
4. **Tool triggers**: regular expressions on each tool ("weather in Denver", "check my email")
5. **The planner**: a LangGraph agent loop (below).

Rules first because they are fast, free and exact; the model handles everything else.

## The planner (`planner/loop.py`)

A LangGraph `StateGraph` with three nodes:

- `fast_path` answers trivial messages (time, greetings, thanks) without a model.
- `call_llm` sends the conversation to your chat model (LangChain `ChatOllama`, `ChatAnthropic`,
  `ChatOpenAI` or `ChatGoogleGenerativeAI`) with every enabled tool bound through `bind_tools`.
  The system prompt carries your profile and rules, remembered preferences, recent
  conversations and the vault notes hybrid RAG found for the question.
- `dispatch_tools` validates each tool call against the tool's signature (pydantic) and runs it.
  Unknown tools, bad arguments and errors go back to the model as corrective `ToolMessage`s.
  Tool calls that small local models write as JSON in their text are recovered.

The loop is bounded (`planner.max_rounds`, default 4) and checkpointed with `SqliteSaver`
(`<data>/planner.db`), one thread per session, so a conversation survives restarts. Untrusted
surfaces only get read tools.

## Departments (`departments/`)

Each department is a CrewAI crew: one `crewai.Agent` per team role, one `Task` each, run as a
sequential pipeline (`Process.sequential`) with retries on transient errors. Tools come from the
same registry through a CrewAI bridge, filtered by the department's tool list and its tier.
`nymrax crew cos "<question>"` runs a hierarchical crew (`Process.hierarchical`) where a manager
delegates across the department leads. See [Departments](departments.md).

## The morning briefing (`work/briefing.py`)

A LangGraph graph: `gather` (calendar, email, tasks, weather, news, approvals, failed jobs and
spend, in parallel) → `write` (a brief grounded only in what was gathered; facts only if the
model is down) → `deliver` (Slack and every notify sink, plus a copy in the vault).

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
| `toolschema.py` | Pydantic argument schemas for every tool (validation, JSON Schema) |
| `langchain_tools.py` | Every tool as a LangChain `StructuredTool` |
| `planner/` | LangGraph agent loop, fast path, checkpoints |
| `approvals/` | Queue (vault files) and the `@requires_approval` gate, review for posts |
| `review/` | Second-model review: PASS / FIXED / HOLD |
| `departments/` | Departments, tiers, CrewAI runtime and crews |
| `work/` | Job queue, schedules, dispatcher with job kinds, briefing graph |
| `memory/` | Vault read/write, hybrid RAG index, conversation memory, preferences |
| `agents/` | Coding-agent delegation |
| `integrations/` | One module per service |
| `notify.py` | Alerts to the log, vault, Slack and Telegram |
| `router/openai_compat.py` | OpenAI-compatible `/v1/chat/completions` |
| `mcp_server.py` | Nymrax as an MCP server |
