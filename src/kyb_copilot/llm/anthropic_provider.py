"""Claude implementation of LLMProvider, using the official Anthropic SDK."""

import time
from typing import Literal

import anthropic
from anthropic.types.beta import BetaMessageParam

from kyb_copilot.llm.base import LLMError, LLMRefusalError, LLMResponse

Effort = Literal["low", "medium", "high", "xhigh", "max"]


class AnthropicProvider:
    def __init__(
        self,
        model: str = "claude-opus-5-5",
        effort: Effort = "medium",
        api_key: str | None = None,
        client: anthropic.AsyncAnthropic | None = None,
    ) -> None:
        self._model = model
        self._effort = effort
        # With api_key=None the SDK resolves credentials itself (env var or `ant auth` profile).
        self._client = client or anthropic.AsyncAnthropic(api_key=api_key)

    async def complete(self, *, system: str, user: str, max_tokens: int = 16000) -> LLMResponse:
        messages: list[BetaMessageParam] = [{"role": "user", "content": user}]
        start = time.perf_counter()
        try:
            # Server-side fallback: if the model declines on a safety classifier,
            # the API re-runs the request on a suitable fallback model in the same call.
            response = await self._client.beta.messages.create(
                model=self._model,
                max_tokens=max_tokens,
                system=system,
                messages=messages,
                output_config={"effort": self._effort},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.RateLimitError as exc:
            raise LLMError("LLM rate limit reached; retry later") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"LLM API error {exc.status_code}: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError("Could not reach the LLM API") from exc

        if response.stop_reason == "refusal":
            raise LLMRefusalError("The model declined this request")

        text = "".join(block.text for block in response.content if block.type == "text")
        return LLMResponse(
            text=text,
            model=response.model,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            latency_ms=int((time.perf_counter() - start) * 1000),
            request_id=response._request_id,
            stop_reason=response.stop_reason,
        )
