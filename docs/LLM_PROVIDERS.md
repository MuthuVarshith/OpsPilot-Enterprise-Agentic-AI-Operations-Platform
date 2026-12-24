# LLM providers

`LLM_PROVIDER` is `mock`, `gemini` or `nvidia`. Nothing switches to another provider unless you name it in `LLM_FALLBACK_PROVIDER`.

## Mock

The default. Deterministic rules that read the same tool results a model would get, and go through the same checks. It has no knowledge of which scenario is active. Its text starts with `[mock]` and the interface marks it **Mock AI**.

## Gemini

```
LLM_PROVIDER=gemini
GEMINI_API_KEY=your key
```

Get a key at https://aistudio.google.com/apikey, in a project without billing. Then restart, open **Settings** as admin and press **Check the connection**.

The default model is `gemini-3.5-flash-lite`. The demo in the README was recorded with it. On 24 December 2026 the larger `gemini-3.8-flash` and `gemini-3.6-flash` were often overloaded on a free key. The default has a free tier according to [Google's price list](https://aistudio.google.com/docs/pricing). Google may use free-tier content to improve its products, so do not send confidential data. Only models in `GEMINI_FREE_MODELS` are accepted while `LLM_FREE_MODELS_ONLY=true`. OpsPilot cannot see whether billing is on for your project, so keep it off to be sure that nothing is charged.

## NVIDIA

```
LLM_PROVIDER=nvidia
NVIDIA_API_KEY=your key
```

Get a key at https://build.nvidia.com. The hosted endpoints run under trial terms, so read those first. The default is `nvidia/nemotron-3-super-120b-a12b`. The published request schema of the hosted endpoint does not list tool calls or structured output, so OpsPilot tries them once and otherwise asks for JSON in the prompt and validates the answer. `NVIDIA_NATIVE_TOOLS=always` or `never` skips the test.

`NVIDIA_BASE_URL` can also point to a NIM container of your own.

## Limits and failures

| What happens | What OpsPilot does |
|---|---|
| Rate limit or a temporary error | Waits as long as the provider asks, otherwise exponential backoff with jitter, up to `LLM_MAX_RETRIES` |
| Daily quota used up | Stops calling that provider for ten minutes |
| Provider unusable, fallback set | Uses the fallback. Those answers are marked, and mock answers stay marked as mock |
| Provider unusable, `LLM_FALLBACK_PROVIDER=none` | Pauses the investigation with the reason. **Resume** continues from the last saved step |
| Answer does not fit the schema | Asks once more with the errors, then fails the step |

An investigation makes roughly 15 to 30 calls, so a free tier can run out during one.

## Adding a provider

Implement `LLMProvider` (`backend/app/llm/interfaces/types.py`) and add it to `configuration/factory.py`. Ask before adding one that costs money.
