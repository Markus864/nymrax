# Configuration

Everything lives in one folder: `~/.nymrax` (change it with `NYMRAX_HOME`).

| File | Holds |
|---|---|
| `config.yaml` | Settings: names, model, integrations, departments, paths. Safe to back up. |
| `.env` | Secrets only. Never commit or share it. |
| `data/` | Databases (jobs, spend, camera history), sign-in tokens. |
| `logs/` | Log files. |
| `vault/` | Your memory vault, unless `paths.vault` points elsewhere. |

Start from [`config.example.yaml`](https://github.com/Markus864/nymrax/blob/main/config.example.yaml)
and [`.env.example`](https://github.com/Markus864/nymrax/blob/main/.env.example), or run `nymrax setup`.

## Environment overrides

| Variable | Overrides |
|---|---|
| `NYMRAX_HOME` | The settings folder |
| `NYMRAX_DEMO=1` | Demo mode on |
| `NYMRAX_MODEL_PROVIDER`, `NYMRAX_MODEL`, `NYMRAX_MODEL_BASE_URL` | `model.*` |
| `NYMRAX_HOST`, `NYMRAX_PORT` | `server.*` |
| `NYMRAX_VAULT` | `paths.vault` |

## Useful commands

```bash
nymrax model                      # list providers, show current
nymrax model anthropic claude-sonnet-5-5
nymrax integrations               # what's on and off
nymrax enable google              # then: nymrax connect google
nymrax checklist                  # writes ~/.nymrax/CHECKLIST.local.md
```

## Spend cap

`cost.daily_cap_usd` (default 5.00) stops paid model calls for the rest of the day once reached.
Local models (Ollama) and demo mode count as free. `nymrax doctor` and the dashboard show today's spend.
