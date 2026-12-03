"""Hybrid retrieval against real Postgres, with a fake embedder and reranker."""

import pytest

from kyb_copilot.db import create_pool, migrate
from kyb_copilot.rag.retrieval import HybridRetriever
from kyb_copilot.services.indexing import index_document
from tests.integration.test_indexing import FakeEmbedder

pytestmark = pytest.mark.integration


class KeywordReranker:
    """Scores passages by how many query words they contain: deterministic and checkable."""

    model_name = "fake-reranker"

    async def score(self, query: str, passages: list[str]) -> list[float]:
        words = {w.strip("?").lower() for w in query.split() if len(w) > 3}
        return [float(sum(w in p.lower() for w in words)) for p in passages]


async def add_company(pool, company: str, pages: list[str]) -> None:  # type: ignore[no-untyped-def]
    async with pool.connection() as conn:
        cur = await conn.execute(
            "INSERT INTO documents (company_number, ch_document_id, source_format, content_sha256,"
            " content_type, byte_size, storage_path, made_up_date, parsed_at)"
            " VALUES (%s, %s, 'pdf', 'x', 'application/pdf', 1, 'p', '2026-02-28', now())"
            " RETURNING id",
            (company, f"doc-{company}"),
        )
        (doc_id,) = await cur.fetchone()
        for n, text in enumerate(pages, start=1):
            await conn.execute(
                "INSERT INTO document_pages (document_id, page_number, text, method)"
                " VALUES (%s, %s, %s, 'test')",
                (doc_id, n, text),
            )
    await index_document(pool, FakeEmbedder(), doc_id, company, None)


async def test_hybrid_retrieval_finds_keyword_match_and_respects_company(db_url: str) -> None:
    await migrate(db_url)
    pool = create_pool(db_url)
    await pool.open()
    try:
        # ~120 words per section: above the chunker's 100-token merge threshold, so each
        # section is its own chunk (as in a real report).
        filler = "General commentary about the retail market and customers. " * 15
        gc = "The directors consider the going concern basis appropriate."
        await add_company(pool, "00000001", [
            f"# Strategy\n\n{filler}",
            f"# Going concern\n\n{gc} {filler}",
            f"# Dividends\n\nA final dividend of 9.5p per share is proposed. {filler}",
        ])  # fmt: skip
        await add_company(
            pool,
            "00000002",
            [f"# Going concern\n\nOTHER COMPANY going concern statement. {filler}"],
        )

        retriever = HybridRetriever(pool, FakeEmbedder(), KeywordReranker(), candidates=10)
        result = await retriever.retrieve("00000001", "Is the company a going concern?", top_k=2)

        assert result.chunks[0].section == "Going concern"  # random vectors; keywords + rerank win
        assert all("OTHER COMPANY" not in c.content for c in result.chunks)
        assert len(result.vector_ids) == 3  # all of company 1's chunks, none of company 2's
        assert result.chunks[0].rerank_score is not None
        assert {"vector_ms", "keyword_ms", "rerank_ms"} <= set(result.timings_ms)
    finally:
        await pool.close()


async def test_recency_latest_only_searches_the_newest_filing(db_url: str) -> None:
    await migrate(db_url)
    pool = create_pool(db_url)
    await pool.open()
    try:
        filler = "General commentary about the retail market and customers. " * 15
        for year, ch_id in [("2024-02-29", "old"), ("2026-02-28", "new")]:
            async with pool.connection() as conn:
                cur = await conn.execute(
                    "INSERT INTO documents (company_number, ch_document_id, source_format,"
                    " content_sha256, content_type, byte_size, storage_path, made_up_date,"
                    " parsed_at) VALUES ('00000009', %s, 'pdf', 'x', 'application/pdf', 1, 'p',"
                    " %s, now()) RETURNING id",
                    (ch_id, year),
                )
                (doc_id,) = await cur.fetchone()  # type: ignore[misc]
                await conn.execute(
                    "INSERT INTO document_pages (document_id, page_number, text, method)"
                    " VALUES (%s, 1, %s, 'test')",
                    (doc_id, f"# Dividends\n\nThe {year[:4]} dividend was paid. {filler}"),
                )
            await index_document(pool, FakeEmbedder(), doc_id, "00000009", None)

        latest = HybridRetriever(pool, FakeEmbedder(), None, recency="latest_only")
        r = await latest.retrieve("00000009", "What dividend was paid?")
        assert {str(c.made_up_date) for c in r.chunks} == {"2026-02-28"}
        assert r.latest_document_id is not None
        # A question naming a period searches every filing.
        r2 = await latest.retrieve("00000009", "What dividend was paid in 2024?")
        assert "2024-02-29" in {str(c.made_up_date) for c in r2.chunks}
        assert r2.latest_document_id is None
    finally:
        await pool.close()
