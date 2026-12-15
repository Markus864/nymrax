---
name: nymrax-restart
description: Restart the Nymrax server safely on Windows, macOS or Linux and confirm it came back healthy. Use when new code, a changed config.yaml or .env, a newly enabled integration or a new department must go live, when `nymrax serve` is hung, or when the port is stuck after a crash. Stops only the process that owns the Nymrax port, starts a fresh one, and checks /health.
---

# Restart the Nymrax server

`nymrax serve` runs the API, the dashboard, the scheduler and any always-on integrations in one
process (default `http://127.0.0.1:9101`). The running process holds the old code and the old
settings in memory, so a change goes live only after a restart.

A server started by a service manager (a scheduled task, systemd, launchd, a container) can leave
its worker running after you "stop" the service. If that worker still holds the port, the new
process cannot start. So: free the port explicitly, by the owner's process id, then start.

## Before you start

1. Find the port: `nymrax doctor` shows config, or read `server.port` in `config.yaml`
   (inside `NYMRAX_HOME`, default `~/.nymrax`). The default is 9101. Examples below use 9101.
2. Note how the server is normally started (a terminal, a service, a container). Restart it the
   same way afterwards so it keeps behaving as before.
3. Look for work in flight: `nymrax work list` (anything `running`?) and `nymrax approvals list`.
   A restart is safe for queued work; a running job is put back to pending after a few hours, so
   if one is running, wait or tell the owner.

## Step 1: baseline

Windows (PowerShell):
```powershell
Get-NetTCPConnection -LocalPort 9101 -State Listen -ErrorAction SilentlyContinue | Select-Object OwningProcess
(Invoke-WebRequest http://127.0.0.1:9101/health -UseBasicParsing -TimeoutSec 5).Content
```
macOS / Linux:
```bash
lsof -nP -iTCP:9101 -sTCP:LISTEN          # or: ss -ltnp 'sport = :9101'
curl -fsS http://127.0.0.1:9101/health
```
`/health` needs no login and answers `{"ok": true, "version": ..., "model": ...}`.

## Step 2: stop it, by process id

If a service manager owns it, stop it there first (`Stop-ScheduledTask`, `systemctl --user stop
nymrax`, `launchctl unload ...`, `docker compose stop`). Then confirm the port is free and, if a
worker survived, stop that exact process id:

Windows:
```powershell
$p = (Get-NetTCPConnection -LocalPort 9101 -State Listen -ErrorAction SilentlyContinue).OwningProcess
if ($p) { Stop-Process -Id $p }          # add -Force only if it will not exit
```
macOS / Linux:
```bash
pid=$(lsof -tiTCP:9101 -sTCP:LISTEN); [ -n "$pid" ] && kill "$pid"      # kill -9 only if it will not exit
```

Never stop processes by name (`Stop-Process -Name python`, `pkill python`): that can kill an
unrelated program the owner has open. Kill by the process id that owns the Nymrax port, and
check first that it is Nymrax (`Get-Process -Id $p` or `ps -p $pid -o args=` should show `nymrax`).

## Step 3: start

Start it the way it normally runs:
- Terminal: `nymrax serve` (add `--host` / `--port` only if you used them before).
- Service: `Start-ScheduledTask`, `systemctl --user start nymrax`, `launchctl load ...`, or
  `docker compose up -d`.
- No service yet and the owner wants it in the background: Windows
  `Start-Process nymrax -ArgumentList serve -WindowStyle Hidden`; macOS/Linux
  `nohup nymrax serve > ~/.nymrax/server.log 2>&1 &`.

## Step 4: verify

```bash
curl -fsS http://127.0.0.1:9101/health            # poll up to ~30 seconds until it answers 200
```
Windows: `Invoke-WebRequest http://127.0.0.1:9101/health -UseBasicParsing`.

Then confirm all of these before saying it worked:
- the process id owning the port is **new** (different from the baseline);
- `/health` shows the version and model you expect;
- the change you restarted for is visible (`nymrax integrations`, `nymrax work list`, the
  dashboard at `/dashboard/`);
- the log shows the services you expect (the startup line lists `scheduler` and each integration).

If the port will not bind: something else owns it (`lsof` / `Get-NetTCPConnection` will say what),
or the old process is still alive. If `/health` never answers, run `nymrax serve` in the
foreground to read the error, then `nymrax doctor`.

## Never

- Restart a server that is not Nymrax's, or one on a shared machine the owner did not mention.
- Edit `config.yaml` or `.env` as part of a restart. Change them first, deliberately, then restart.
- Report success from the stop step alone. Only a fresh process id plus a healthy `/health` counts.
