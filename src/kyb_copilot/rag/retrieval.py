"""Hybrid retrieval: vector + keyword search, fused with RRF, then reranked.

Why both: on Tesco's report, vector search understood "Is the company making money?"
(profit, cash flow) where keyword search returned the cover page, while keyword search
found the exact "Going concern" note and "Dividend per share" table that vector search
ranked low. Reciprocal Rank Fusion merges the two lists using ranks only, so their
incomparable scores (cosine similarity vs ts_rank) never need calibrating.
"""

import datetime as dt
import time
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Protocol

from psycopg_pool import AsyncConnectionPool

from kyb_copilot.rag.embeddings import Embedder
from kyb_copilot.rag.reranking import Reranker

RRF_K = 60  # standard constant: dampens the advantage of the very top ranks


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: int
    document_id: int
    made_up_date: dt.date | None
    page_start: int | None
    page_end: int | None
    section: str | None
    content: str
    rrf_score: float
    rerank_score: float | None = None


@dataclass
class RetrievalResult:
    chunks: list[RetrievedChunk]
    vector_ids: list[int] = field(default_factory=list)
    keyword_ids: list[int] = field(default_factory=list)
    timings_ms: dict[str, int] = field(default_factory=dict)
    candidates: list[RetrievedChunk] = field(default_factory=list)  # all reranked, best first


class Retriever(Protocol):
    async def retrieve(
        self, company_number: str, query: str, top_k: int = 6
    ) -> RetrievalResult: ...


def reciprocal_rank_fusion(*rankings: Sequence[int], k: int = RRF_K) -> dict[int, float]:
    """score(d) = sum over rankings of 1 / (k + rank of d), ranks starting at 1."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return scores


class HybridRetriever:
    def __init__(
        self,
        pool: AsyncConnectionPool,
        embedder: Embedder,
        reranker: Reranker | None,
        candidates: int = 30,
    ) -> None:
        self._pool = pool
        self._embedder = embedder
        self._reranker = reranker
        self._candidates = candidates

    async def _vector_ids(self, company_number: str, query: str) -> list[int]:
        vec = await self._embedder.embed_query(query)
        async with self._pool.connection() as conn, conn.transaction():
            # HNSW filters AFTER finding neighbours; without iterative scans a company
            # filter can silently return fewer than LIMIT rows once many companies exist.
            await conn.execute("SET LOCAL hnsw.iterative_scan = strict_order")
            cur = await conn.execute(
                "SELECT id FROM chunks WHERE company_number = %s"
                " ORDER BY embedding <=> %s LIMIT %s",
                (company_number, vec, self._candidates),
            )
            return [row[0] for row in await cur.fetchall()]

    async def _keyword_ids(self, company_number: str, query: str) -> list[int]:
        # plainto_tsquery stems words and drops stopwords, but ANDs every term, so
        # "Is the company a going concern?" would need all words in one chunk.
        # Turning & into | matches ANY term; ts_rank_cd still ranks chunks with more
        # (and closer) terms first.
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                """
                WITH q AS (
                    SELECT to_tsquery('english',
                        replace(plainto_tsquery('english', %(q)s)::text, ' & ', ' | ')) AS q
                )
                SELECT c.id FROM chunks c, q
                WHERE c.company_number = %(c)s AND c.tsv @@ q.q
                ORDER BY ts_rank_cd(c.tsv, q.q) DESC LIMIT %(k)s
                """,
                {"q": query, "c": company_number, "k": self._candidates},
            )
            return [row[0] for row in await cur.fetchall()]

    async def _load(self, ids: list[int], scores: dict[int, float]) -> list[RetrievedChunk]:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT c.id, c.document_id, d.made_up_date, c.page_start, c.page_end,"
                " c.section, c.content FROM chunks c JOIN documents d ON d.id = c.document_id"
                " WHERE c.id = ANY(%s)",
                (ids,),
            )
            rows = {r[0]: r for r in await cur.fetchall()}
        return [
            RetrievedChunk(
                chunk_id=r[0],
                document_id=r[1],
                made_up_date=r[2],
                page_start=r[3],
                page_end=r[4],
                section=r[5],
                content=r[6],
                rrf_score=scores[r[0]],
            )  # fmt: skip
            for r in (rows[i] for i in ids if i in rows)
        ]

    async def retrieve(self, company_number: str, query: str, top_k: int = 6) -> RetrievalResult:
        timings: dict[str, int] = {}
        t0 = time.perf_counter()
        vector_ids = await self._vector_ids(company_number, query)
        t1 = time.perf_counter()
        keyword_ids = await self._keyword_ids(company_number, query)
        t2 = time.perf_counter()
        timings["vector_ms"] = int((t1 - t0) * 1000)
        timings["keyword_ms"] = int((t2 - t1) * 1000)

        fused = reciprocal_rank_fusion(vector_ids, keyword_ids)
        ordered = sorted(fused, key=lambda i: fused[i], reverse=True)[: self._candidates]
        chunks = await self._load(ordered, fused)

        if self._reranker is not None and chunks:
            t3 = time.perf_counter()
            passages = [f"{c.section or ''}\n{c.content}" for c in chunks]
            scores = await self._reranker.score(query, passages)
            chunks = [replace(c, rerank_score=s) for c, s in zip(chunks, scores, strict=True)]
            chunks.sort(key=lambda c: c.rerank_score or 0.0, reverse=True)
            timings["rerank_ms"] = int((time.perf_counter() - t3) * 1000)

        return RetrievalResult(chunks[:top_k], vector_ids, keyword_ids, timings, chunks)
