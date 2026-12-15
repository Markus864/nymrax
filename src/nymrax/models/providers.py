from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

import requests

from .. import config


class ModelError(RuntimeError):
    """Raised when a provider call fails. The message never contains keys."""


class SpendCapError(ModelError):
    """The daily spend cap is reached, so paid calls are paused. A fallback chain never hops to
    another paid provider because of this: every hop checks the cap again."""


@dataclass(frozen=True)
class ProviderInfo:
    name: str
    label: str
    env_key: str  # "" when no key is needed
    default_model: str
    default_base_url: str
    signup_url: str
    notes: str = ""
    example_models: tuple[str, ...] = field(default_factory=tuple)


CATALOG: dict[str, ProviderInfo] = {
    "ollama": ProviderInfo(
        "ollama", "Ollama (local, free)", "", "llama3.1:8b", "http://127.0.0.1:11434",
        "https://ollama.com/download",
        "Runs on your own machine. Pull a model first: `ollama pull llama3.1:8b`.",
        ("llama3.1:8b", "qwen2.5:7b", "gemma3:4b", "mistral:7b"),
    ),
    "anthropic": ProviderInfo(
        "anthropic", "Anthropic Claude", "ANTHROPIC_API_KEY", "claude-sonnet-5-5",
        "https://api.anthropic.com", "https://console.anthropic.com/",
        "", ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"),
    ),
    "openai": ProviderInfo(
        "openai", "OpenAI", "OPENAI_API_KEY", "gpt-4o-mini", "https://api.openai.com/v1",
        "https://platform.openai.com/api-keys", "", ("gpt-4o", "gpt-4o-mini"),
    ),
    "gemini": ProviderInfo(
        "gemini", "Google Gemini", "GEMINI_API_KEY", "gemini-2.0-flash",
        "https://generativelanguage.googleapis.com/v1beta", "https://aistudio.google.com/apikey",
        "", ("gemini-2.0-flash", "gemini-1.5-pro"),
    ),
    "openrouter": ProviderInfo(
        "openrouter", "OpenRouter (many models, one key)", "OPENROUTER_API_KEY",
        "meta-llama/llama-3.1-70b-instruct", "https://openrouter.ai/api/v1",
        "https://openrouter.ai/keys", "", (),
    ),
    "openai_compatible": ProviderInfo(
        "openai_compatible", "Any OpenAI-compatible server (LM Studio, vLLM, Groq ...)",
        "OPENAI_COMPATIBLE_API_KEY", "local-model", "http://127.0.0.1:1234/v1", "",
        "Set model.base_url to your server. The key is optional for local servers.", (),
    ),
    "claude_cli": ProviderInfo(
        "claude_cli", "Claude Code CLI (`claude -p`, uses your Claude login)", "", "default", "",
        "https://claude.com/claude-code",
        "Runs the installed `claude` command headless with no tools. Text only (no images). "
        "Set model.name to a model alias such as sonnet, or leave it as 'default'.", ("default", "sonnet", "opus", "haiku"),
    ),
    "demo": ProviderInfo(
        "demo", "Demo (no model, canned answers)", "", "demo", "", "",
        "Lets you try Nymrax before you set up any model.", (),
    ),
}


def provider_catalog() -> list[ProviderInfo]:
    return list(CATALOG.values())


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _norm_messages(messages: Iterable[dict[str, Any]] | str) -> list[dict[str, Any]]:
    if isinstance(messages, str):
        return [{"role": "user", "content": messages}]
    return [dict(m) for m in messages]


def _image_b64(image: str | bytes | Path) -> str:
    if isinstance(image, bytes):
        return base64.b64encode(image).decode()
    p = Path(image)
    if p.exists():
        return base64.b64encode(p.read_bytes()).decode()
    return str(image)  # already base64


