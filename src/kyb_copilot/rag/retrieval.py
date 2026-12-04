"""Hybrid retrieval: vector + keyword search, fused with RRF, then reranked.

Why both: on Tesco's report, vector search understood "Is the company making money?"
(profit, cash flow) where keyword search returned the cover page, while keyword search
found the exact "Going concern" note and "Dividend per share" table that vector search
ranked low. Reciprocal Rank Fusion merges the two lists using ranks only, so their
incomparable scores (cosine similarity vs ts_rank) never need calibrating.

Recency: each annual report repeats the same sections, so three years of near-identical
"Dividends" or "Principal risks" chunks compete for the same slots and older years can
crowd out the latest. Unless the question names a period, the latest filing is searched
as well and its lists join the fusion ("boost"), or replace the all-years lists
("latest_only"). The latest report still carries prior-year comparatives.
"""

import datetime as dt
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Literal, Protocol

from psycopg_pool import AsyncConnectionPool

from kyb_copilot.rag.embeddings import Embedder
from kyb_copilot.rag.reranking import Reranker
from kyb_copilot.telemetry import tracer

RRF_K = 60  # standard constant: dampens the advantage of the very top ranks

Recency = Literal["none", "boost", "latest_only"]

# A question "names a period" if it mentions a year, a period like 2024/25, or asks for
# a comparison or history; then every filing is searched on equal terms.
_PERIOD = re.compile(
    r"\b(19|20)\d{2}\b|\b\d{2}/\d{2}\b|\bprior year|\bprevious (financial )?year|\bcompar"
    r"|\bversus\b|\bvs\b|\bchange|\btrend|\bbetween\b|\bhistor|\bback in\b|\bearlier\b"
    r"|\bover the (last|past) (\w+ )?years\b|\bgrow",
    re.IGNORECASE,
)


def names_period(question: str) -> bool:
    return bool(_PERIOD.search(question))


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
    latest_document_id: int | None = None  # set when the recency lists were used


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
        recency: Recency = "none",
    ) -> None:
        self._pool = pool
        self._embedder = embedder
        self._reranker = reranker
        self._candidates = candidates
        self._recency = recency

    @property
    def embedder(self) -> Embedder:
        """The query embedder, reused to index documents fetched on demand."""
        return self._embedder

    async def _vector_ids(
        self, company_number: str, vec: object, document_id: int | None = None
    ) -> list[int]:
        doc_filter = " AND document_id = %(d)s" if document_id is not None else ""
        async with self._pool.connection() as conn, conn.transaction():
            # HNSW filters AFTER finding neighbours; without iterative scans a company
            # filter can silently return fewer than LIMIT rows once many companies exist.
            await conn.execute("SET LOCAL hnsw.iterative_scan = strict_order")
            cur = await conn.execute(
                f"SELECT id FROM chunks WHERE company_number = %(c)s{doc_filter}"
                " ORDER BY embedding <=> %(v)s, id LIMIT %(k)s",
                {"c": company_number, "d": document_id, "v": vec, "k": self._candidates},
            )
            return [row[0] for row in await cur.fetchall()]

    async def _keyword_ids(
        self, company_number: str, query: str, document_id: int | None = None
    ) -> list[int]:
        # plainto_tsquery stems words and drops stopwords, but ANDs every term, so
        # "Is the company a going concern?" would need all words in one chunk.
        # Turning & into | matches ANY term; ts_rank_cd still ranks chunks with more
        # (and closer) terms first. Ties are common, so id breaks them: without it the
        # same question could return different chunks from run to run.
        doc_filter = " AND c.document_id = %(d)s" if document_id is not None else ""
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                f"""
                WITH q AS (
                    SELECT to_tsquery('english',
                        replace(plainto_tsquery('english', %(q)s)::text, ' & ', ' | ')) AS q
                )
                SELECT c.id FROM chunks c, q
                WHERE c.company_number = %(c)s AND c.tsv @@ q.q{doc_filter}
                ORDER BY ts_rank_cd(c.tsv, q.q) DESC, c.id LIMIT %(k)s
                """,
                {"q": query, "c": company_number, "d": document_id, "k": self._candidates},
            )
            return [row[0] for row in await cur.fetchall()]

    async def _latest_document(self, company_number: str) -> int | None:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT id FROM documents WHERE company_number = %s AND indexed_at IS NOT NULL"
                " ORDER BY made_up_date DESC NULLS LAST, id DESC LIMIT 1",
                (company_number,),
            )
            row = await cur.fetchone()
            return row[0] if row else None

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
            )
            for r in (rows[i] for i in ids if i in rows)
        ]

    async def retrieve(self, company_number: str, query: str, top_k: int = 6) -> RetrievalResult:
        with tracer.start_as_current_span(
            "kyb.retrieve", attributes={"kyb.recency": self._recency, "kyb.top_k": top_k}
        ) as span:
            result = await self._retrieve(company_number, query, top_k)
            span.set_attributes({f"kyb.retrieve.{k}": v for k, v in result.timings_ms.items()})
            span.set_attribute("kyb.retrieve.latest_only", result.latest_document_id is not None)
            return result

    async def _retrieve(self, company_number: str, query: str, top_k: int) -> RetrievalResult:
        timings: dict[str, int] = {}
        t0 = time.perf_counter()
        vec = await self._embedder.embed_query(query)
        vector_ids = await self._vector_ids(company_number, vec)
        t1 = time.perf_counter()
        keyword_ids = await self._keyword_ids(company_number, query)
        t2 = time.perf_counter()
        rankings: list[list[int]] = [vector_ids, keyword_ids]

        latest = None
        if self._recency != "none" and not names_period(query):
            latest = await self._latest_document(company_number)
            if latest is not None:
                latest_lists = [
                    await self._vector_ids(company_number, vec, latest),
                    await self._keyword_ids(company_number, query, latest),
                ]
                if self._recency == "latest_only":
                    rankings = latest_lists
                else:
                    rankings += latest_lists
        t3 = time.perf_counter()
        timings["vector_ms"] = int((t1 - t0) * 1000)
        timings["keyword_ms"] = int((t2 - t1) * 1000)
        timings["recency_ms"] = int((t3 - t2) * 1000)

        fused = reciprocal_rank_fusion(*rankings)
        # Ties broken by id so the candidate list is reproducible.
        ordered = sorted(fused, key=lambda i: (-fused[i], i))[: self._candidates]
        chunks = await self._load(ordered, fused)

        if self._reranker is not None and chunks:
            t4 = time.perf_counter()
            passages = [f"{c.section or ''}\n{c.content}" for c in chunks]
            scores = await self._reranker.score(query, passages)
            chunks = [replace(c, rerank_score=s) for c, s in zip(chunks, scores, strict=True)]
            chunks.sort(key=lambda c: (-(c.rerank_score or 0.0), c.chunk_id))
            timings["rerank_ms"] = int((time.perf_counter() - t4) * 1000)

        return RetrievalResult(
            chunks[:top_k], vector_ids, keyword_ids, timings, chunks, latest_document_id=latest
        )
