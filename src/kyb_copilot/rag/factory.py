"""Build the production retriever from settings, so the API, CLI and eval share one setup."""

import asyncio

from psycopg_pool import AsyncConnectionPool

from kyb_copilot.config import Settings
from kyb_copilot.rag.embeddings import FastEmbedEmbedder
from kyb_copilot.rag.reranking import FastEmbedReranker
from kyb_copilot.rag.retrieval import HybridRetriever


async def build_retriever(pool: AsyncConnectionPool, settings: Settings) -> HybridRetriever:
    # Local models load once (a few seconds each), in threads so startup isn't blocked.
    embedder, reranker = await asyncio.gather(
        asyncio.to_thread(FastEmbedEmbedder, settings.embedding_model, settings.model_cache_dir),
        asyncio.to_thread(FastEmbedReranker, settings.reranker_model, settings.model_cache_dir),
    )
    return HybridRetriever(
        pool,
        embedder,
        reranker,
        candidates=settings.retrieval_candidates,
        recency=settings.retrieval_recency,
    )


def retrieval_config(settings: Settings) -> dict[str, object]:
    """What an eval row records, so every score is tied to the setup that produced it."""
    return {
        "embedding_model": settings.embedding_model,
        "reranker_model": settings.reranker_model,
        "candidates": settings.retrieval_candidates,
        "recency": settings.retrieval_recency,
        "top_k": settings.answer_top_k,
    }
