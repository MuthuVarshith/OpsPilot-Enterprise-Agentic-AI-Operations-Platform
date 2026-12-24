"""Google Gemini through the Gemini Developer API and the official google-genai SDK."""

from __future__ import annotations

import re
import time
from typing import Any

import httpx
from google import genai
from google.genai import errors, types
from pydantic import BaseModel

from app.core.config import Settings
from app.llm.interfaces.parsing import inline_refs, parse_model
from app.llm.interfaces.types import (
    HealthStatus,
    InvalidOutputError,
    LLMConfigurationError,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    Message,
    ModelInfo,
    RateLimitError,
    StructuredResponse,
    ToolCall,
    ToolSchema,
    TransientLLMError,
    Usage,
)

# Documented placeholder for function calls that did not come from Gemini, for example after a provider switch.
_FOREIGN_SIGNATURE = b"skip_thought_signature_validator"


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, settings: Settings, client: genai.Client | None = None) -> None:
        if not settings.gemini_api_key:
            raise LLMConfigurationError("GEMINI_API_KEY is not set")
        self.model = settings.gemini_model
        if settings.llm_free_models_only and self.model not in settings.free_gemini_models:
            raise LLMConfigurationError(
                f"{self.model} is not in GEMINI_FREE_MODELS. OpsPilot only uses models with a free tier unless "
                "LLM_FREE_MODELS_ONLY is turned off"
            )
        self._thinking_level = settings.gemini_thinking_level
        self._client = client or genai.Client(
            api_key=settings.gemini_api_key.get_secret_value(),
            http_options=types.HttpOptions(
                timeout=int(settings.llm_timeout_seconds * 1000),
                retry_options=types.HttpRetryOptions(attempts=1),  # the router owns retries
            ),
        )

    def _config(self, request: LLMRequest, **extra: Any) -> types.GenerateContentConfig:
        thinking = None
        if self.model.startswith("gemini-3"):
            thinking = types.ThinkingConfig(thinking_level=types.ThinkingLevel(self._thinking_level.upper()))
        return types.GenerateContentConfig(
            system_instruction=request.system,
            max_output_tokens=request.max_output_tokens,
            thinking_config=thinking,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            **extra,
        )

    @staticmethod
    def _contents(messages: list[Message]) -> list[types.Content]:
        contents: list[types.Content] = []
        for m in messages:
            if m.role == "assistant":
                if m.provider == "gemini" and m.provider_state is not None:
                    contents.append(m.provider_state)
                    continue
                parts = [types.Part(text=m.content)] if m.content else []
                for i, call in enumerate(m.tool_calls):
                    parts.append(
                        types.Part(
                            function_call=types.FunctionCall(id=call.id, name=call.name, args=call.arguments),
                            thought_signature=_FOREIGN_SIGNATURE if i == 0 else None,
                        )
                    )
                contents.append(types.Content(role="model", parts=parts or [types.Part(text="(no text)")]))
            elif m.role == "tool":
                part = types.Part(
                    function_response=types.FunctionResponse(
                        id=m.tool_call_id, name=m.tool_name, response={"result": m.content}
                    )
                )
                # Results of parallel calls must arrive together in one turn.
                if (
                    contents
                    and contents[-1].role == "user"
                    and contents[-1].parts
                    and contents[-1].parts[0].function_response
                ):
                    contents[-1].parts.append(part)
                else:
                    contents.append(types.Content(role="user", parts=[part]))
            else:
                contents.append(types.Content(role="user", parts=[types.Part(text=m.content)]))
        return contents

    async def _call(self, request: LLMRequest, config: types.GenerateContentConfig) -> LLMResponse:
        try:
            result = await self._client.aio.models.generate_content(
                model=self.model,
                contents=self._contents(request.messages),
                config=config,  # type: ignore[arg-type]
            )
        except errors.APIError as exc:
            raise self._translate(exc) from exc
        except (httpx.HTTPError, TimeoutError, ConnectionError) as exc:
            raise TransientLLMError(f"Gemini request failed: {type(exc).__name__}") from exc

        candidate = result.candidates[0] if result.candidates else None
        content = candidate.content if candidate else None
        parts = (content.parts if content else None) or []
        if not parts:
            reason = candidate.finish_reason if candidate else "blocked"
            raise InvalidOutputError(f"Gemini returned no content (finish reason: {reason})")
        usage = result.usage_metadata
        output = None
        if usage:
            output = (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)
        return LLMResponse(
            text="".join(p.text for p in parts if p.text and not p.thought),
            provider=self.name,
            model=self.model,
            provider_state=content,
            tool_calls=[
                ToolCall(
                    p.function_call.id or f"call_{i}",
                    p.function_call.name or "",
                    dict(p.function_call.args or {}),
                )
                for i, p in enumerate(parts)
                if p.function_call
            ],
            usage=Usage(usage.prompt_token_count if usage else None, output),
        )

    @staticmethod
    def _translate(exc: errors.APIError) -> Exception:
        message = f"Gemini error {exc.code}: {(exc.message or exc.status or '')[:300]}"
        if exc.code == 429:
            details = str(exc.details)
            retry = re.search(r"'retryDelay':\s*'([\d.]+)s'", details)
            seconds = float(retry.group(1)) if retry else _retry_after(getattr(exc.response, "headers", None))
            return RateLimitError(
                message, seconds, exhausted="PerDay" in details or "prepayment" in details.lower()
            )
        if exc.code in (408, 500, 502, 503, 504):
            return TransientLLMError(message, _retry_after(getattr(exc.response, "headers", None)))
        return LLMConfigurationError(message)

    async def generate(self, request: LLMRequest) -> LLMResponse:
        return await self._call(request, self._config(request))

    async def generate_structured[T: BaseModel](
        self, request: LLMRequest, schema: type[T]
    ) -> StructuredResponse[T]:
        config = self._config(
            request,
            response_mime_type="application/json",
            response_json_schema=inline_refs(schema.model_json_schema()),
        )
        response = await self._call(request, config)
        return StructuredResponse(parse_model(response.text, schema), response)

    async def generate_with_tools(self, request: LLMRequest, tools: list[ToolSchema]) -> LLMResponse:
        declarations = [
            types.FunctionDeclaration(
                name=t.name, description=t.description, parameters_json_schema=inline_refs(t.parameters)
            )
            for t in tools
        ]
        return await self._call(
            request, self._config(request, tools=[types.Tool(function_declarations=declarations)])
        )

    async def health_check(self) -> HealthStatus:
        """Reads model metadata, which does not use up generation quota."""
        started = time.monotonic()
        try:
            await self._client.aio.models.get(model=self.model)
        except errors.APIError as exc:
            return HealthStatus(False, f"Gemini error {exc.code}: {(exc.message or '')[:200]}")
        except Exception as exc:
            return HealthStatus(False, f"Cannot reach Gemini: {type(exc).__name__}")
        return HealthStatus(True, f"{self.model} is available", int((time.monotonic() - started) * 1000))

    def get_model_info(self) -> ModelInfo:
        return ModelInfo(
            self.name, self.model, False, 1_048_576, True, True, False, "Gemini Developer API, free tier"
        )


def _retry_after(headers: Any) -> float | None:
    try:
        return float(headers["retry-after"]) if headers and "retry-after" in headers else None
    except (TypeError, ValueError):
        return None
