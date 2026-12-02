import pytest

from kyb_copilot.llm.base import LLMRateLimitError, Transcription
from kyb_copilot.services import parsing


class RateLimitedTranscriber:
    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0

    async def transcribe(self, png: bytes) -> Transcription:
        self.calls += 1
        if self.calls <= self.failures:
            raise LLMRateLimitError("slow down", retry_after=0.0)
        return Transcription("ok", "fake", 1, 1)


async def test_waits_out_rate_limit_then_succeeds() -> None:
    t = RateLimitedTranscriber(failures=2)
    result = await parsing._transcribe_with_backoff(t, b"png")
    assert result.text == "ok"
    assert t.calls == 3


async def test_gives_up_after_max_attempts() -> None:
    t = RateLimitedTranscriber(failures=99)
    with pytest.raises(LLMRateLimitError):
        await parsing._transcribe_with_backoff(t, b"png")
    assert t.calls == parsing.RATE_LIMIT_ATTEMPTS


async def test_uses_default_wait_when_api_gives_none(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr(parsing.asyncio, "sleep", fake_sleep)

    class NoHint(RateLimitedTranscriber):
        async def transcribe(self, png: bytes) -> Transcription:
            self.calls += 1
            if self.calls == 1:
                raise LLMRateLimitError("slow down", retry_after=None)
            return Transcription("ok", "fake", 1, 1)

    await parsing._transcribe_with_backoff(NoHint(failures=1), b"png")
    assert waits == [parsing.RATE_LIMIT_DEFAULT_WAIT_S]
