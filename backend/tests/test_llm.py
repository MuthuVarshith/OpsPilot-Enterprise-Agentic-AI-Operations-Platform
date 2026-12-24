"""Provider adapters and the router. HTTP is replaced at the transport, so requests and replies are the real wire format.

These tests show that the adapters follow the documented formats. They do not show that a live endpoint accepts them.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from app.llm.configuration.factory import create_router
from app.llm.interfaces.parsing import extract_json, parse_model
from app.llm.interfaces.types import (
    InvalidOutputError,
    LLMConfigurationError,
    LLMRequest,
    LLMUnavailableError,
    Message,
    RateLimitError,
    ToolCall,
    ToolSchema,
    TransientLLMError,
)
from app.llm.providers.gemini import GeminiProvider
from app.llm.providers.mock import MockProvider
from app.llm.providers.nvidia import NvidiaProvider
from app.llm.router import CallRecord, LLMRouter
from tests.conftest import make_settings


class Nested(BaseModel):
    level: str


class Answer(BaseModel):
    value: int = Field(ge=0)
    nested: Nested


GOOD = {"value": 3, "nested": {"level": "high"}}
TOOL = ToolSchema("lookup", "Look something up", {"type": "object", "properties": {"q": {"type": "string"}}})
CONVERSATION = [
    Message("user", "start"),
    Message("assistant", "", [ToolCall("a", "lookup", {"q": "x"}), ToolCall("b", "lookup", {"q": "y"})]),
    Message("tool", "one", tool_call_id="a", tool_name="lookup"),
    Message("tool", "two", tool_call_id="b", tool_name="lookup"),
]


def ask(*messages: Message) -> LLMRequest:
    return LLMRequest("test", "You are a test", list(messages) or [Message("user", "hi")])


class Server:
    """Answers with the queued replies and keeps the requests."""

    def __init__(self, *replies: tuple[int, Any] | tuple[int, Any, dict[str, str]]) -> None:
        self.replies, self.requests = list(replies), []
        self.headers: list[httpx.Headers] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content) if request.content else {})
        self.headers.append(request.headers)
        status, body, *headers = self.replies.pop(0)
        return httpx.Response(status, json=body, headers=headers[0] if headers else None)


# -- Gemini --------------------------------------------------------------------------------------------------------


def gemini(server: Server, **changes: Any) -> GeminiProvider:
    settings = make_settings(gemini_api_key="test-key", **changes)
    options = types.HttpOptions(
        httpx_async_client=httpx.AsyncClient(transport=httpx.MockTransport(server)),
        retry_options=types.HttpRetryOptions(attempts=1),
    )
    return GeminiProvider(settings, genai.Client(api_key="test-key", http_options=options))


def gemini_reply(*parts: dict[str, Any]) -> dict[str, Any]:
    return {
        "candidates": [{"content": {"role": "model", "parts": list(parts)}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 5, "thoughtsTokenCount": 7},
    }


async def test_gemini_structured_output():
    server = Server((200, gemini_reply({"text": "thinking", "thought": True}, {"text": json.dumps(GOOD)})))
    result = await gemini(server).generate_structured(ask(), Answer)
    assert result.data.nested.level == "high"
    assert (result.response.usage.input_tokens, result.response.usage.output_tokens) == (11, 12)
    config = server.requests[0]["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    assert "$ref" not in json.dumps(config["responseJsonSchema"])
    assert "LOW" in config["thinkingConfig"].values()


async def test_gemini_tool_calls_keep_thought_signatures():
    call = {"functionCall": {"name": "lookup", "args": {"q": "x"}}, "thoughtSignature": "c2lnbmF0dXJl"}
    server = Server((200, gemini_reply(call)), (200, gemini_reply({"text": "done"})))
    provider = gemini(server)
    first = await provider.generate_with_tools(ask(), [TOOL])
    assert (first.tool_calls[0].name, first.tool_calls[0].arguments) == ("lookup", {"q": "x"})
    history = [
        Message("user", "hi"),
        first.as_message(),
        Message("tool", "result", tool_call_id="1", tool_name="lookup"),
    ]
    await provider.generate_with_tools(ask(*history), [TOOL])
    contents = server.requests[1]["contents"]
    assert contents[1]["parts"][0]["thoughtSignature"] == "c2lnbmF0dXJl"
    assert contents[2]["parts"][0]["functionResponse"]["response"] == {"result": "result"}


async def test_gemini_accepts_history_from_another_provider_and_groups_parallel_results():
    server = Server((200, gemini_reply({"text": "ok"})))
    await gemini(server).generate_with_tools(ask(*CONVERSATION), [TOOL])
    contents = server.requests[0]["contents"]
    assert len(contents) == 3
    assert "thoughtSignature" in contents[1]["parts"][0]
    assert [p["functionResponse"]["id"] for p in contents[2]["parts"]] == ["a", "b"]


async def test_gemini_errors_are_told_apart():
    def quota(name: str) -> dict[str, Any]:
        return {
            "error": {
                "code": 429,
                "status": "RESOURCE_EXHAUSTED",
                "message": "Quota",
                "details": [
                    {"violations": [{"quotaId": name}]},
                    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "17s"},
                ],
            }
        }

    server = Server(
        (429, quota("GenerateRequestsPerMinute")),
        (429, quota("GenerateRequestsPerDayPerProject")),
        (503, {"error": {"code": 503, "message": "busy"}}),
        (400, {"error": {"code": 400, "message": "API key not valid"}}),
        (200, {"candidates": [{"finishReason": "SAFETY"}]}),
    )
    provider = gemini(server)
    with pytest.raises(RateLimitError) as minute:
        await provider.generate(ask())
    assert (minute.value.retry_after, minute.value.exhausted) == (17, False)
    with pytest.raises(RateLimitError) as day:
        await provider.generate(ask())
    assert day.value.exhausted
    with pytest.raises(TransientLLMError):
        await provider.generate(ask())
    with pytest.raises(LLMConfigurationError, match="not valid"):
        await provider.generate(ask())
    with pytest.raises(InvalidOutputError):
        await provider.generate(ask())


def test_only_models_with_a_free_tier_are_used():
    with pytest.raises(LLMConfigurationError, match="free tier"):
        GeminiProvider(make_settings(gemini_api_key="k", gemini_model="gemini-3.1-pro-preview"))
    GeminiProvider(
        make_settings(gemini_api_key="k", gemini_model="gemini-3.1-pro-preview", llm_free_models_only=False)
    )


# -- NVIDIA --------------------------------------------------------------------------------------------------------


def nvidia(server: Server, **changes: Any) -> NvidiaProvider:
    return NvidiaProvider(make_settings(nvidia_api_key="nvapi-test", **changes), httpx.MockTransport(server))


def chat(content: str | None, calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    message = {"role": "assistant", "content": content, "tool_calls": calls}
    return {"choices": [{"message": message}], "usage": {"prompt_tokens": 9, "completion_tokens": 4}}


async def test_nvidia_native_tools():
    calls = [{"id": "c1", "type": "function", "function": {"name": "lookup", "arguments": '{"q": "x"}'}}]
    server = Server((200, chat(None, calls)))
    reply = await nvidia(server).generate_with_tools(ask(*CONVERSATION), [TOOL])
    assert (reply.tool_calls[0].id, reply.tool_calls[0].arguments) == ("c1", {"q": "x"})
    sent = server.requests[0]
    assert sent["tools"][0]["function"]["name"] == "lookup"
    assert [m["role"] for m in sent["messages"]] == ["system", "user", "assistant", "tool", "tool"]
    assert server.headers[0]["authorization"] == "Bearer nvapi-test"


async def test_nvidia_falls_back_to_prompted_tools_and_remembers():
    server = Server(
        (422, {"detail": "Extra inputs are not permitted: tools"}),
        (
            200,
            chat('<think>hmm {"a": 1}</think>{"tool_calls": [{"name": "lookup", "arguments": {"q": "z"}}]}'),
        ),
        (200, chat('{"text": "All clear"}')),
    )
    provider = nvidia(server)
    first = await provider.generate_with_tools(ask(), [TOOL])
    assert first.tool_calls[0].arguments == {"q": "z"}
    second = await provider.generate_with_tools(ask(*CONVERSATION), [TOOL])
    assert (second.text, second.tool_calls) == ("All clear", [])
    assert all("tools" not in r for r in server.requests[1:])
    assert {m["role"] for m in server.requests[2]["messages"]} <= {"system", "user", "assistant"}
    assert "emulated" in provider.get_model_info().notes


async def test_nvidia_structured_output_with_and_without_schema_support():
    server = Server(
        (400, {"detail": "response_format is not supported"}),
        (200, chat(f"Sure:\n```json\n{json.dumps(GOOD)}\n```")),
        (200, chat(json.dumps(GOOD))),
    )
    provider = nvidia(server)
    assert (await provider.generate_structured(ask(), Answer)).data.value == 3
    assert (await provider.generate_structured(ask(), Answer)).data.value == 3
    assert ["response_format" in r for r in server.requests] == [True, False, False]


async def test_nvidia_errors_are_told_apart():
    server = Server((429, {}, {"retry-after": "12"}), (402, {"detail": "credits"}), (504, {}), (401, {}))
    provider = nvidia(server)
    with pytest.raises(RateLimitError) as limited:
        await provider.generate(ask())
    assert (limited.value.retry_after, limited.value.exhausted) == (12, False)
    with pytest.raises(RateLimitError) as credits:
        await provider.generate(ask())
    assert credits.value.exhausted
    with pytest.raises(TransientLLMError):
        await provider.generate(ask())
    with pytest.raises(LLMConfigurationError):
        await provider.generate(ask())


# -- router --------------------------------------------------------------------------------------------------------


class Flaky(MockProvider):
    def __init__(self, name: str, *outcomes: Exception | None) -> None:
        self.name, self.outcomes, self.calls = name, list(outcomes), []

    async def generate(self, request):
        self.calls.append(request)
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if outcome:
            raise outcome
        return await super().generate(request)


def router_with(
    primary: Flaky, fallback: Flaky | None = None, **options: Any
) -> tuple[LLMRouter, list[float], list[CallRecord]]:
    slept: list[float] = []
    records: list[CallRecord] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    async def record(r: CallRecord) -> None:
        records.append(r)

    return LLMRouter(primary, fallback, sleep=sleep, recorder=record, **options), slept, records


async def test_backoff_grows_has_jitter_and_respects_the_provider():
    busy = TransientLLMError("busy")
    router, slept, records = router_with(Flaky("a", busy, busy, RateLimitError("wait", 30)), backoff_base=2)
    await router.generate(ask())
    assert 2 <= slept[0] <= 2.5 and 4 <= slept[1] <= 5 and 30 <= slept[2] <= 37.5
    assert (records[0].retries, records[0].ok) == (3, True)


async def test_retries_are_bounded():
    primary = Flaky("a", *[TransientLLMError("busy")] * 10)
    router, slept, _ = router_with(primary, max_retries=2)
    with pytest.raises(LLMUnavailableError, match="busy"):
        await router.generate(ask())
    assert (len(primary.calls), len(slept)) == (3, 2)


async def test_exhausted_quota_uses_the_configured_fallback_without_waiting():
    primary, fallback = Flaky("a", RateLimitError("daily", exhausted=True)), Flaky("b")
    router, slept, records = router_with(primary, fallback)
    await router.generate(ask())
    await router.generate(ask())
    assert (len(primary.calls), len(fallback.calls), slept) == (
        1,
        2,
        [],
    )  # the second call skips the exhausted provider
    assert [(r.provider, r.is_fallback, r.ok) for r in records] == [
        ("a", False, False),
        ("b", True, True),
        ("b", True, True),
    ]


async def test_without_fallback_the_limit_is_reported():
    router, _, _ = router_with(Flaky("a", RateLimitError("daily limit reached", exhausted=True)))
    with pytest.raises(LLMUnavailableError, match="daily limit reached"):
        await router.generate(ask())
    with pytest.raises(LLMUnavailableError, match="out of quota"):
        await router.generate(ask())


async def test_invalid_output_gets_one_repair_attempt():
    primary = Flaky("a", InvalidOutputError("value: too small"))
    router, _, _ = router_with(primary)
    await router.generate(ask())
    assert "value: too small" in primary.calls[1].messages[-1].content
    router, _, _ = router_with(Flaky("a", InvalidOutputError("x"), InvalidOutputError("y")))
    with pytest.raises(LLMUnavailableError):
        await router.generate(ask())


def test_start_up_without_a_key():
    router = create_router(make_settings(llm_provider="gemini"))
    assert router.primary.get_model_info().mocked
    assert "GEMINI_API_KEY" in (router.notice or "")
    with pytest.raises(LLMConfigurationError):
        create_router(make_settings(llm_provider="gemini", demo_mode=False))


def test_provider_is_chosen_by_configuration_only():
    router = create_router(
        make_settings(
            llm_provider="nvidia", nvidia_api_key="k", llm_fallback_provider="gemini", gemini_api_key="g"
        )
    )
    assert [p.name for p in router.providers] == ["nvidia", "gemini"]


def test_json_is_found_in_messy_replies():
    assert extract_json("Here {not json} is [1, 2] it") == [1, 2]
    with pytest.raises(InvalidOutputError):
        extract_json("nothing")
    with pytest.raises(InvalidOutputError, match="value"):
        parse_model('{"value": -1, "nested": {"level": "x"}}', Answer)
