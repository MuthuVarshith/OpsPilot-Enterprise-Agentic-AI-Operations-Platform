from __future__ import annotations

from app.core.config import Settings
from app.llm.interfaces.types import LLMConfigurationError, LLMProvider
from app.llm.providers.gemini import GeminiProvider
from app.llm.providers.mock import MockProvider
from app.llm.providers.nvidia import NvidiaProvider
from app.llm.router import CallRecorder, LLMRouter, _discard
from app.observability.logging import get_logger

log = get_logger(__name__)


def create_provider(name: str, settings: Settings) -> LLMProvider:
    if name == "gemini":
        return GeminiProvider(settings)
    if name == "nvidia":
        return NvidiaProvider(settings)
    if name == "mock":
        return MockProvider()
    raise LLMConfigurationError(f"Unknown LLM provider {name}")


def create_router(settings: Settings, recorder: CallRecorder = _discard) -> LLMRouter:
    """Without a usable provider the app still starts in demo mode, on the mock, and says so. Outside demo mode it refuses."""
    notice = None
    try:
        primary = create_provider(settings.llm_provider, settings)
    except LLMConfigurationError as exc:
        if not settings.demo_mode:
            raise
        notice = f"{settings.llm_provider} is selected but cannot be used: {exc}. Running on the rule-based mock."
        log.warning("llm_primary_not_usable", provider=settings.llm_provider, error=str(exc))
        primary = MockProvider()
    fallback = None
    if settings.llm_fallback_provider not in ("none", primary.name):
        try:
            fallback = create_provider(settings.llm_fallback_provider, settings)
        except LLMConfigurationError as exc:
            log.warning("llm_fallback_not_usable", provider=settings.llm_fallback_provider, error=str(exc))
    return LLMRouter(
        primary, fallback, max_retries=settings.llm_max_retries, backoff_base=settings.llm_backoff_base_seconds,
        backoff_max=settings.llm_backoff_max_seconds, recorder=recorder, notice=notice,
    )
