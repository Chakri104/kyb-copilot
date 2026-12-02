"""Chunk parsed documents, embed the chunks, and store them for retrieval.

Re-indexing a document replaces all its chunks in one transaction, so a search never
sees a half-indexed document (and switching embedding model is a clean rebuild).
"""

import datetime as dt
import logging
from dataclasses import dataclass

from psycopg_pool import AsyncConnectionPool

from kyb_copilot.rag.chunking import Chunk, Page, chunk_pages
from kyb_copilot.rag.embeddings import MAX_INPUT_TOKENS, Embedder

logger = logging.getLogger(__name__)

CHUNK_MAX_TOKENS = 400  # leaves room for the context header within the 512 limit


@dataclass(frozen=True)
class IndexReport:
    document_id: int
    company_number: str
    chunks: int
    truncated: int  # chunks whose embedded text still exceeded the model limit


def context_header(made_up_date: dt.date | None, section: str | None) -> str:
    """Short context prepended to each chunk before embedding (not stored in content)."""
    period = f"period ending {made_up_date.isoformat()}" if made_up_date else "period unknown"
    return f"Annual accounts, {period}. Section: {section or 'unknown'}."


async def pending_for_indexing(
    pool: AsyncConnectionPool, company_number: str | None = None, reindex: bool = False
) -> list[tuple[int, str, dt.date | None]]:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT id, company_number, made_up_date FROM documents WHERE parsed_at IS NOT NULL"
            " AND (%(re)s OR indexed_at IS NULL)"
            " AND (%(c)s::text IS NULL OR company_number = %(c)s) ORDER BY id",
            {"c": company_number, "re": reindex},
        )
        return list(await cur.fetchall())


async def index_document(
    pool: AsyncConnectionPool,
    embedder: Embedder,
    document_id: int,
    company_number: str,
    made_up_date: dt.date | None,
) -> IndexReport:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT page_number, text FROM document_pages WHERE document_id = %s"
            " ORDER BY page_number",
            (document_id,),
        )
        pages = [Page(n, t) for n, t in await cur.fetchall()]

    chunks: list[Chunk] = chunk_pages(pages, embedder.count_tokens, CHUNK_MAX_TOKENS)
    embed_inputs = [f"{context_header(made_up_date, c.section)}\n\n{c.text}" for c in chunks]
    truncated = sum(1 for t in embed_inputs if embedder.count_tokens(t) > MAX_INPUT_TOKENS - 2)
    if truncated:
        logger.warning("%d chunk(s) of document %d exceed the model limit", truncated, document_id)
    vectors = await embedder.embed_documents(embed_inputs) if chunks else []

    async with pool.connection() as conn, conn.transaction():
        await conn.execute("DELETE FROM chunks WHERE document_id = %s", (document_id,))
        async with conn.cursor() as cur:
            await cur.executemany(
                "INSERT INTO chunks (document_id, company_number, chunk_index, section,"
                " page_start, page_end, content, token_count, embedding, embedding_model)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (document_id, company_number, i, c.section, c.page_start, c.page_end,
                     c.text, c.token_count, v, embedder.model_name)
                    for i, (c, v) in enumerate(zip(chunks, vectors, strict=True))
                ],
            )  # fmt: skip
        await conn.execute("UPDATE documents SET indexed_at = now() WHERE id = %s", (document_id,))
    return IndexReport(document_id, company_number, len(chunks), truncated)
