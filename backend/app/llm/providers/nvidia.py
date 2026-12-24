"""NVIDIA-hosted models through the API catalog's chat completions endpoint, called with plain HTTP.

Hosted endpoints differ. Some models accept `tools` and `response_format`, others reject them as unknown fields. In
`auto` mode the provider tries the native feature once, and if the endpoint refuses it, describes the tools in the
prompt and parses a JSON reply instead. What was learned is reported by `get_model_info`.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.core.config import Settings
from app.llm.interfaces.parsing import extract_json, inline_refs, parse_model
from app.llm.interfaces.types import (
    HealthStatus,
    InvalidOutputError,
    LLMConfigurationError,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    ModelInfo,
    RateLimitError,
    StructuredResponse,
    ToolCall,
    ToolSchema,
    TransientLLMError,
    Usage,
)


class _FeatureRejectedError(Exception):
    pass


class _EmulatedCall(BaseModel):
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class _EmulatedReply(BaseModel):
    tool_calls: list[_EmulatedCall] = Field(default_factory=list)
    text: str = ""


class NvidiaProvider(LLMProvider):
    name = "nvidia"

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not settings.nvidia_api_key:
            raise LLMConfigurationError("NVIDIA_API_KEY is not set")
        self.model = settings.nvidia_model
        self._native_tools: bool | None = {"auto": None, "always": True, "never": False}[
            settings.nvidia_native_tools
        ]
        self._forced = settings.nvidia_native_tools == "always"
        self._native_schema: bool | None = None
        self._http = httpx.AsyncClient(
            base_url=settings.nvidia_base_url,
            headers={
                "Authorization": f"Bearer {settings.nvidia_api_key.get_secret_value()}",
                "Accept": "application/json",
            },
            timeout=settings.llm_timeout_seconds,
            transport=transport,
        )

    @staticmethod
    def _messages(request: LLMRequest, *, native: bool, suffix: str = "") -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = [{"role": "system", "content": request.system + suffix}]
        for m in request.messages:
            if m.role == "assistant" and m.tool_calls:
                if native:
                    out.append(
                        {
                            "role": "assistant",
                            "content": m.content or "",
                            "tool_calls": [
                                {
                                    "id": c.id,
                                    "type": "function",
                                    "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
                                }
                                for c in m.tool_calls
                            ],
                        }
                    )
                else:
                    calls = [{"name": c.name, "arguments": c.arguments} for c in m.tool_calls]
                    out.append({"role": "assistant", "content": json.dumps({"tool_calls": calls})})
            elif m.role == "tool":
                if native:
                    out.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content})
                else:
                    text = f"Result of {m.tool_name}:\n{m.content}"
                    if out[-1]["role"] == "user":
                        out[-1]["content"] += "\n\n" + text
                    else:
                        out.append({"role": "user", "content": text})
            else:
                out.append({"role": m.role, "content": m.content})
        return out

    async def _post(self, request: LLMRequest, messages: list[dict[str, Any]], **extra: Any) -> LLMResponse:
        body = {
            "model": self.model,
            "messages": messages,
            "max_tokens": request.max_output_tokens,
            "stream": False,
            **extra,
        }
        try:
            reply = await self._http.post("/chat/completions", json=body)
        except httpx.HTTPError as exc:
            raise TransientLLMError(f"NVIDIA request failed: {type(exc).__name__}") from exc
        if reply.status_code != 200:
            raise self._translate(reply, bool(extra))
        try:
            data = reply.json()
            message = data["choices"][0]["message"]
        except (ValueError, KeyError, IndexError) as exc:
            raise InvalidOutputError("NVIDIA returned a response without a message") from exc
        usage = data.get("usage") or {}
        calls = []
        for call in message.get("tool_calls") or []:
            raw = call["function"].get("arguments") or "{}"
            try:
                arguments = json.loads(raw) if isinstance(raw, str) else raw
            except json.JSONDecodeError as exc:
                raise InvalidOutputError(
                    f"Arguments for {call['function']['name']} are not valid JSON"
                ) from exc
            calls.append(ToolCall(call.get("id") or uuid.uuid4().hex, call["function"]["name"], arguments))
        return LLMResponse(
            text=message.get("content") or "",
            provider=self.name,
            model=self.model,
            tool_calls=calls,
            usage=Usage(usage.get("prompt_tokens"), usage.get("completion_tokens")),
        )

    @staticmethod
    def _translate(reply: httpx.Response, used_feature: bool) -> Exception:
        message = f"NVIDIA error {reply.status_code}: {reply.text[:300]}"
        try:
            retry_after = float(reply.headers["retry-after"])
        except (KeyError, ValueError):
            retry_after = None
        if reply.status_code == 402:
            return RateLimitError(message, exhausted=True)
        if reply.status_code == 429:
            return RateLimitError(message, retry_after)
        if reply.status_code in (202, 408) or reply.status_code >= 500:
            return TransientLLMError(message, retry_after)
        if reply.status_code in (400, 422) and used_feature:
            return _FeatureRejectedError(message)
        return LLMConfigurationError(message)

    async def generate(self, request: LLMRequest) -> LLMResponse:
        return await self._post(request, self._messages(request, native=bool(self._native_tools)))

    async def generate_structured[T: BaseModel](
        self, request: LLMRequest, schema: type[T]
    ) -> StructuredResponse[T]:
        definition = inline_refs(schema.model_json_schema())
        native = bool(self._native_tools)
        suffix = f"\n\nReply with one JSON object and nothing else. It must match this JSON Schema:\n{json.dumps(definition)}"
        messages = self._messages(request, native=native, suffix=suffix)
        if self._native_schema is not False:
            try:
                response = await self._post(
                    request,
                    messages,
                    response_format={
                        "type": "json_schema",
                        "json_schema": {"name": schema.__name__, "schema": definition},
                    },
                )
                self._native_schema = True
                return StructuredResponse(parse_model(response.text, schema), response)
            except _FeatureRejectedError:
                self._native_schema = False
        response = await self._post(request, messages)
        return StructuredResponse(parse_model(response.text, schema), response)

    async def generate_with_tools(self, request: LLMRequest, tools: list[ToolSchema]) -> LLMResponse:
        if self._native_tools is not False:
            spec = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": inline_refs(t.parameters),
                    },
                }
                for t in tools
            ]
            try:
                response = await self._post(
                    request, self._messages(request, native=True), tools=spec, tool_choice="auto"
                )
                self._native_tools = True
                return response
            except _FeatureRejectedError as exc:
                if self._forced:
                    raise LLMConfigurationError(f"{self.model} does not accept tools here. {exc}") from exc
                self._native_tools = False
        return await self._emulate_tools(request, tools)

    async def _emulate_tools(self, request: LLMRequest, tools: list[ToolSchema]) -> LLMResponse:
        listing = json.dumps(
            [
                {"name": t.name, "description": t.description, "parameters": inline_refs(t.parameters)}
                for t in tools
            ]
        )
        suffix = (
            f"\n\nYou can use these tools:\n{listing}\n\nReply with one JSON object and nothing else. To use tools: "
            '{"tool_calls": [{"name": "...", "arguments": {...}}]}. When you have enough information: {"text": "..."}.'
        )
        response = await self._post(request, self._messages(request, native=False, suffix=suffix))
        try:
            parsed = _EmulatedReply.model_validate(extract_json(response.text))
        except (InvalidOutputError, ValidationError):
            return response  # plain prose is a final answer
        response.text = parsed.text
        response.tool_calls = [ToolCall(uuid.uuid4().hex, c.name, c.arguments) for c in parsed.tool_calls]
        return response

    async def health_check(self) -> HealthStatus:
        started = time.monotonic()
        try:
            reply = await self._http.get("/models")
            reply.raise_for_status()
            known = {m["id"] for m in reply.json().get("data", [])}
        except httpx.HTTPStatusError as exc:
            return HealthStatus(False, f"NVIDIA error {exc.response.status_code}")
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            return HealthStatus(False, f"Cannot reach NVIDIA: {type(exc).__name__}")
        latency = int((time.monotonic() - started) * 1000)
        if self.model not in known:
            return HealthStatus(False, f"{self.model} is not in the API catalog for this key", latency)
        return HealthStatus(
            True, f"{self.model} is listed. The key itself is only checked by a real request", latency
        )

    def get_model_info(self) -> ModelInfo:
        how = {None: "not probed yet", True: "native", False: "emulated through JSON replies"}
        notes = f"Tool calling: {how[self._native_tools]}. Structured output: {how[self._native_schema]}."
        return ModelInfo(self.name, self.model, False, None, True, True, False, notes)

    async def aclose(self) -> None:
        await self._http.aclose()