def _mime(b64: str) -> str:
    """The image type from its first bytes (providers reject a PNG labelled as JPEG)."""
    try:
        head = base64.b64decode(b64[:48] + "=" * (-len(b64[:48]) % 4))
    except Exception:  # noqa: BLE001
        return "image/jpeg"
    if head.startswith(b"\x89PNG"):
        return "image/png"
    if head.startswith(b"GIF8"):
        return "image/gif"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def _post(url: str, *, headers: dict[str, str], body: dict[str, Any], timeout: float) -> dict[str, Any]:
    try:
        resp = requests.post(url, headers=headers, json=body, timeout=timeout)
    except requests.RequestException as exc:  # network down, DNS, refused
        raise ModelError(f"could not reach {url.split('?')[0]}: {exc.__class__.__name__}") from None
    if resp.status_code >= 400:
        text = resp.text[:300].replace("\n", " ")
        raise ModelError(f"{url.split('?')[0]} returned HTTP {resp.status_code}: {text}")
    return resp.json()


def _key(info: ProviderInfo, required: bool = True) -> str:
    if not info.env_key:
        return ""
    val = config.secret(info.env_key)
    if required and not val:
        raise ModelError(f"{info.env_key} is not set. Run `nymrax setup` or add it to ~/.nymrax/.env")
    return val


# --------------------------------------------------------------------------
# providers
# --------------------------------------------------------------------------

def _ollama(msgs, *, system, model, base_url, temperature, max_tokens, images, timeout):
    if system:
        msgs = [{"role": "system", "content": system}] + msgs
    if images:
        msgs[-1]["images"] = [_image_b64(i) for i in images]
    data = _post(f"{base_url.rstrip('/')}/api/chat", headers={}, timeout=timeout, body={
        "model": model, "messages": msgs, "stream": False,
        "options": {"temperature": temperature, "num_predict": max_tokens},
    })
    usage = {"in": data.get("prompt_eval_count", 0), "out": data.get("eval_count", 0)}
    return data.get("message", {}).get("content", ""), usage


def _anthropic(msgs, *, system, model, base_url, temperature, max_tokens, images, timeout):
    info = CATALOG["anthropic"]
    if images:
        content: list[dict[str, Any]] = []
        for i in images:
            b64 = _image_b64(i)
            content.append({"type": "image", "source": {"type": "base64", "media_type": _mime(b64), "data": b64}})
        content.append({"type": "text", "text": msgs[-1]["content"]})
        msgs[-1] = {"role": "user", "content": content}
    body: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "messages": msgs,
                            "temperature": temperature}
    if system:
        body["system"] = system
    data = _post(f"{base_url.rstrip('/')}/v1/messages", timeout=timeout, body=body, headers={
        "x-api-key": _key(info), "anthropic-version": "2023-06-01", "content-type": "application/json",
    })
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    u = data.get("usage", {})
    return text, {"in": u.get("input_tokens", 0), "out": u.get("output_tokens", 0)}


def _openai_like(info_name: str):
    def call(msgs, *, system, model, base_url, temperature, max_tokens, images, timeout):
        info = CATALOG[info_name]
        key = _key(info, required=info_name != "openai_compatible")
        if system:
            msgs = [{"role": "system", "content": system}] + msgs
        if images:
            parts: list[dict[str, Any]] = [{"type": "text", "text": msgs[-1]["content"]}]
            for i in images:
                b64 = _image_b64(i)
                parts.append({"type": "image_url", "image_url": {"url": f"data:{_mime(b64)};base64,{b64}"}})
            msgs[-1] = {"role": "user", "content": parts}
        headers = {"content-type": "application/json"}
        if key:
            headers["authorization"] = f"Bearer {key}"
        data = _post(f"{base_url.rstrip('/')}/chat/completions", headers=headers, timeout=timeout, body={
            "model": model, "messages": msgs, "temperature": temperature, "max_tokens": max_tokens,
        })
        choice = (data.get("choices") or [{}])[0]
        u = data.get("usage", {}) or {}
        return choice.get("message", {}).get("content", "") or "", {
            "in": u.get("prompt_tokens", 0), "out": u.get("completion_tokens", 0)}
    return call


