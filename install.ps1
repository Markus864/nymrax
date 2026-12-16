# Nymrax installer for Windows (PowerShell). Read it before you run it.
#   irm https://raw.githubusercontent.com/Markus864/nymrax/main/install.ps1 | iex
# Everything runs inside one script block. With `| iex` the code runs in your own shell, so
# `exit` would close your PowerShell window before you could read why the install stopped.
# A failed check prints the reason and returns; the window stays open.
& {
    $ErrorActionPreference = "Stop"
    $Repo = if ($env:NYMRAX_REPO) { $env:NYMRAX_REPO } else { "https://github.com/Markus864/nymrax.git" }
    $Dest = if ($env:NYMRAX_DIR) { $env:NYMRAX_DIR } else { Join-Path $HOME "nymrax" }
    $Extras = $env:NYMRAX_EXTRAS

    function Have($cmd) { $null -ne (Get-Command $cmd -ErrorAction SilentlyContinue) }
    function Stop-Install($msg) { Write-Host "Install stopped: $msg" -ForegroundColor Red }

    $Py = $null
    foreach ($c in @("py -3.13", "py -3.12", "py -3.11", "python")) {
        $parts = $c.Split(" ")
        if (Have $parts[0]) {
            & $parts[0] $parts[1..9] -c "import sys; sys.exit(0 if (3,11) <= sys.version_info < (3,14) else 1)" 2>$null
            if ($LASTEXITCODE -eq 0) { $Py = $parts; break }
        }
    }
    if (-not $Py) {
        Stop-Install "Python 3.11 to 3.13 is required. Get it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), open a new PowerShell window and run this again."
        return
    }
    if (-not (Have "git")) {
        Stop-Install "git is required. Get it from https://git-scm.com/download/win, open a new PowerShell window and run this again."
        return
    }

    if (Test-Path (Join-Path $Dest ".git")) { Write-Host "==> Updating $Dest"; git -C $Dest pull --ff-only }
    else { Write-Host "==> Downloading Nymrax to $Dest"; git clone --depth 1 $Repo $Dest }
    if ($LASTEXITCODE -ne 0) { Stop-Install "git could not download $Repo (see the message above)."; return }

    Write-Host "==> Creating a virtual environment"
    & $Py[0] $Py[1..9] -m venv (Join-Path $Dest ".venv")
    if ($LASTEXITCODE -ne 0) { Stop-Install "Python could not create $Dest\.venv (see the message above)."; return }
    $Pip = Join-Path $Dest ".venv\Scripts\pip.exe"
    if ($Extras) { & $Pip install -e "$Dest[$Extras]" } else { & $Pip install -e $Dest }
    if ($LASTEXITCODE -ne 0) { Stop-Install "pip could not install Nymrax (see the message above). Fix that and run this again."; return }

    $Bin = Join-Path $Dest ".venv\Scripts"
    $UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if ($UserPath -notlike "*$Bin*") {
        $NewPath = (@($UserPath -split ";" | Where-Object { $_ }) + $Bin) -join ";"
        [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
        Write-Host "Added $Bin to your user PATH (open a new terminal to use it)."
    }
    if (-not (Have "ollama")) { Write-Host "Tip: for free local models install Ollama from https://ollama.com/download" }

    Write-Host "`n==> Done. Next:"
    Write-Host "  nymrax demo      # try it with fake data"
    Write-Host "  nymrax setup     # pick your model and integrations"
    Write-Host "  nymrax doctor    # check everything"
}
