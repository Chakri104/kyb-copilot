"""Cross-encoder reranking.

Unlike an embedding model, a cross-encoder reads the question and a passage together,
so it judges relevance far better; it is too slow to run on every chunk, so it only
re-scores the few dozen candidates that search already found. In our first test it was
the only model that matched "Is the company making money?" to a profit sentence.
"""

import asyncio
import time
from pathlib import Path
from typing import Protocol


class Reranker(Protocol):
    model_name: str

    async def score(self, query: str, passages: list[str]) -> list[float]: ...


class FastEmbedReranker:
    def __init__(
        self, model_name: str = "jinaai/jina-reranker-v1-turbo-en", cache_dir: Path | None = None
    ) -> None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.model_name = model_name
        self._model = TextCrossEncoder(model_name, cache_dir=str(cache_dir) if cache_dir else None)
        # One rerank at a time. ONNX Runtime already spreads a single call over every CPU
        # core; parallel calls just fight over them. Measured: the agent's 6 parallel
        # searches each took >60s together, against a few seconds each when queued.
        self._lock = asyncio.Lock()

    async def score(self, query: str, passages: list[str]) -> list[float]:
        if not passages:
            return []

        def run() -> list[float]:
            return [float(s) for s in self._model.rerank(query, passages)]

        from kyb_copilot.telemetry import tracer

        with tracer.start_as_current_span(
            "kyb.rerank", attributes={"kyb.rerank.passages": len(passages)}
        ) as span:
            t0 = time.perf_counter()
            async with self._lock:
                t1 = time.perf_counter()
                scores = await asyncio.to_thread(run)  # CPU-bound
            # Queueing vs work: in a trace, a long wait means searches are contending.
            span.set_attributes(
                {
                    "kyb.rerank.wait_ms": int((t1 - t0) * 1000),
                    "kyb.rerank.compute_ms": int((time.perf_counter() - t1) * 1000),
                }
            )
            return scores
