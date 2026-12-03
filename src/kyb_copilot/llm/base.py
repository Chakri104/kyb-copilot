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


class LLMRateLimitError(LLMError):
    """Rate limit still exceeded after the SDK's own retries."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    request_id: str | None = None
    stop_reason: str | None = None  # "max_tokens" means the answer was cut off


class LLMProvider(Protocol):
    async def complete(self, *, system: str, user: str, max_tokens: int = 16000) -> LLMResponse: ...


@dataclass(frozen=True)
class Transcription:
    text: str
    model: str
    input_tokens: int
    output_tokens: int


class PageTranscriber(Protocol):
    """Reads one scanned page image and returns its text as Markdown (OCR)."""

    async def transcribe(self, png: bytes) -> Transcription: ...
