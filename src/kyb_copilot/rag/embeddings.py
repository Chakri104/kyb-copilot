"""Embedding models behind a small interface, so they can be swapped and compared.

Default: BAAI/bge-small-en-v1.5 running locally via fastembed (ONNX, CPU). Local means
filing text never leaves the machine: a data-residency point that matters to banks.
"""

import asyncio
from pathlib import Path
from typing import Protocol

import numpy as np
from tokenizers import Tokenizer

MAX_INPUT_TOKENS = 512  # bge-small; longer inputs are silently truncated


class Embedder(Protocol):
    model_name: str
    dim: int

    def count_tokens(self, text: str) -> int: ...

    async def embed_documents(self, texts: list[str]) -> list[np.ndarray]: ...

    async def embed_query(self, text: str) -> np.ndarray: ...


class FastEmbedEmbedder:
    def __init__(
        self,
        model_name: str = "BAAI/bge-small-en-v1.5",
        cache_dir: Path | None = None,
        batch_size: int = 32,
    ) -> None:
        from fastembed import TextEmbedding  # heavy import; only when actually used

        self.model_name = model_name
        self._batch_size = batch_size
        self._model = TextEmbedding(model_name, cache_dir=str(cache_dir) if cache_dir else None)
        self.dim = len(next(iter(self._model.query_embed("dimension probe"))))
        # A separate tokenizer copy for counting: disabling truncation on the model's own
        # tokenizer would make over-long inputs crash the model instead of being cut.
        self._counter = Tokenizer.from_str(self._model.model.tokenizer.to_str())  # type: ignore[attr-defined]
        self._counter.no_truncation()
        self._counter.no_padding()

    def count_tokens(self, text: str) -> int:
        return len(self._counter.encode(text, add_special_tokens=False).ids)

    async def embed_documents(self, texts: list[str]) -> list[np.ndarray]:
        def run() -> list[np.ndarray]:
            return list(self._model.passage_embed(texts, batch_size=self._batch_size))

        return await asyncio.to_thread(run)  # CPU-bound: keep the event loop free

    async def embed_query(self, text: str) -> np.ndarray:
        def run() -> np.ndarray:
            return next(iter(self._model.query_embed(text)))

        return await asyncio.to_thread(run)
