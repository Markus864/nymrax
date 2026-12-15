"""Regenerate .env.example, config.example.yaml and docs/checklist.md from the code.

Run after adding or changing an integration:  python scripts/generate_examples.py
"""
from __future__ import annotations

import copy
import os
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ["NYMRAX_HOME"] = tempfile.mkdtemp()

from nymrax import config  # noqa: E402
from nymrax.integrations import base  # noqa: E402
from nymrax.models.providers import CATALOG  # noqa: E402


def env_example(integrations) -> str:
    out = ["# Nymrax secrets. Copy to ~/.nymrax/.env (or $NYMRAX_HOME/.env) and fill in only what you use.",
           "# Never commit the filled-in file.", "",
           "# Protects the HTTP API and dashboard. `nymrax setup` makes one for you.",
           "NYMRAX_API_TOKEN=", "", "# --- Model providers (only the one you picked) ---"]
    for info in CATALOG.values():
        if info.env_key:
            out.append(f"# {info.label}: {info.signup_url}")
            out.append(f"{info.env_key}=")
    seen = {info.env_key for info in CATALOG.values() if info.env_key}
    for integ in integrations:
        rows = [s for s in integ.secrets if s.env not in seen]
        if not rows:
            continue
        out += ["", f"# --- {integ.label} (docs/{integ.docs or 'integrations'}) ---"]
        for s in rows:
            seen.add(s.env)
            note = f" ({s.where})" if s.where else ""
            out.append(f"# {s.label}{note}{' - optional' if s.optional else ''}")
            out.append(f"{s.env}=")
    return "\n".join(out) + "\n"


def config_example(integrations) -> str:
    data = copy.deepcopy(config.DEFAULTS)
    data["demo"] = False
    data["integrations"] = {}
    for integ in integrations:
        data["integrations"][integ.name] = {**integ.settings, "enabled": False}
    head = ("# Nymrax settings. Copy to ~/.nymrax/config.yaml, or run `nymrax setup` to write it for you.\n"
            "# Secrets never go here: they live in .env next to this file.\n"
            "# Environment variables NYMRAX_MODEL_PROVIDER, NYMRAX_MODEL, NYMRAX_VAULT, NYMRAX_PORT override these.\n\n")
    return head + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)


def checklist(integrations) -> str:
    out = ["# Checklist: what you need", "",
           "Run `nymrax checklist` for a personal version that ticks off what you already have.", "",
           "## Everyone", "", "- [ ] Python 3.10 or newer (or Docker)",
           "- [ ] A model: Ollama on your machine (free) or a key from one of the providers below",
           "- [ ] About 1 GB of disk for Nymrax; more for local models", "",
           "| Model provider | Key | Get it |", "|---|---|---|"]
    for info in CATALOG.values():
        out.append(f"| {info.label} | `{info.env_key or '-'}` | {info.signup_url or '-'} |")
    out += ["", "## Per integration (only the ones you turn on)", ""]
    for integ in integrations:
        out.append(f"### {integ.label}{' (paid service)' if integ.paid else ''}")
        out.append("")
        out.append(integ.description)
        out.append("")
        if integ.pip_extra:
            out.append(f"- [ ] `pip install \"nymrax[{integ.pip_extra}]\"`")
        for sw in integ.software:
            out.append(f"- [ ] {sw}")
        for s in integ.secrets:
            out.append(f"- [ ] `{s.env}`: {s.label}{' - ' + s.where if s.where else ''}{' (optional)' if s.optional else ''}")
        if integ.docs:
            out.append(f"- [ ] Setup guide: [{integ.docs}]({integ.docs})")
        out.append("")
    return "\n".join(out)


def main() -> None:
    integrations = [i for i in base.all_integrations() if i.category != "unknown"]
    bad = [i.name for i in base.all_integrations() if i.category == "unknown"]
    if bad:
        print("WARNING: these integrations failed to import:", bad)
    (ROOT / ".env.example").write_text(env_example(integrations), encoding="utf-8", newline="\n")
    (ROOT / "config.example.yaml").write_text(config_example(integrations), encoding="utf-8", newline="\n")
    (ROOT / "docs" / "checklist.md").write_text(checklist(integrations), encoding="utf-8", newline="\n")
    print(f"Wrote .env.example, config.example.yaml, docs/checklist.md for {len(integrations)} integrations")


if __name__ == "__main__":
    main()
