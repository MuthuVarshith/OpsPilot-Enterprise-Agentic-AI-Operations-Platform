"""Wraps the configured providers with retry, quota and fallback policy, and records every call."""

from __future__ import annotations

import asyncio
import contextvars
import random
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any

from pydantic import BaseModel

from app.llm.interfaces.types import (
    InvalidOutputError,
    LLMConfigurationError,
    LLMError,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    LLMUnavailableError,
    Message,
    RateLimitError,
    StructuredResponse,
    ToolSchema,
    TransientLLMError,
)
from app.observability.logging import get_logger
from app.observability.tracing import span

log = get_logger(__name__)
EXHAUSTED_COOLDOWN = 600.0


@dataclass(slots=True)
class CallScope:
    """Ties model calls to the agent run that made them."""

    workflow_id: uuid.UUID | None = None
    agent_execution_id: uuid.UUID | None = None
    mocked: bool = field(default=False)


call_scope: contextvars.ContextVar[CallScope | None] = contextvars.ContextVar("llm_call_scope", default=None)


@dataclass(slots=True)
class CallRecord:
    scope: CallScope
    provider: str
    model: str
    operation: str
    ok: bool
    mocked: bool
    is_fallback: bool
    latency_ms: int
    retries: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    error: str | None = None


CallRecorder = Callable[[CallRecord], Awaitable[None]]


async def _discard(_: CallRecord) -> None:
    return None


class LLMRouter:
    def __init__(
        self,
        primary: LLMProvider,
        fallback: LLMProvider | None = None,
        *,
        max_retries: int = 4,
        backoff_base: float = 2.0,
        backoff_max: float = 60.0,
        recorder: CallRecorder = _discard,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        notice: str | None = None,
    ) -> None:
        self.primary, self.fallback = primary, fallback
        self.notice = notice
        self._max_retries, self._base, self._max = max_retries, backoff_base, backoff_max
        self._recorder, self._sleep = recorder, sleep
        self._blocked_until: dict[str, float] = {}

    @property
    def providers(self) -> list[LLMProvider]:
        return [self.primary, *([self.fallback] if self.fallback else [])]

    async def generate(self, request: LLMRequest) -> LLMResponse:
        return await self._route("generate", request, lambda p, r: p.generate(r), lambda r: r)

    async def generate_with_tools(self, request: LLMRequest, tools: list[ToolSchema]) -> LLMResponse:
        return await self._route(
            "generate_with_tools", request, lambda p, r: p.generate_with_tools(r, tools), lambda r: r
        )

    async def generate_structured[T: BaseModel](
        self, request: LLMRequest, schema: type[T]
    ) -> StructuredResponse[T]:
        return await self._route(
            "generate_structured",
            request,
            lambda p, r: p.generate_structured(r, schema),
            lambda r: r.response,
        )

    async def _route(
        self,
        operation: str,
        request: LLMRequest,
        call: Callable[[LLMProvider, LLMRequest], Awaitable[Any]],
        unwrap: Callable[[Any], LLMResponse],
    ) -> Any:
        reasons: list[str] = []
        for provider in self.providers:
            wait = self._blocked_until.get(provider.name, 0) - time.monotonic()
            if wait > 0:
                reasons.append(f"{provider.name}: out of quota, next try in {int(wait)} s")
                continue
            try:
                return await self._attempt(provider, operation, request, call, unwrap)
            except LLMError as exc:
                if isinstance(exc, RateLimitError):
                    pause = max(exc.retry_after or 0, EXHAUSTED_COOLDOWN if exc.exhausted else self._max)
                    self._blocked_until[provider.name] = time.monotonic() + pause
                reasons.append(f"{provider.name}: {exc}")
                log.warning(
                    "llm_provider_failed", provider=provider.name, model=provider.model, error=str(exc)
                )
        raise LLMUnavailableError("No configured AI provider could answer. " + " | ".join(reasons))

    async def _attempt(
        self,
        provider: LLMProvider,
        operation: str,
        request: LLMRequest,
        call: Callable[[LLMProvider, LLMRequest], Awaitable[Any]],
        unwrap: Callable[[Any], LLMResponse],
    ) -> Any:
        repaired = False
        retries = 0
        started = time.monotonic()
        while True:
            try:
                with span(
                    "llm.call",
                    provider=provider.name,
                    model=provider.model,
                    operation=operation,
                    task=request.task,
                ):
                    result = await call(provider, request)
                await self._record(provider, operation, started, retries, unwrap(result), None)
                return result
            except InvalidOutputError as exc:
                if repaired:
                    await self._record(provider, operation, started, retries, None, str(exc))
                    raise
                repaired, retries = True, retries + 1
                note = (
                    f"Your last reply could not be used: {exc}. Answer again in exactly the requested format."
                )
                request = replace(request, messages=[*request.messages, Message("user", note)])
            except TransientLLMError as exc:
                hopeless = (isinstance(exc, RateLimitError) and exc.exhausted) or (
                    exc.retry_after or 0
                ) > self._max
                if hopeless or retries >= self._max_retries:
                    await self._record(provider, operation, started, retries, None, str(exc))
                    raise
                delay = exc.retry_after or min(self._max, self._base * 2**retries)
                delay += random.uniform(0, max(delay * 0.25, 0.05))
                retries += 1
                log.warning(
                    "llm_retry",
                    provider=provider.name,
                    attempt=retries,
                    delay=round(delay, 2),
                    error=str(exc),
                )
                await self._sleep(delay)
            except LLMConfigurationError as exc:
                await self._record(provider, operation, started, retries, None, str(exc))
                raise

    async def _record(
        self,
        provider: LLMProvider,
        operation: str,
        started: float,
        retries: int,
        response: LLMResponse | None,
        error: str | None,
    ) -> None:
        scope = call_scope.get() or CallScope()
        mocked = provider.get_model_info().mocked
        if response and mocked:
            scope.mocked = True
        await self._recorder(
            CallRecord(
                scope=scope,
                provider=provider.name,
                model=provider.model,
                operation=operation,
                ok=error is None,
                mocked=mocked,
                is_fallback=provider is not self.primary,
                retries=retries,
                error=error,
                latency_ms=int((time.monotonic() - started) * 1000),
                input_tokens=response.usage.input_tokens if response else None,
                output_tokens=response.usage.output_tokens if response else None,
            )
        )

    def record_with(self, recorder: CallRecorder) -> None:
        self._recorder = recorder

    async def aclose(self) -> None:
        for provider in self.providers:
            await provider.aclose()
