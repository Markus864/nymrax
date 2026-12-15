# Extend Nymrax

## Add a service in one file

Create `src/nymrax/integrations/<name>.py`. It is found automatically. Copy the shape of
`weather.py`:

```python
from .. import config
from ..approvals import requires_approval
from ..tools import tool
from .base import Integration, Secret

INTEGRATION = Integration(
    name="todoist",
    label="Todoist",
    category="productivity",
    description="Read and add tasks in Todoist.",
    secrets=[Secret("TODOIST_API_TOKEN", "API token", where="Todoist > Settings > Integrations > Developer")],
    settings={"enabled": False, "project": "Inbox"},
    docs="integrations/todoist.md",
)

@tool("todoist_list", "List open tasks.", integration="todoist",
      triggers=(r"\b(my )?to-?dos?\b", r"\bwhat'?s on my list\b"))
def todoist_list() -> str:
    if config.load().demo:
        return "3 tasks (demo data): ..."
    token = config.secret("TODOIST_API_TOKEN")
    ...

@tool("todoist_delete", "Delete a task. Args: task_id.", integration="todoist")
@requires_approval("delete_data", summary=lambda task_id, **_: f"Delete Todoist task {task_id}")
def todoist_delete(task_id: str) -> dict:
    ...

def health() -> tuple[bool, str]:
    ...  # one cheap read-only call
```

Rules:

- Secrets only through `config.secret()`; settings through `config.load().integration(name)`.
- Every outward action wrapped in `@requires_approval` (`post_content`, `send_message`, `spend_money`, `change_code`, `delete_data`, `security_response`, `other`).
- Demo mode returns believable fake data and makes no network calls.
- Import optional packages inside functions and add a pip extra in `pyproject.toml`.
- Add `tests/test_<name>.py` (demo mode, no network) and `docs/integrations/<name>.md`.
- Run `python scripts/generate_examples.py` to refresh `.env.example`, `config.example.yaml` and the checklist.

## Add a chat app

Write a listener that receives a message, calls `nymrax.router.core.handle(text, surface="<app>", user=<id>)`
and sends back `result["answer"]`. Only answer the owner unless you add an allowlist.
`integrations/slack.py` is the model to follow. Add it to `start_services()` in `router/server.py`
if it should run with the server.

## Add a department or job

See [Departments](departments.md) and [Scheduled jobs](jobs.md): config only, no code.

## Add a model provider

Add a function to `PROVIDERS` and an entry to `CATALOG` in `models/providers.py`.

## Tests

```bash
pip install -e ".[dev]"
pytest -q
ruff check src tests
```
