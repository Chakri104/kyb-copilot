"""Integration tests against a real Postgres + pgvector (docker compose up -d db).

Skipped automatically when the database is not reachable. Each test runs in its
own throwaway database, so it never touches development data.
"""

import numpy as np
import pytest

from kyb_copilot.db import create_pool, migrate

pytestmark = pytest.mark.integration


def _unit(v: np.ndarray) -> np.ndarray:
    return (v / np.linalg.norm(v)).astype(np.float32)


async def test_migrate_is_idempotent(db_url: str) -> None:
    first = await migrate(db_url)
    assert "001_init" in first
    assert await migrate(db_url) == []


async def test_vector_and_keyword_search(db_url: str) -> None:
    await migrate(db_url)
    rng = np.random.default_rng(0)
    target = _unit(rng.normal(size=384))
    other = _unit(rng.normal(size=384))

    pool = create_pool(db_url)
    await pool.open()
    try:
        async with pool.connection() as conn:
            cur = await conn.execute(
                "INSERT INTO documents (company_number, ch_document_id, source_format,"
                " content_sha256, content_type, byte_size, storage_path)"
                " VALUES ('00445790', 'doc-1', 'pdf', 'abc', 'application/pdf', 3, 'x.pdf')"
                " RETURNING id"
            )
            row = await cur.fetchone()
            assert row is not None
            doc_id = row[0]
            for i, (text, vec) in enumerate(
                [
                    ("Profit for the financial year was £4.2m.", target),
                    ("The registered office is in Leeds.", other),
                ]
            ):
                await conn.execute(
                    "INSERT INTO chunks (document_id, company_number, chunk_index, content,"
                    " embedding, embedding_model) VALUES (%s, '00445790', %s, %s, %s, 'test')",
                    (doc_id, i, text, vec),
                )

            # Vector search: nearest chunk to the target vector by cosine distance.
            cur = await conn.execute(
                "SELECT content FROM chunks WHERE company_number = '00445790'"
                " ORDER BY embedding <=> %s LIMIT 1",
                (target,),
            )
            assert (await cur.fetchone()) == ("Profit for the financial year was £4.2m.",)

            # Keyword search: English stemming matches "profits" to "profit".
            cur = await conn.execute(
                "SELECT content FROM chunks WHERE tsv @@ websearch_to_tsquery('english', %s)",
                ("profits",),
            )
            assert [r[0] for r in await cur.fetchall()] == [
                "Profit for the financial year was £4.2m."
            ]

            # Deleting a document removes its chunks.
            await conn.execute("DELETE FROM documents WHERE id = %s", (doc_id,))
            cur = await conn.execute("SELECT count(*) FROM chunks")
            assert (await cur.fetchone()) == (0,)
    finally:
        await pool.close()
