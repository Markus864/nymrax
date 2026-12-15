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
- The HTTP API has two bearer tokens. `NYMRAX_API_TOKEN` is for scripts and other apps: it can ask,
  read and file requests, never decide them. `NYMRAX_OWNER_TOKEN` is yours (the dashboard asks for it).
  The server decides the caller's surface from the token; a surface named in a request is ignored.
  Without any token it accepts only direct local calls (nothing forwarded by a proxy, and a Host header of
  this machine) as the untrusted `api` caller, and refuses to listen on anything but 127.0.0.1. Calls from
  other websites open in your browser are refused.
- Every approval request is signed (HMAC-SHA256 over its id, kind and exact contents) with a key that lives
  outside the vault (`<data>/keys/approval.key`). Someone who edits a request file in the vault cannot make
  it run: a changed or unsigned request is refused and you are alerted. Attached media is pinned by its
  SHA-256 and checked again just before it is sent.
- Outward actions are gated in code. Approval requests expire into "cancelled", never "approved".
  An approved action is marked "running" under a lock before it starts, so it runs at most once;
  if it fails you can retry it, and if Nymrax stops mid-action you check and retry with `--force`.
- Only the owner's own surfaces (terminal, dashboard, Slack, phone, voice, or the API with the owner token)
  can approve, start coding agents or start a billed avatar session. The API token, MCP clients and n8n can
  ask questions, use read-only tools and file requests, nothing more. MCP clients never see a tool that
  changes anything without an approval.
- Coding agents run with a scrubbed environment (no keys, tokens or passwords, apart from the one sign-in
  variable each agent needs) and in a workspace-write or accept-edits mode. A request to push or deploy
  waits for your approval.
- The model posts to Slack without asking only in your notify and approvals channels. Anywhere else it files a request.
- `memory.send_to_cloud: false` keeps your notes, profile, rules and remembered conversations out of every
  prompt sent to a non-local model.
- Departments that touch money, security or infrastructure are capped at "propose".
- A daily spend cap stops paid model calls.

## Your part

- Keep `.env` out of backups you share and out of git (`.gitignore` already lists it).
- Reach the API from other devices through a private VPN or an HTTPS reverse proxy, not an open port.
  Behind any proxy, keep `NYMRAX_API_TOKEN` and `NYMRAX_OWNER_TOKEN` set: a proxy on the same machine makes every visitor look local.
- Use the narrowest scopes each service offers when you create apps and tokens.
- Review what coding agents change before you push it anywhere.
