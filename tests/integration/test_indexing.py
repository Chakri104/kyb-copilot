"""Indexing against real Postgres with a fake embedder (no model download in CI)."""

import hashlib

import numpy as np
import pytest
from psycopg_pool import AsyncConnectionPool

from kyb_copilot.db import create_pool, migrate
from kyb_copilot.services.indexing import index_document, pending_for_indexing

pytestmark = pytest.mark.integration


class FakeEmbedder:
    model_name = "fake-embedder"
    dim = 384

    def __init__(self) -> None:
        self.inputs: list[str] = []

    def count_tokens(self, text: str) -> int:
        return len(text.split())

    def _vec(self, text: str) -> np.ndarray:
        seed = int(hashlib.sha256(text.encode()).hexdigest()[:8], 16)
        v = np.random.default_rng(seed).normal(size=self.dim)
        return (v / np.linalg.norm(v)).astype(np.float32)

    async def embed_documents(self, texts: list[str]) -> list[np.ndarray]:
        self.inputs.extend(texts)
        return [self._vec(t) for t in texts]

    async def embed_query(self, text: str) -> np.ndarray:
        return self._vec(text)


async def make_parsed_document(pool: AsyncConnectionPool) -> int:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "INSERT INTO documents (company_number, ch_document_id, source_format, content_sha256,"
            " content_type, byte_size, storage_path, made_up_date, parsed_at)"
            " VALUES ('00445790', 'd1', 'pdf', 'x', 'application/pdf', 1, 'p', '2026-02-28', now())"
            " RETURNING id"
        )
        row = await cur.fetchone()
        assert row is not None
        risk = "Competition in grocery retail is intense. " * 20  # ~120 words: a real section
        dividend = "The Board proposes a final dividend of 9.5 pence. " * 15
        pages = [(1, f"# Principal risks\n\n{risk}"), (2, f"# Dividends\n\n{dividend}")]
        for n, text in pages:
            await conn.execute(
                "INSERT INTO document_pages (document_id, page_number, text, method)"
                " VALUES (%s, %s, %s, 'test')",
                (row[0], n, text),
            )
        return int(row[0])


async def test_index_document_stores_chunks_and_is_rebuildable(db_url: str) -> None:
    await migrate(db_url)
    pool = create_pool(db_url)
    await pool.open()
    try:
        doc_id = await make_parsed_document(pool)
        assert len(await pending_for_indexing(pool)) == 1
        embedder = FakeEmbedder()

        report = await index_document(pool, embedder, doc_id, "00445790", None)
        assert report.chunks == 2 and report.truncated == 0
        assert embedder.inputs[0].startswith("Annual accounts, period unknown. Section: Principal")
        assert await pending_for_indexing(pool) == []

        # Re-indexing replaces chunks rather than duplicating them.
        await index_document(pool, embedder, doc_id, "00445790", None)
        async with pool.connection() as conn:
            cur = await conn.execute("SELECT count(*) FROM chunks")
            assert (await cur.fetchone()) == (2,)

            # Section titles are searchable (weighted keyword index).
            cur = await conn.execute(
                "SELECT section FROM chunks, websearch_to_tsquery('english', 'dividend') q"
                " WHERE tsv @@ q ORDER BY ts_rank(tsv, q) DESC"
            )
            assert (await cur.fetchone()) == ("Dividends",)
    finally:
        await pool.close()
