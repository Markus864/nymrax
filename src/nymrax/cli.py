"""The ``nymrax`` command.

    nymrax setup                 guided setup (model, integrations, keys, vault)
    nymrax doctor                check everything and say what to fix
    nymrax checklist             what you still need, as a checklist (writes CHECKLIST.local.md)
    nymrax model [provider] [name]   show or change the model
    nymrax chat                  talk in the terminal
    nymrax ask "question"        one question, one answer
    nymrax serve                 API + dashboard + scheduler + always-on integrations
    nymrax connect <service>     sign in to google / youtube / linkedin / x / tiktok / meta / threads
    nymrax enable|disable <integration>
    nymrax integrations          list every integration and its state
    nymrax approvals [list|approve|reject|show|retry] [id] [reason]
    nymrax work [list|add|tick|seed|disable|enable|delete]
    nymrax agents                which AI coding agents are installed
    nymrax mcp                   run Nymrax as an MCP server (stdio) for Claude Desktop, Cursor ...
    nymrax run <service>         run one always-on service in the foreground (slack, voice, cameras, avatar)
    nymrax demo                  try everything with fake data, no keys needed
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import secrets
import shutil
import sys
from pathlib import Path

from . import __version__, config

OK, BAD, WARN = "[ok]  ", "[!!]  ", "[--]  "


# ------------------------------------------------------------------ helpers
def _ask(prompt: str, default: str = "") -> str:
    shown = f" [{default}]" if default else ""
    try:
        val = input(f"{prompt}{shown}: ").strip()
    except EOFError:
        val = ""
    return val or default


def _yes(prompt: str, default: bool = False) -> bool:
    d = "Y/n" if default else "y/N"
    val = _ask(f"{prompt} ({d})").lower()
    return default if not val else val.startswith("y")


def _console_input() -> bool:
    """True only when stdin is an interactive keyboard getpass can read.

    isatty() is not enough on Windows: `< NUL` is a character device, so isatty() is True, yet
    getpass reads the console and waits forever. Ask Windows whether stdin is a real console.
    """
    if not sys.stdin or not sys.stdin.isatty():
        return False
    if os.name != "nt":
        return True
    try:
        import ctypes
        import msvcrt

        handle = msvcrt.get_osfhandle(sys.stdin.fileno())
        mode = ctypes.c_uint32()
        return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
    except Exception:
        return False


def _secret_prompt(label: str) -> str:
    prompt = f"{label} (input hidden, Enter to skip): "
    # getpass reads the keyboard directly (on Windows it ignores stdin), so with no console it
    # waits forever: piped answers, CI, Docker, or an AI agent running `nymrax setup`.
    # Without a terminal, read the next line from stdin like every other question.
    if not _console_input():
        print(prompt, end="", flush=True)
        line = sys.stdin.readline() if sys.stdin else ""
        print()
        return line.strip()
    try:
        return getpass.getpass(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        return ""


def _copy_vault_template(dest: Path) -> int:
    src = _template_dir()
    if src is None:
        return 0
    count = 0
    for p in src.rglob("*"):
        if p.is_dir():
            continue
        target = dest / p.relative_to(src)
        if p.name == ".gitkeep":
            target.parent.mkdir(parents=True, exist_ok=True)
            continue
        if target.exists():
            continue  # never overwrite the owner's notes
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, target)
        count += 1
    return count


def _template_dir() -> Path | None:
    here = Path(__file__).resolve()
    for cand in (here.parents[2] / "vault-template", here.parent / "vault_template"):
        if cand.exists():
            return cand
    return None


# ------------------------------------------------------------------ setup
def cmd_setup(args: argparse.Namespace) -> int:
    from .integrations import base
    from .models.providers import CATALOG

    s = config.load(reload=True)
    print(f"\nNymrax {__version__} setup. Settings go to {s.root}. Press Enter to keep the value in [brackets].\n")

    s.raw["assistant_name"] = _ask("What should your assistant be called?", s.get("assistant_name", "Nymrax"))
    s.raw["owner_name"] = _ask("What should it call you?", s.get("owner_name", "Operator"))
    s.raw["timezone"] = _ask("Your timezone (e.g. America/Chicago, Europe/London)", s.get("timezone", "UTC"))

    print("\nWhich AI model should be the brain?")
    names = [n for n in CATALOG]
    for i, n in enumerate(names, 1):
        print(f"  {i}. {CATALOG[n].label}")
    current = s.get("model.provider", "ollama")
    choice = _ask("Pick a number", str(names.index(current) + 1 if current in names else 1))
    provider = names[int(choice) - 1] if choice.isdigit() and 0 < int(choice) <= len(names) else current
    info = CATALOG[provider]
    s.raw["model"]["provider"] = provider
    if info.example_models:
        print(f"  Common choices: {', '.join(info.example_models)}")
    s.raw["model"]["name"] = _ask("Model name", s.get("model.name") if current == provider else info.default_model)
    if provider == "openai_compatible":
        s.raw["model"]["base_url"] = _ask("Server URL", s.get("model.base_url") or info.default_base_url)
    env: dict[str, str] = {}
    if info.env_key and not config.secret(info.env_key):
        print(f"  Get a key at {info.signup_url}")
        val = _secret_prompt(info.env_key)
        if val:
            env[info.env_key] = val
    if info.notes:
        print(f"  Note: {info.notes}")

    vault_default = s.get("paths.vault") or str(s.root / "vault")
    print("\nNymrax keeps its memory in a folder of markdown notes (you can open it with Obsidian).")
    s.raw["paths"]["vault"] = _ask("Vault folder (an existing Obsidian vault is fine)", vault_default)

    print("\nIntegrations. Turn on what you use; you can change this later with `nymrax enable <name>`.")
    for integ in base.all_integrations():
        if integ.category == "unknown":
            continue
        cur = s.integration(integ.name)
        on = _yes(f"  {integ.label}: {integ.description}", default=bool(cur.get("enabled", integ.settings.get("enabled"))))
        merged = {**integ.settings, **cur, "enabled": on}
        s.raw.setdefault("integrations", {})[integ.name] = merged
        if on:
            for sec in integ.secrets:
                if config.secret(sec.env):
                    continue
                hint = f" ({sec.where})" if sec.where else ""
                print(f"    {sec.label}{hint}{' - optional' if sec.optional else ''}")
                val = _secret_prompt(f"    {sec.env}")
                if val:
                    env[sec.env] = val

    if not config.secret("NYMRAX_API_TOKEN"):
        env["NYMRAX_API_TOKEN"] = secrets.token_urlsafe(32)   # for clients: n8n, apps, scripts (ask only)
    if not config.secret("NYMRAX_OWNER_TOKEN"):
        env["NYMRAX_OWNER_TOKEN"] = secrets.token_urlsafe(32)  # for you: the dashboard asks for this one
    if env:
        config.write_env(env)
    path = config.save(s)
    s = config.load(reload=True)
    copied = _copy_vault_template(s.vault_dir)
    print(f"\nSaved {path}")
    print(f"Secrets saved to {s.root / '.env'} (never commit this file).")
    if copied:
        print(f"Created {copied} starter notes in {s.vault_dir}. Fill in 07-Agent-Memory/PROFILE.md and RULES.md.")
    print("\nNext: `nymrax doctor`, then `nymrax chat` or `nymrax serve`.")
    return 0


# ------------------------------------------------------------------ doctor / checklist
def _doctor_rows() -> list[tuple[str, str, str]]:
    from . import agents
    from .integrations import base
    from .models.providers import CATALOG

    s = config.load(reload=True)
    rows: list[tuple[str, str, str]] = []
    rows.append((OK if sys.version_info >= (3, 10) else BAD, "Python", sys.version.split()[0]))
    rows.append((OK if (s.root / "config.yaml").exists() else WARN, "Config",
                 str(s.root / "config.yaml") if (s.root / "config.yaml").exists() else "run `nymrax setup`"))
    if s.demo:
        rows.append((WARN, "Demo mode", "on: answers and data are fake"))
    p = s.get("model.provider")
    info = CATALOG.get(p)
    if info is None:
        rows.append((BAD, "Model", f"unknown provider {p}"))
    else:
        if info.env_key and not config.secret(info.env_key) and not s.demo:
            rows.append((BAD, "Model", f"{p}: {info.env_key} missing ({info.signup_url})"))
        else:
            try:
                from . import models

                reply = models.chat("Reply with the single word: ready", max_tokens=10, timeout=60, agent_id="doctor")
                rows.append((OK, "Model", f"{p}/{s.get('model.name')} answered: {reply[:30]!r}"))
            except Exception as exc:
                rows.append((BAD, "Model", f"{p}/{s.get('model.name')}: {exc}"))
    rows.append((OK if (s.vault_dir / "07-Agent-Memory" / "PROFILE.md").exists() else WARN, "Vault",
                 str(s.vault_dir) if (s.vault_dir / "07-Agent-Memory").exists() else "starter notes missing: run setup"))
    api_t, owner_t = config.secret("NYMRAX_API_TOKEN"), config.secret("NYMRAX_OWNER_TOKEN")
    rows.append((OK if api_t else WARN, "API token",
                 "set (clients can ask and file requests, never approve)" if api_t
                 else "not set: server only accepts local calls, which can ask but never approve"))
    if api_t and api_t == owner_t:
        rows.append((BAD, "Owner token", "same value as the API token: the server refuses to start. Make them different"))
    else:
        rows.append((OK if owner_t else WARN, "Owner token",
                     "set (the dashboard asks for this one to approve)" if owner_t
                     else "not set: nothing over HTTP can approve; run setup, or approve in the terminal or Slack"))
    for integ in base.all_integrations():
        if integ.category == "unknown":
            rows.append((BAD, f"  {integ.name}", integ.description))
            continue
        if not (s.demo or base.enabled(integ.name)):
            continue
        ok, detail = base.check(integ.name)
        rows.append((OK if ok else BAD, f"  {integ.label}", detail))
        for sw in integ.software:
            if sw.split()[0].lower() in {"ffmpeg", "ollama", "docker", "n8n", "node"}:
                found = shutil.which(sw.split()[0].lower())
                rows.append((OK if found else WARN, f"    {sw.split()[0]}", "found" if found else f"not found: {sw}"))
    found = [n for n, ok in agents.available().items() if ok]
    rows.append((OK if found else WARN, "Coding agents", ", ".join(found) or "none installed (optional)"))
    return rows


def cmd_doctor(args: argparse.Namespace) -> int:
    rows = _doctor_rows()
    width = max(len(r[1]) for r in rows)
    for mark, name, detail in rows:
        print(f"{mark}{name.ljust(width)}  {detail}")
    bad = sum(1 for r in rows if r[0] == BAD)
    print(f"\n{'All good.' if not bad else f'{bad} problem(s). Fix the [!!] lines, then run `nymrax doctor` again.'}")
    return 1 if bad else 0


def cmd_checklist(args: argparse.Namespace) -> int:
    from .integrations import base
    from .models.providers import CATALOG

    s = config.load(reload=True)
    lines = ["# Your Nymrax checklist", "", "Generated by `nymrax checklist`. Tick items as you go.", "",
             "## Core", ""]
    tick = lambda ok: "[x]" if ok else "[ ]"  # noqa: E731
    lines.append(f"- {tick(sys.version_info >= (3, 10))} Python 3.10 or newer")
    lines.append(f"- {tick((s.root / 'config.yaml').exists())} Ran `nymrax setup`")
    info = CATALOG.get(s.get("model.provider"), CATALOG["ollama"])
    if info.env_key:
        lines.append(f"- {tick(bool(config.secret(info.env_key)))} {info.label} key `{info.env_key}` ({info.signup_url})")
    else:
        lines.append(f"- {tick(shutil.which('ollama') is not None or info.name != 'ollama')} {info.label} installed"
                     f"{' (' + info.signup_url + ')' if info.signup_url else ''}")
    lines.append(f"- {tick((s.vault_dir / '07-Agent-Memory' / 'PROFILE.md').exists())} Vault created and PROFILE.md filled in")
    lines.append(f"- {tick(bool(config.secret('NYMRAX_API_TOKEN')))} API token set (for n8n, apps, scripts)")
    lines.append(f"- {tick(bool(config.secret('NYMRAX_OWNER_TOKEN')))} Owner token set (the dashboard approves with it)")
    lines += ["", "## Integrations you turned on", ""]
    any_on = False
    for integ in base.all_integrations():
        if integ.category == "unknown" or not base.enabled(integ.name):
            continue
        any_on = True
        lines.append(f"### {integ.label}{' (paid service)' if integ.paid else ''}")
        if integ.pip_extra:
            lines.append(f"- [ ] `pip install \"nymrax[{integ.pip_extra}]\"`")
        for sw in integ.software:
            lines.append(f"- [ ] Install: {sw}")
        for sec in integ.secrets:
            lines.append(f"- {tick(bool(config.secret(sec.env)))} {sec.label}: `{sec.env}`"
                         f"{' - ' + sec.where if sec.where else ''}{' (optional)' if sec.optional else ''}")
        if integ.docs:
            lines.append(f"- [ ] Read `docs/{integ.docs}`")
        lines.append("")
    if not any_on:
        lines.append("None yet. Turn some on with `nymrax enable <name>` (see `nymrax integrations`).")
    lines += ["", "## Available but off", ""]
    for integ in base.all_integrations():
        if integ.category != "unknown" and not base.enabled(integ.name):
            lines.append(f"- {integ.label}: {integ.description}")
    out = Path(args.output or (s.root / "CHECKLIST.local.md"))
    out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))
    print(f"\nSaved to {out}")
    return 0


# ------------------------------------------------------------------ model / integrations
def cmd_model(args: argparse.Namespace) -> int:
    from .models.providers import CATALOG

    s = config.load(reload=True)
    if not args.provider:
        print(f"Current: {s.get('model.provider')} / {s.get('model.name')}\n\nProviders:")
        for info in CATALOG.values():
            key = f"  needs {info.env_key}" if info.env_key else ""
            print(f"  {info.name:18} {info.label}{key}")
        print("\nChange with: nymrax model <provider> [model-name]")
        return 0
    if args.provider not in CATALOG:
        print(f"Unknown provider. Choose from: {', '.join(CATALOG)}")
        return 1
    s.raw["model"]["provider"] = args.provider
    s.raw["model"]["name"] = args.name or CATALOG[args.provider].default_model
    config.save(s)
    print(f"Model set to {args.provider} / {s.raw['model']['name']}.")
    info = CATALOG[args.provider]
    if info.env_key and not config.secret(info.env_key):
        print(f"Add {info.env_key} to {s.root / '.env'} ({info.signup_url})")
    return 0


def cmd_integrations(args: argparse.Namespace) -> int:
    from .integrations import base

    s = config.load(reload=True)
    for integ in base.all_integrations():
        state = "on " if base.enabled(integ.name) else "off"
        paid = " (paid)" if integ.paid else ""
        print(f"  [{state}] {integ.name:12} {integ.label}{paid} - {integ.description}")
    print(f"\nTurn one on: nymrax enable <name>    Config: {s.root / 'config.yaml'}")
    return 0


def _set_enabled(name: str, on: bool) -> int:
    from .integrations import base

    info = base.get(name)
    if info is None:
        print(f"No integration called {name}. See `nymrax integrations`.")
        return 1
    s = config.load(reload=True)
    cur = s.raw.setdefault("integrations", {}).get(name) or {}
    s.raw["integrations"][name] = {**info.settings, **cur, "enabled": on}
    config.save(s)
    print(f"{info.label} {'enabled' if on else 'disabled'}.")
    if on:
        missing = [sec.env for sec in info.secrets if not sec.optional and not config.secret(sec.env)]
        if missing:
            print(f"Add to {s.root / '.env'}: {', '.join(missing)}")
        if info.docs:
            print(f"Setup guide: docs/{info.docs}")
    return 0


def cmd_connect(args: argparse.Namespace) -> int:
    name = args.service.lower()
    module_name = {"facebook": "meta", "instagram": "meta", "twitter": "x", "gmail": "google"}.get(name, name)
    try:
        mod = __import__(f"nymrax.integrations.{module_name}", fromlist=["x"])
    except ImportError:
        print(f"Nothing to connect for '{name}'. See `nymrax integrations`.")
        return 1
    if hasattr(mod, "connect"):
        result = mod.connect(name, manual=args.manual)
    elif hasattr(mod, "authorize"):
        result = mod.authorize()
    else:
        print(f"{name} uses keys in .env instead of a sign-in. See its docs page.")
        return 1
    print(json.dumps(result, indent=2, default=str) if result is not None else "Connected.")
    return 0


# ------------------------------------------------------------------ talking
def cmd_ask(args: argparse.Namespace) -> int:
    from .router import handle

    print(handle(" ".join(args.text), surface="cli")["answer"])
    return 0


def cmd_chat(args: argparse.Namespace) -> int:
    from .router import handle

    s = config.load()
    print(f"{s.get('assistant_name', 'Nymrax')} is listening. Type 'exit' to leave.\n")
    while True:
        try:
            text = input("you > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if text.lower() in {"exit", "quit", "bye"}:
            return 0
        if text:
            r = handle(text, surface="cli", session="terminal")
            print(f"\n{r['answer']}\n")


def cmd_serve(args: argparse.Namespace) -> int:
    from .router.server import serve

    serve(args.host, args.port)
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from . import mcp_server

    mcp_server.main()
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    funcs = {"slack": ("slack", "run_listener"), "voice": ("voice", "run_voice_loop"),
             "cameras": ("cameras", "run_camera_watch"), "avatar": ("avatar", "run_avatar_agent"),
             "telegram": ("telegram", "run_listener"), "youtube_comments": ("youtube_comments", "run_loop"),
             "camera-listener": ("camera_listener", "run_camera_listener")}
    if args.service not in funcs:
        print(f"Run one of: {', '.join(funcs)}")
        return 1
    module, func = funcs[args.service]
    mod = __import__(f"nymrax.integrations.{module}", fromlist=[func])
    getattr(mod, func)()
    return 0


# ------------------------------------------------------------------ memory / briefing / crews
def cmd_memory(args: argparse.Namespace) -> int:
    from .memory import conversation, neural, preferences

    if args.action == "index":
        print(json.dumps(neural.build_index(force=args.full), indent=2, default=str))
    elif args.action == "stats":
        print(json.dumps(neural.index_stats() or {"index": "not built yet: run `nymrax memory index`"},
                         indent=2, default=str))
    elif args.action == "search":
        for hit in neural.search(args.query, limit=8):
            print(f"{hit['score']:.3f}  {hit['path']}\n    {hit['text'][:200]}")
    elif args.action == "distill":
        from . import models
        out = conversation.distill_profile(days=args.days, narrator=lambda system, user: models.chat(
            user, system=system, purpose="crew", agent_id="agent_ops.memory"))
        print(out or "Nothing new to distill.")
    elif args.action == "export":
        print(preferences.export_markdown())
    return 0


def cmd_brief(args: argparse.Namespace) -> int:
    from .work import briefing

    res = briefing.morning_digest() if args.digest else briefing.morning_brief()
    print(res["answer"])
    return 0 if res.get("ok") else 1


def cmd_social(args: argparse.Namespace) -> int:
    from .social import jobs, post_queue, publisher, replies, slot_book, stats, voice_learning

    actions = {
        "status": lambda: {"queue": post_queue.counts(),
                           "upcoming": slot_book.upcoming(hours=48), "today": slot_book.day_report()},
        "fill": post_queue.fill, "plan": slot_book.ensure_planned, "publish": publisher.publish_due,
        "stats": stats.collect, "voice": voice_learning.synth, "replies": replies.run_once,
        "seed": jobs.install_seeds,
    }
    print(json.dumps(actions[args.action](), indent=2, default=str))
    return 0


def cmd_crew(args: argparse.Namespace) -> int:
    from .departments import crew

    goal = " ".join(args.goal)
    res = crew.ask_chief_of_staff(goal) if args.dept == "cos" else crew.run_department(args.dept, goal, tier=args.tier)
    print(res.get("answer") or res.get("error"))
    for k in ("engine", "tools", "saved_to", "queue_id", "seconds"):
        if res.get(k):
            print(f"[{k}] {res[k]}")
    return 0 if res.get("ok") else 1


# ------------------------------------------------------------------ approvals / work / agents
def cmd_approvals(args: argparse.Namespace) -> int:
    from .approvals import gate, queue

    if args.action in (None, "list"):
        pending = queue.list_pending()
        if not pending:
            print("Nothing is waiting for your approval.")
        for r in pending:
            print(f"{r.queue_id}  {r.action_kind:18} {r.summary}  (from {r.requested_by})")
            for ev in r.evidence:
                if ev.get("kind") == "review":
                    print(f"    review: {ev.get('verdict')} - {ev.get('notes')}")
        return 0
    if not args.id:
        print("Give the request id, e.g. nymrax approvals approve apv-123-abcd")
        return 1
    reason = " ".join(args.reason or [])
    if args.action == "approve":
        queue.approve(args.id, via="cli", reason=reason)
        print(json.dumps(gate.execute_approved(args.id), indent=2, default=str))
    elif args.action == "reject":
        queue.reject(args.id, via="cli", reason=reason)
        print(f"Rejected {args.id}.")
    elif args.action == "retry":
        print(json.dumps(gate.execute_approved(args.id, force=args.force), indent=2, default=str))
    elif args.action == "show":
        rec = queue.get(args.id)
        print(json.dumps(rec.to_dict() if rec else {"error": "not found"}, indent=2, default=str))
    return 0


def cmd_work(args: argparse.Namespace) -> int:
    from .work import dispatcher, queue

    a = args.action or "list"
    if a == "list":
        for i in queue.list_items():
            sched = i["schedule"] or i["trigger_kind"]
            print(f"#{i['id']:<4} {i['status']:9} {i['dept']:16} {sched:22} {i['title']}")
    elif a == "add":
        item_id = queue.enqueue(dept=args.dept, goal=" ".join(args.goal) or (args.kind or ""), tier=args.tier,
                                trigger_kind="scheduled" if args.schedule else "manual", schedule=args.schedule,
                                **({"meta": {"kind": args.kind}} if args.kind else {}))
        print(f"Added job #{item_id}.")
    elif a == "tick":
        for r in dispatcher.tick():
            print(json.dumps({k: v for k, v in r.items() if k != "answer"}, default=str))
    elif a == "seed":
        print(f"Added {len(dispatcher.seed_defaults())} starter job(s).")
    elif a in {"enable", "disable"}:
        queue.set_enabled(int(args.id), a == "enable")
        print(f"Job #{args.id} {a}d.")
    elif a == "delete":
        print("Deleted." if queue.delete(int(args.id)) else "No such job.")
    return 0


def cmd_agents(args: argparse.Namespace) -> int:
    from . import agents

    for name, ok in agents.available().items():
        print(f"  {'[installed]' if ok else '[missing]  '} {name}")
    print("\nUse them from chat: \"ask claude to ...\", \"have codex ...\"")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    import tempfile

    # The demo files fake approvals, memory and department output. Keep them out of the real
    # NYMRAX_HOME, or the owner's first real brief reports the demo's fake items.
    saved = {k: os.environ.get(k) for k in ("NYMRAX_DEMO", "NYMRAX_HOME")}
    scratch = tempfile.mkdtemp(prefix="nymrax-demo-")
    os.environ["NYMRAX_DEMO"] = "1"
    os.environ["NYMRAX_HOME"] = scratch
    try:
        config.load(reload=True)
        from .router import handle

        print("Demo mode: fake data, no keys, nothing leaves your machine.\n")
        for q in ["what's the weather", "check my email", "what's on my calendar",
                  "marketing: three post ideas about our new product",
                  "finance: should I cancel the subscriptions I don't use?", "ask claude to tidy my notes folder"]:
            r = handle(q, surface="cli", session="demo")
            print(f"you > {q}\n{r['answer']}\n   ({r['route']})\n")
        print("Now try `NYMRAX_DEMO=1 nymrax chat` or run `nymrax setup` for the real thing.")
        return 0
    finally:
        # Memory is saved on background threads. Let them finish while NYMRAX_HOME still points at
        # the scratch folder, or a late write lands in the real home or recreates the folder.
        try:
            from .memory import conversation

            conversation.flush(timeout=10.0)
        except Exception:  # noqa: BLE001 - cleanup must not hide the demo's own result
            pass
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        config.load(reload=True)
        shutil.rmtree(scratch, ignore_errors=True)
        if os.path.exists(scratch):  # a file closed late (Windows cannot delete an open file)
            import gc
            import time

            gc.collect()
            time.sleep(0.5)
            shutil.rmtree(scratch, ignore_errors=True)


# ------------------------------------------------------------------ main
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="nymrax", description="Your own AI company on your own machine.")
    p.add_argument("--version", action="version", version=f"nymrax {__version__}")
    sub = p.add_subparsers(dest="command")
    sub.add_parser("setup").set_defaults(func=cmd_setup)
    sub.add_parser("doctor").set_defaults(func=cmd_doctor)
    c = sub.add_parser("checklist")
    c.add_argument("--output")
    c.set_defaults(func=cmd_checklist)
    m = sub.add_parser("model")
    m.add_argument("provider", nargs="?")
    m.add_argument("name", nargs="?")
    m.set_defaults(func=cmd_model)
    sub.add_parser("integrations").set_defaults(func=cmd_integrations)
    for verb in ("enable", "disable"):
        e = sub.add_parser(verb)
        e.add_argument("name")
        e.set_defaults(func=lambda a, v=verb: _set_enabled(a.name, v == "enable"))
    cn = sub.add_parser("connect")
    cn.add_argument("service")
    cn.add_argument("--manual", action="store_true", help="paste the redirect URL instead of a local callback")
    cn.set_defaults(func=cmd_connect)
    a = sub.add_parser("ask")
    a.add_argument("text", nargs="+")
    a.set_defaults(func=cmd_ask)
    sub.add_parser("chat").set_defaults(func=cmd_chat)
    sv = sub.add_parser("serve")
    sv.add_argument("--host")
    sv.add_argument("--port", type=int)
    sv.set_defaults(func=cmd_serve)
    sub.add_parser("mcp").set_defaults(func=cmd_mcp)
    r = sub.add_parser("run")
    r.add_argument("service")
    r.set_defaults(func=cmd_run)
    ap = sub.add_parser("approvals")
    ap.add_argument("action", nargs="?", choices=["list", "approve", "reject", "show", "retry"])
    ap.add_argument("id", nargs="?")
    ap.add_argument("reason", nargs="*")
    ap.add_argument("--force", action="store_true", help="retry even if it was marked running")
    ap.set_defaults(func=cmd_approvals)
    w = sub.add_parser("work")
    w.add_argument("action", nargs="?", choices=["list", "add", "tick", "seed", "enable", "disable", "delete"])
    w.add_argument("--dept", default="executive")
    w.add_argument("--tier", default="readonly")
    w.add_argument("--schedule")
    w.add_argument("--kind", help="run a registered job kind instead of the department crew")
    w.add_argument("--id")
    w.add_argument("goal", nargs="*")
    w.set_defaults(func=cmd_work)
    sub.add_parser("agents").set_defaults(func=cmd_agents)
    mem = sub.add_parser("memory", help="vector index, search, conversation distill, preferences")
    mem.add_argument("action", choices=["index", "stats", "search", "distill", "export"])
    mem.add_argument("query", nargs="?", default="")
    mem.add_argument("--full", action="store_true", help="index: rebuild everything")
    mem.add_argument("--days", type=int, default=1, help="distill: how many days of conversations")
    mem.set_defaults(func=cmd_memory)
    br = sub.add_parser("brief", help="run the morning briefing graph now (posts to Slack)")
    br.add_argument("--digest", action="store_true", help="fact-only digest, no model")
    br.set_defaults(func=cmd_brief)
    so = sub.add_parser("social", help="social pipeline: queue, slots, publish, stats, voice, replies")
    so.add_argument("action", choices=["status", "fill", "plan", "publish", "stats", "voice", "replies", "seed"])
    so.set_defaults(func=cmd_social)
    cw = sub.add_parser("crew", help="run a department crew (CrewAI) on a goal")
    cw.add_argument("dept", help="department key, or 'cos' for the hierarchical chief of staff")
    cw.add_argument("goal", nargs="+")
    cw.add_argument("--tier", choices=["readonly", "propose", "execute"])
    cw.set_defaults(func=cmd_crew)
    sub.add_parser("demo").set_defaults(func=cmd_demo)
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to a code page without emoji
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
