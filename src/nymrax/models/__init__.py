"""Model providers.

One function, :func:`chat`, talks to whichever provider the owner picked in
``config.yaml``. Providers are plain HTTP so there are no SDK lock-ins:

* ``ollama``            - local models (default, free)
* ``anthropic``         - Claude
* ``openai``            - GPT models
* ``gemini``            - Google Gemini
* ``openrouter``        - hundreds of models behind one key
* ``openai_compatible`` - LM Studio, vLLM, Groq, Together, llama.cpp server ...
* ``demo``              - canned answers, no network (used by demo mode and tests)

Add a provider by writing one function and registering it in ``PROVIDERS``.
"""
from __future__ import annotations

from .providers import PROVIDERS, ProviderInfo, ModelError, chat, provider_catalog

__all__ = ["PROVIDERS", "ProviderInfo", "ModelError", "chat", "provider_catalog"]
