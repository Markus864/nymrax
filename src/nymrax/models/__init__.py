"""Model providers.

One function, :func:`chat`, talks to whichever provider the owner picked in
``config.yaml``. Providers are plain HTTP so there are no SDK lock-ins:

* ``ollama``            - local models (default, free)
* ``anthropic``         - Claude
* ``openai``            - GPT models
* ``gemini``            - Google Gemini
* ``openrouter``        - hundreds of models behind one key
* ``openai_compatible`` - LM Studio, vLLM, Groq, Together, llama.cpp server ...
* ``claude_cli``        - the installed Claude Code CLI (``claude -p``), your Claude login
* ``demo``              - canned answers, no network (used by demo mode and tests)

Add a provider by writing one function and registering it in ``PROVIDERS``.
``model.fallback`` lists providers to try when the main one fails.
"""
from __future__ import annotations

from .providers import (PROVIDERS, ChatResult, ModelError, ProviderInfo, SpendCapError, chat, chat_full,
                        provider_catalog)

__all__ = ["PROVIDERS", "ChatResult", "ModelError", "ProviderInfo", "SpendCapError", "chat", "chat_full",
           "provider_catalog"]
