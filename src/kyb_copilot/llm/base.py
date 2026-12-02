"""Provider-neutral LLM interface.

The rest of the app depends only on this Protocol, so the provider can be swapped
(and two providers compared in the eval harness) without touching business logic.
"""

from dataclasses import dataclass
from typing import Protocol


class LLMError(Exception):
    """The LLM call failed."""


class LLMRefusalError(LLMError):
    """The model declined the request."""


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    request_id: str | None = None


class LLMProvider(Protocol):
    async def complete(self, *, system: str, user: str, max_tokens: int = 16000) -> LLMResponse: ...
