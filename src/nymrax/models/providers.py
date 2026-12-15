from __future__ import annotations

import base64
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

import requests

from .. import config


class ModelError(RuntimeError):
    """Raised when a provider call fails. The message never contains keys."""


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
        content: list[dict[str, Any]] = [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _image_b64(i)}}
            for i in images
        ]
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
            parts += [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{_image_b64(i)}"}}
                      for i in images]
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
        contents[-1]["parts"] += [{"inline_data": {"mime_type": "image/jpeg", "data": _image_b64(i)}}
                                  for i in images]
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
    "demo": _demo,
}


def resolve(purpose: str = "main") -> tuple[str, str, str]:
    """Return (provider, model, base_url) for a purpose: main | crew | review."""
    s = config.load()
    if s.demo:
        return "demo", "demo", ""
    provider = s.get("model.provider") or "ollama"
    model = s.get("model.name") or CATALOG.get(provider, CATALOG["ollama"]).default_model
    if purpose in {"crew", "review"}:
        alt_p = (s.get(f"model.{purpose}_provider") or "").strip()
        alt_m = (s.get(f"model.{purpose}_name") or "").strip()
        if alt_p:
            provider, model = alt_p, alt_m or CATALOG[alt_p].default_model
    base_url = (s.get("model.base_url") or "").strip() or CATALOG[provider].default_base_url
    return provider, model, base_url


def chat(messages: Iterable[dict[str, Any]] | str, *, system: str | None = None,
         provider: str | None = None, model: str | None = None, purpose: str = "main",
         temperature: float | None = None, max_tokens: int | None = None,
         images: list[str | bytes | Path] | None = None, timeout: float = 180.0,
         agent_id: str = "nymrax") -> str:
    """Send a conversation to the configured model and return the reply text."""
    s = config.load()
    p, m, base = resolve(purpose)
    if provider:
        p = provider
        base = CATALOG[p].default_base_url if p in CATALOG else base
    if model:
        m = model
    if p not in PROVIDERS:
        raise ModelError(f"unknown provider '{p}'. Choose one of: {', '.join(PROVIDERS)}")
    from ..cost import guard  # local import avoids a cycle

    if p != "demo" and guard.is_suspended(agent_id):
        raise ModelError(f"daily spend cap reached; '{agent_id}' is paused until tomorrow")
    started = time.time()
    text, usage = PROVIDERS[p](
        _norm_messages(messages), system=system, model=m, base_url=base,
        temperature=s.get("model.temperature", 0.3) if temperature is None else temperature,
        max_tokens=s.get("model.max_tokens", 1500) if max_tokens is None else max_tokens,
        images=images, timeout=timeout,
    )
    guard.record(agent_id=agent_id, provider=p, model=m, tokens_in=usage.get("in", 0),
                 tokens_out=usage.get("out", 0), seconds=time.time() - started)
    return text.strip()
