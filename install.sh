#!/usr/bin/env sh
# Nymrax installer for macOS, Linux and WSL. Read it before you run it.
#   curl -fsSL https://raw.githubusercontent.com/Markus864/nymrax/main/install.sh | sh
set -eu
REPO="${NYMRAX_REPO:-https://github.com/Markus864/nymrax.git}"
DEST="${NYMRAX_DIR:-$HOME/nymrax}"
EXTRAS="${NYMRAX_EXTRAS:-}"

need() { command -v "$1" >/dev/null 2>&1; }
say() { printf '\n==> %s\n' "$1"; }

PY=""
for c in python3.13 python3.12 python3.11 python3; do
  if need "$c" && "$c" -c 'import sys; sys.exit(0 if (3,11) <= sys.version_info < (3,14) else 1)'; then PY="$c"; break; fi
done
[ -n "$PY" ] || { echo "Python 3.11 to 3.13 is required: https://www.python.org/downloads/"; exit 1; }
need git || { echo "git is required: https://git-scm.com/downloads"; exit 1; }

if [ -d "$DEST/.git" ]; then say "Updating $DEST"; git -C "$DEST" pull --ff-only
else say "Downloading Nymrax to $DEST"; git clone --depth 1 "$REPO" "$DEST"; fi

say "Creating a virtual environment"
"$PY" -m venv "$DEST/.venv"
"$DEST/.venv/bin/python" -m pip install --upgrade pip >/dev/null
if [ -n "$EXTRAS" ]; then "$DEST/.venv/bin/pip" install -e "$DEST[$EXTRAS]"; else "$DEST/.venv/bin/pip" install -e "$DEST"; fi

mkdir -p "$HOME/.local/bin"
ln -sf "$DEST/.venv/bin/nymrax" "$HOME/.local/bin/nymrax"

need ollama || echo "Tip: for free local models install Ollama from https://ollama.com/download"

say "Done. Next:"
echo "  nymrax demo      # try it with fake data"
echo "  nymrax setup     # pick your model and integrations"
echo "  nymrax doctor    # check everything"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "Add ~/.local/bin to your PATH to use 'nymrax' anywhere.";; esac
