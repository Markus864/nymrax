# Install

Nymrax needs **Python 3.11, 3.12 or 3.13** and about 1 GB of disk. A local model through Ollama needs
more (4-8 GB per model) and runs best with a GPU; a cloud model needs only an API key.

## One command

=== "macOS / Linux / WSL"

    ```bash
    curl -fsSL https://raw.githubusercontent.com/Markus864/nymrax/main/install.sh | sh
    ```

=== "Windows (PowerShell)"

    ```powershell
    irm https://raw.githubusercontent.com/Markus864/nymrax/main/install.ps1 | iex
    ```

Both scripts clone the repo to `~/nymrax`, create a virtual environment and put `nymrax` on your
PATH. Read them first; they are short. Set `NYMRAX_EXTRAS=slack,google` (for example) to install
extras at the same time.

## By hand

```bash
git clone https://github.com/Markus864/nymrax.git
cd nymrax
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[slack,google]" # only the extras you need, or ".[all]"
nymrax setup
```

| Extra | For |
|---|---|
| `slack` | Slack listener and emoji approvals |
| `google` | Gmail, Calendar, Drive, Sheets, Tasks |
| `voice` | Microphone, faster-whisper, system voice |
| `voice-kokoro` | Kokoro local voice |
| `vision` | Webcams and IP cameras |
| `avatar` | Live avatar (LiveKit) |
| `social` | OAuth helpers for social platforms |
| `mcp` | MCP server for Claude Desktop, Cursor and others |
| `all` | Everything above |

## Docker

```bash
docker compose run --rm nymrax nymrax setup   # first time
docker compose up -d                          # Nymrax only
docker compose --profile ollama up -d         # plus a local model server
docker compose --profile n8n up -d            # plus n8n
```

Data lives in the `nymrax-data` volume (`/data` inside the container). The API listens on
`127.0.0.1:9101` only; put it behind a VPN or a reverse proxy with TLS before you open it wider.

!!! warning "Behind a reverse proxy, always set a token"
    A proxy on the same machine makes every visitor look local. `nymrax setup` creates
    `NYMRAX_API_TOKEN` and `NYMRAX_OWNER_TOKEN` for you; keep it set whenever anything forwards traffic to Nymrax.

## Run it all the time

=== "Linux (systemd, user service)"

    ```ini
    # ~/.config/systemd/user/nymrax.service
    [Unit]
    Description=Nymrax
    After=network-online.target

    [Service]
    ExecStart=%h/nymrax/.venv/bin/nymrax serve
    Restart=on-failure

    [Install]
    WantedBy=default.target
    ```

    ```bash
    systemctl --user enable --now nymrax
    loginctl enable-linger $USER   # keep running after logout
    ```

=== "macOS (launchd)"

    Save as `~/Library/LaunchAgents/dev.nymrax.plist`, replacing `YOU` with your user name:

    ```xml
    <?xml version="1.0" encoding="UTF-8"?>
    <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
    <plist version="1.0"><dict>
      <key>Label</key><string>dev.nymrax</string>
      <key>ProgramArguments</key><array>
        <string>/Users/YOU/nymrax/.venv/bin/nymrax</string><string>serve</string>
      </array>
      <key>RunAtLoad</key><true/>
      <key>KeepAlive</key><true/>
    </dict></plist>
    ```

    ```bash
    launchctl load ~/Library/LaunchAgents/dev.nymrax.plist
    ```

=== "Windows (Task Scheduler)"

    ```powershell
    $exe = "$HOME\nymrax\.venv\Scripts\nymrax.exe"
    $action = New-ScheduledTaskAction -Execute $exe -Argument "serve" -WorkingDirectory "$HOME\nymrax"
    $trigger = New-ScheduledTaskTrigger -AtLogOn
    $settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit 0
    Register-ScheduledTask -TaskName "Nymrax" -Action $action -Trigger $trigger -Settings $settings
    ```

    Scheduled tasks start in `C:\Windows\System32`, so always set the working directory. If a
    restart leaves an old process holding port 9101, stop that process by its id before starting again.

## Check it

```bash
nymrax doctor
```

Every `[!!]` line says what to fix. `[--]` lines are optional.