def _gemini(msgs, *, system, model, base_url, temperature, max_tokens, images, timeout):
    info = CATALOG["gemini"]
    contents = []
    for m in msgs:
        role = "model" if m["role"] == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": str(m["content"])}]})
    if images:
        for i in images:
            b64 = _image_b64(i)
            contents[-1]["parts"].append({"inline_data": {"mime_type": _mime(b64), "data": b64}})
    body: dict[str, Any] = {"contents": contents,
                            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    url = f"{base_url.rstrip('/')}/models/{model}:generateContent"
    data = _post(url, timeout=timeout, body=body,
                 headers={"content-type": "application/json", "x-goog-api-key": _key(info)})
    cands = data.get("candidates") or [{}]
    text = "".join(p.get("text", "") for p in cands[0].get("content", {}).get("parts", []))
    u = data.get("usageMetadata", {})
    return text, {"in": u.get("promptTokenCount", 0), "out": u.get("candidatesTokenCount", 0)}


_CLAUDE_KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")


def _flatten(msgs: list[dict[str, Any]], system: str | None) -> str:
    """One text prompt for a CLI that has no message list. Nothing goes on the command line."""
    if len(msgs) == 1 and not system:
        return str(msgs[0].get("content", ""))
    parts: list[str] = []
    if system:
        parts.append("[Instructions]\n" + system.strip())
    if len(msgs) == 1:
        parts.append(str(msgs[0].get("content", "")))
    else:
        parts.append("[Conversation so far]")
        for m in msgs:
            who = "Assistant" if m.get("role") == "assistant" else "User"
            parts.append(f"{who}: {m.get('content', '')}")
        parts.append("Reply to the last User message as the Assistant.")
    return "\n\n".join(parts)


def _claude_cli(msgs, *, system, model, base_url, temperature, max_tokens, images, timeout):
    """Chat through the installed Claude Code CLI: ``claude -p`` with the prompt on stdin.

    Runs with no tools, no saved session, an empty working folder and a scrubbed environment (only
    Claude's own sign-in variables get through). JSON output carries token usage and the cost
    Claude Code reports, which the spend guard records. Temperature and max_tokens are not options
    of the CLI and are ignored."""
    if images:
        raise ModelError("claude_cli cannot look at images; use a vision model for that (anthropic, openai, gemini)")
    s = config.load()
    exe = (s.get("model.claude_cli_path") or "").strip() or shutil.which("claude")
    if not exe:
        raise ModelError("the 'claude' command was not found. Install Claude Code, sign in, or set model.claude_cli_path")
    # --strict-mcp-config / --disable-slash-commands / --setting-sources project keep your own MCP servers,
    # skills and user settings out of this call: measured on a real install, a one-word reply dropped from
    # about 990,000 input tokens (about $1) to about 5,700 (a tenth of a cent).
    cmd = [exe, "-p", "--output-format", "json", "--tools", "", "--no-session-persistence",
           "--strict-mcp-config", "--disable-slash-commands", "--setting-sources", "project"]
    if model and model != "default":
        cmd += ["--model", model]
    cmd += [str(a) for a in (s.get("model.claude_cli_args") or [])]
    from ..agents import mesh  # lazy: mesh imports the approval gate

    prompt = _flatten(msgs, system)
    try:
        with tempfile.TemporaryDirectory() as empty:
            proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=timeout, cwd=empty, env=mesh.scrubbed_env(_CLAUDE_KEYS))
    except subprocess.TimeoutExpired:
        raise ModelError(f"claude_cli timed out after {int(timeout)}s") from None
    except OSError as exc:
        raise ModelError(f"could not run claude: {exc.__class__.__name__}") from None
    out = (proc.stdout or "").strip()
    data: Any = None
    try:
        data = json.loads(out) if out else None
    except ValueError:
        data = None
    if isinstance(data, list):  # stream-style output: the last "result" entry is the answer
        data = next((d for d in reversed(data) if isinstance(d, dict) and d.get("type") == "result"), None)
    if isinstance(data, dict):
        if data.get("is_error") or str(data.get("subtype", "")).startswith("error"):
            raise ModelError(("claude_cli: " + str(data.get("result") or data.get("subtype") or "error"))[:300])
        u = data.get("usage") or {}
        tin = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        usage: dict[str, Any] = {"in": tin, "out": int(u.get("output_tokens") or 0)}
        if isinstance(data.get("total_cost_usd"), (int, float)):
            usage["cost_usd"] = float(data["total_cost_usd"])
        return str(data.get("result") or ""), usage
    if proc.returncode != 0:
        tail = re.sub(r"\s+", " ", (proc.stderr or out)[-300:]).strip()
        raise ModelError(f"claude_cli failed (exit {proc.returncode}): {tail}")
    if not out:
        raise ModelError("claude_cli returned nothing")
    return out, {"in": max(1, len(prompt) // 4), "out": max(1, len(out) // 4)}  # plain text: estimate


def _demo(msgs, *, system, model, base_url, temperature, max_tokens, images, timeout):
    last = str(msgs[-1]["content"]) if msgs else ""
    if "PASS" in (system or "") and "HOLD" in (system or ""):
        return "PASS\nDemo reviewer: nothing to fix.", {"in": 0, "out": 0}
    snippet = last.strip().splitlines()[0][:160] if last.strip() else "(empty)"
    return (f"[demo answer] I would handle: \"{snippet}\". Pick a real model with "
            f"`nymrax model` to get real answers."), {"in": 0, "out": 0}


PROVIDERS: dict[str, Callable[..., tuple[str, dict[str, int]]]] = {
    "ollama": _ollama,
    "anthropic": _anthropic,
    "openai": _openai_like("openai"),
    "openrouter": _openai_like("openrouter"),
    "openai_compatible": _openai_like("openai_compatible"),
    "gemini": _gemini,
    "claude_cli": _claude_cli,
    "demo": _demo,
}


FREE_PROVIDERS = {"demo", "ollama"}  # local or canned: never blocked by the spend cap


def resolve(purpose: str = "main") -> tuple[str, str, str]:
    """Return (provider, model, base_url) for a purpose: main | crew | review."""
    s = config.load()
    if s.demo:
        return "demo", "demo", ""
    provider = s.get("model.provider") or "ollama"
    model = s.get("model.name") or CATALOG.get(provider, CATALOG["ollama"]).default_model
    base_url = (s.get("model.base_url") or "").strip()
    if purpose in {"crew", "review"}:
        alt_p = (s.get(f"model.{purpose}_provider") or "").strip()
        alt_m = (s.get(f"model.{purpose}_name") or "").strip()
        if alt_p and alt_p != provider:
            # a different provider never inherits the main model's server address (or its key)
            provider, model = alt_p, alt_m or CATALOG[alt_p].default_model
            base_url = (s.get(f"model.{purpose}_base_url") or "").strip()
        elif alt_p or alt_m:
            model = alt_m or model
            base_url = (s.get(f"model.{purpose}_base_url") or "").strip() or base_url
    if provider not in CATALOG:
        raise ModelError(f"unknown provider '{provider}'. Choose one of: {', '.join(CATALOG)}")
    return provider, model, base_url or CATALOG[provider].default_base_url


def parse_chain_entry(entry: Any) -> tuple[str, str, str]:
    """One ``model.fallback`` entry as (provider, model, base_url).

    ``"ollama"`` (that provider's default model), ``"openai/gpt-4o-mini"`` (provider, then the model name,
    which may itself contain slashes or colons) or ``{provider: .., name: .., base_url: ..}``."""
    if isinstance(entry, dict):
        p = str(entry.get("provider") or "").strip()
        m = str(entry.get("name") or entry.get("model") or "").strip()
        b = str(entry.get("base_url") or "").strip()
    else:
        p, _, m = str(entry).strip().partition("/")
        b = ""
    if p not in CATALOG:
        raise ModelError(f"unknown provider '{p}' in model.fallback. Choose one of: {', '.join(CATALOG)}")
    return p, m or CATALOG[p].default_model, b or CATALOG[p].default_base_url


def fallback_chain() -> list[tuple[str, str, str]]:
    """The configured ``model.fallback`` list, skipping entries that are not valid providers."""
    out: list[tuple[str, str, str]] = []
    for entry in config.load().get("model.fallback") or []:
        try:
            out.append(parse_chain_entry(entry))
        except ModelError:
            continue
    return out


@dataclass
class ChatResult:
    """A reply plus who produced it (``chat_full``). ``tried`` lists the providers that failed first."""
    text: str
    provider: str
    model: str
    usage: dict[str, Any] = field(default_factory=dict)
    tried: list[str] = field(default_factory=list)
    routed_local: bool = False


def chat(messages: Iterable[dict[str, Any]] | str, **kwargs: Any) -> str:
    """Send a conversation to the configured model and return the reply text (see :func:`chat_full`)."""
    return chat_full(messages, **kwargs).text


def chat_full(messages: Iterable[dict[str, Any]] | str, *, system: str | None = None,
              provider: str | None = None, model: str | None = None, purpose: str = "main",
              temperature: float | None = None, max_tokens: int | None = None,
              images: list[str | bytes | Path] | None = None, timeout: float = 180.0,
              agent_id: str = "nymrax", fallback: bool | None = None) -> ChatResult:
    """Like :func:`chat`, and says which provider answered.

    ``fallback`` (default: on unless you named a provider or model) turns on two safety nets, both
    skipped for ``purpose="review"`` and for calls with images (a reviewer or a vision call must never be
    swapped for a weaker model without anyone noticing):

    * at ``cost.fallback_threshold`` of the daily cap, a paid main model is replaced by the local
      ``cost.fallback_provider`` / ``cost.fallback_model`` (agents matching ``cost.exempt_agents`` are not);
    * if the main provider fails (ModelError, network), the entries of ``model.fallback`` are tried in order.

    Every hop re-checks the spend cap, so a chain never reaches a paid provider after the cap is hit.
    """
    s = config.load()
    p, m, base = resolve(purpose)
    if provider:
        p = provider
        base = CATALOG[p].default_base_url if p in CATALOG else base
    if model:
        m = model
    use_fallback = (provider is None and model is None) if fallback is None else bool(fallback)
    use_fallback = use_fallback and purpose != "review" and not images
    from ..cost import guard  # local import avoids a cycle

    cands: list[tuple[str, str, str, bool]] = [(p, m, base, False)]
    if use_fallback and not s.demo:
        if p not in FREE_PROVIDERS and guard.should_use_local(agent_id):
            lp, lm, lb = guard.fallback_target()
            if lp in PROVIDERS:
                cands.insert(0, (lp, lm, lb, True))
        for cp, cm, cb in fallback_chain():
            if all((cp, cm) != (c[0], c[1]) for c in cands):
                cands.append((cp, cm, cb, False))
    kwargs = dict(
        temperature=s.get("model.temperature", 0.3) if temperature is None else temperature,
        max_tokens=s.get("model.max_tokens", 1500) if max_tokens is None else max_tokens,
        images=images, timeout=timeout)
    errors: list[str] = []
    last: Exception | None = None
    for cp, cm, cb, routed in cands:
        if cp not in PROVIDERS:
            last = ModelError(f"unknown provider '{cp}'. Choose one of: {', '.join(PROVIDERS)}")
        elif cp not in FREE_PROVIDERS and guard.is_suspended(agent_id):
            last = SpendCapError(f"daily spend cap reached; '{agent_id}' is paused until tomorrow")
        else:
            started = time.time()
            try:
                text, usage = PROVIDERS[cp](_norm_messages(messages), system=system, model=cm, base_url=cb, **kwargs)
            except ModelError as exc:
                last = exc
            except (requests.RequestException, ValueError, KeyError, TypeError) as exc:  # a malformed reply
                last = ModelError(f"{cp} gave an unusable reply: {exc.__class__.__name__}")
            else:
                guard.record(agent_id=agent_id, provider=cp, model=cm, tokens_in=usage.get("in", 0),
                             tokens_out=usage.get("out", 0), seconds=time.time() - started,
                             cost_usd=usage.get("cost_usd"), routed=routed)
                return ChatResult(text.strip(), cp, cm, dict(usage), errors, routed)
        errors.append(f"{cp}: {last}")
    if len(cands) == 1 and last is not None:
        raise last
    msg = "every model failed: " + " | ".join(errors)
    raise (SpendCapError(msg) if isinstance(last, SpendCapError) and all("daily spend cap" in e for e in errors)
           else ModelError(msg))
