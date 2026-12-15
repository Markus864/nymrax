# HTTP API

`nymrax serve` listens on `127.0.0.1:9101`. Send `Authorization: Bearer <NYMRAX_API_TOKEN>` on
every call except `/health` and `/dashboard`. With no token set, only local calls are allowed.

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/health` | | `{ok, version, demo, model}` |
| POST | `/ask` | `{text, surface?, session?}` | `{answer, route, ...}` |
| GET | `/status` | | model, spend, departments, integrations, pending count |
| GET | `/approvals` | | `{pending: [...], recent: [...]}` |
| POST | `/approvals/<id>/approve` | `{reason?}` | record + execution result |
| POST | `/approvals/<id>/reject` | `{reason?}` | record |
| GET | `/work` | | jobs |
| POST | `/work` | `{dept, goal, tier?, schedule?, title?}` | `{id}` |
| POST | `/avatar/start` | | `{session_id, room, token, livekit_url, join_url, ...}` |
| POST | `/avatar/stop` | `{session_id?}` | stop result |
| GET | `/avatar/sessions` | | active sessions |
| POST | `/vision/ask` | multipart `image`, `question` | `{answer}` |
| GET | `/dashboard/` | | the web dashboard |

```bash
curl -s http://127.0.0.1:9101/ask -H "Authorization: Bearer $NYMRAX_API_TOKEN" \
  -H "Content-Type: application/json" -d '{"text":"what is on my calendar today"}'
```

Reaching it from your phone or other machines: use a private VPN (for example Tailscale or
WireGuard) or a reverse proxy with HTTPS. Don't expose port 9101 to the internet directly.
