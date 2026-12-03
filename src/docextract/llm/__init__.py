from __future__ import annotations

from langchain_core.globals import set_llm_cache
from langchain_core.language_models import BaseChatModel

from docextract.config import Settings, get_settings

from .cache import DiskCache
from .claude_cli import ClaudeCLIChatModel
from .fake import FakeChatModel
from .replay import Recorder, get_recorder, set_recorder
from .structured import structured
from .usage import Usage

__all__ = [
    "ClaudeCLIChatModel",
    "FakeChatModel",
    "Recorder",
    "get_recorder",
    "set_recorder",
    "Usage",
    "get_chat_model",
    "structured",
]

_DEFAULT_MODELS = {
    "anthropic": "claude-haiku-4-5",
    "openai": "gpt-4o-mini",
    "google": "gemini-2.5-flash",
}


def get_chat_model(settings: Settings | None = None) -> BaseChatModel:
    s = settings or get_settings()
    set_llm_cache(DiskCache(s.llm_cache_dir) if s.llm_cache else None)
    p = s.llm_provider
    if p == "fake":
        return FakeChatModel(responses=["{}"])
    if p == "claude_cli":
        return ClaudeCLIChatModel(model=s.llm_model or "haiku", timeout=s.llm_timeout)
    if p in _DEFAULT_MODELS:
        from langchain.chat_models import init_chat_model

        model = s.llm_model if s.llm_model not in ("", "haiku") else _DEFAULT_MODELS[p]
        provider = {"anthropic": "anthropic", "openai": "openai", "google": "google_genai"}[p]
        return init_chat_model(model, model_provider=provider, temperature=0)
    raise ValueError(f"unknown LLM_PROVIDER: {p}")
