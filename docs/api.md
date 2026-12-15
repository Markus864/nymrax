# HTTP API

`nymrax serve` listens on `127.0.0.1:9101`. Send `Authorization: Bearer <token>` on every call except
`/health` and `/dashboard`.

There are two tokens, and the server (never the request body) decides who is calling:

| Token | Who | Can do |
|---|---|---|
| `NYMRAX_API_TOKEN` | scripts, n8n, other apps (surface `api`, untrusted) | ask questions, read tools, file approval requests, see request summaries |
| `NYMRAX_OWNER_TOKEN` | you (the dashboard; surface `dashboard`, trusted) | everything: decide approvals, add jobs, start coding agents and billed avatar sessions |

A `surface` field in a request body is ignored. With neither token set, only direct calls from this same machine
are accepted, they count as `api` (they can never approve), and `nymrax serve` refuses to listen on any address
that is not 127.0.0.1 until a token is set. The two tokens must differ. Sessions are separate per caller: a
caller can only continue its own conversations. A body that is not a JSON object gets a 400.

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/health` | | `{ok, version, demo, model}` |
| POST | `/ask` | `{text, session?}` | `{answer, route, ...}` |
| GET | `/status` | | model, spend, departments, integrations, pending count |
| GET | `/approvals` | | `{pending: [...], recent: [...]}` (the owner also gets each payload; `api` gets summaries only) |
| POST | `/approvals/<id>/approve` | `{reason?}` (nothing else) | record + execution result. Owner token only |
| POST | `/approvals/<id>/reject` | `{reason?}` | record. Owner token only |
| GET | `/work` | | jobs |
| POST | `/work` | `{dept, goal, tier?, schedule?, title?}` | `{id}`. Owner token only |
| POST | `/avatar/start` | | `{session_id, room, token, livekit_url, join_url, ...}`. Owner token only |
| POST | `/avatar/stop` | `{session_id?}` | stop result. Owner token only |
| GET | `/avatar/sessions` | | active sessions. Owner token only |
| POST | `/vision/ask` | multipart `image`, `question` | `{answer}` |
| GET | `/dashboard/` | | the web dashboard |

```bash
curl -s http://127.0.0.1:9101/ask -H "Authorization: Bearer $NYMRAX_API_TOKEN" \
  -H "Content-Type: application/json" -d '{"text":"what is on my calendar today"}'
```

Reaching it from your phone or other machines: use a private VPN (for example Tailscale or
WireGuard) or a reverse proxy with HTTPS. Don't expose port 9101 to the internet directly.

## OpenAI-compatible endpoint

For clients that already speak the OpenAI chat API (phone apps, smart glasses, avatar front ends, any "custom endpoint" setting), Nymrax serves two more routes. They use the same bearer tokens as the rest of the API.

| Method | Path | Notes |
|---|---|---|
| GET | `/v1/models` | One model, `nymrax`. |
| POST | `/v1/chat/completions` | Standard request. Add `"stream": true` for server-sent events. |

In the client set the base URL to `http://127.0.0.1:9101/v1`, the API key to your `NYMRAX_API_TOKEN` and the model to `nymrax`.

```bash
curl -s http://127.0.0.1:9101/v1/chat/completions \
  -H "Authorization: Bearer $NYMRAX_API_TOKEN" -H "Content-Type: application/json" \
  -d '{"model":"nymrax","messages":[{"role":"user","content":"what is on my calendar today"}]}'
```

How it behaves:

- Only the newest user message is used. Nymrax keeps the conversation itself, per session, so a client that resends the whole history does not get it twice. The client's own system prompt, `tools`, temperature and other sampling settings are ignored: your assistant's house rules and approval gate apply as everywhere else.
- Sessions are separated by the `X-Session-Id` header, or the request's `user` field. Without either, all callers share one `default` session.
- The request goes through the router as the surface of the token you sent (`api` for the API token). It can start read-only tools and tools that only file a request, and departments at "propose"; it cannot approve, change anything unguarded or start a coding agent. Anything outward still becomes an approval request.
- Text parts of multi-part content are used. Images are ignored here; use `/vision/ask` for pictures.
- Errors use the OpenAI shape: `{"error": {"message", "type", "code"}}`.
- Streaming sends the finished answer in small pieces (the router answers whole, not token by token), then `data: [DONE]`.

The blueprint lives in `nymrax/router/openai_compat.py`; the server registers it with `openai_compat.register(app)`.
