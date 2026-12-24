"""The provider-independent LLM contract. Agents depend on this module and never on a provider."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel


@dataclass(slots=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(slots=True)
class Message:
    role: Literal["user", "assistant", "tool"]
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    tool_name: str | None = None
    # Opaque data a provider needs to see again on the next turn, such as Gemini thought signatures.
    provider: str | None = None
    provider_state: Any = None


@dataclass(slots=True)
class ToolSchema:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(slots=True)
class LLMRequest:
    task: str
    system: str
    messages: list[Message]
    max_output_tokens: int = 8192
    # The same facts the prompt contains, as data. Only the rule-based mock reads it.
    context: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(slots=True)
class LLMResponse:
    text: str
    provider: str
    model: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    mocked: bool = False
    provider_state: Any = None

    def as_message(self) -> Message:
        return Message(
            role="assistant",
            content=self.text,
            tool_calls=self.tool_calls,
            provider=self.provider,
            provider_state=self.provider_state,
        )


@dataclass(slots=True)
class StructuredResponse[T: BaseModel]:
    data: T
    response: LLMResponse


@dataclass(slots=True)
class ModelInfo:
    provider: str
    model: str
    mocked: bool
    context_window: int | None
    supports_tools: bool
    supports_structured_output: bool
    supports_embeddings: bool
    notes: str = ""


@dataclass(slots=True)
class HealthStatus:
    ok: bool
    detail: str
    latency_ms: int | None = None


class LLMError(Exception):
    """Base for provider failures."""


class LLMConfigurationError(LLMError):
    """Wrong key, unknown model, or a model the cost policy does not allow. Retrying cannot help."""


class TransientLLMError(LLMError):
    """Timeouts, 5xx, dropped connections."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class RateLimitError(TransientLLMError):
    """`exhausted` means a daily or credit quota, where waiting a few seconds is pointless."""

    def __init__(self, message: str, retry_after: float | None = None, *, exhausted: bool = False) -> None:
        super().__init__(message, retry_after)
        self.exhausted = exhausted


class InvalidOutputError(LLMError):
    """The model answered, but not in the requested shape."""


class LLMUnavailableError(LLMError):
    """Every configured provider failed. The workflow pauses on this."""


class UnsupportedCapabilityError(LLMError):
    pass


class LLMProvider(ABC):
    name: str
    model: str

    @abstractmethod
    async def generate(self, request: LLMRequest) -> LLMResponse: ...

    @abstractmethod
    async def generate_structured[T: BaseModel](
        self, request: LLMRequest, schema: type[T]
    ) -> StructuredResponse[T]: ...

    @abstractmethod
    async def generate_with_tools(self, request: LLMRequest, tools: list[ToolSchema]) -> LLMResponse: ...

    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise UnsupportedCapabilityError(f"{self.name} embeddings are not used, OpsPilot embeds locally")

    @abstractmethod
    async def health_check(self) -> HealthStatus: ...

    @abstractmethod
    def get_model_info(self) -> ModelInfo: ...

    async def aclose(self) -> None:
        return None
