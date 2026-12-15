# MCP server: use Nymrax from Claude Desktop, Claude Code, Cursor and more

MCP (Model Context Protocol) lets other AI apps call tools. Nymrax includes an MCP server, so those apps can use your
assistant, your notes and your tools.

## Install

```
pip install "nymrax[mcp]"
```

Start it by hand to check it (it waits for an MCP client on stdin; press Ctrl+C to stop):

```
python -m nymrax.mcp_server
```

(The command `nymrax mcp` does the same once the CLI includes it.)

## What the client sees

* `ask_nymrax(text)`: same as typing to Nymrax.
* `list_approvals()`: requests waiting for you.
* `vault_search(query)`, `vault_read(path)`: your notes. Read-only, and paths cannot leave the vault.
* `run_department(dept, goal)`: give a job to a department. Its permission tier still applies.
* Every enabled tool that does not need approval, by its own name (weather, news, web_search, n8n_list_workflows ...).
* Every tool that does something outward, as `request_<name>`. Calling it only files an approval request. Nothing
  happens until you approve it in the dashboard, Slack or the terminal. A connected app can never approve for you.

## Client setup

Use the full path to the Python that has Nymrax installed (`python -c "import sys; print(sys.executable)"`). Add
`NYMRAX_HOME` if you keep your data somewhere other than `~/.nymrax`.

**Claude Desktop** (`claude_desktop_config.json`, opened from Settings > Developer > Edit Config):

```json
{
  "mcpServers": {
    "nymrax": {
      "command": "/path/to/python",
      "args": ["-m", "nymrax.mcp_server"],
      "env": {"NYMRAX_HOME": "/path/to/.nymrax"}
    }
  }
}
```

**Claude Code**:

```
claude mcp add nymrax -- /path/to/python -m nymrax.mcp_server
```

**Cursor** (`~/.cursor/mcp.json` or `.cursor/mcp.json` in a project): the same `mcpServers` block as Claude Desktop.

On Windows, write paths with doubled backslashes in JSON, for example `C:\\Python312\\python.exe`.

## Try it without keys

Set `"NYMRAX_DEMO": "1"` in `env` to get fake data and no network calls.

## Common problems

* "The MCP SDK is not installed": run the install command with the same Python the client uses.
* The client shows no tools: restart it, then check its MCP log. Nymrax logs to stderr only, so the protocol stays clean.
* A tool is missing: its integration is not `enabled: true` in `config.yaml`.
