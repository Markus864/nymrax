# Security

## Reporting a problem

Please don't open a public issue for security problems. Use GitHub's private
"Report a vulnerability" button on this repository's Security tab. You'll get an answer within a
few days.

## How Nymrax protects you

- Secrets live only in `$NYMRAX_HOME/.env` (file mode 600 where the OS supports it). Nymrax
  itself never copies them into `config.yaml`, the vault, logs or approval records.
- The vault writer refuses text that looks like an API key or token, and the approval gate refuses
  to file a request whose content looks like one. Error messages are scrubbed of key-shaped text.
- The HTTP API requires a bearer token; without one it accepts only direct local calls (nothing
  forwarded by a proxy) and refuses to listen on anything but 127.0.0.1. Calls from other websites
  open in your browser are refused.
- Outward actions are gated in code. Approval requests expire into "cancelled", never "approved".
  An approved action is marked "running" under a lock before it starts, so it runs at most once;
  if it fails you can retry it, and if Nymrax stops mid-action you check and retry with `--force`.
- Only the owner's own surfaces (terminal, dashboard, Slack, phone, voice, API with the token)
  can approve, start coding agents or start a billed avatar session. MCP clients and n8n can ask
  questions and file requests, nothing more.
- The model can post to Slack only in the channels you set up for Nymrax.
- Departments that touch money, security or infrastructure are capped at "propose".
- A daily spend cap stops paid model calls.

## Your part

- Keep `.env` out of backups you share and out of git (`.gitignore` already lists it).
- Reach the API from other devices through a private VPN or an HTTPS reverse proxy, not an open port.
  Behind any proxy, keep `NYMRAX_API_TOKEN` set: a proxy on the same machine makes every visitor look local.
- Use the narrowest scopes each service offers when you create apps and tokens.
- Review what coding agents change before you push it anywhere.
