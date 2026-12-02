"""Command line: chunk and embed parsed documents.

Usage: python -m kyb_copilot.index [COMPANY_NUMBER ...] [--reindex]
"""

import argparse
import asyncio
import logging
import sys
import time

from kyb_copilot.companies_house import normalise_company_number
from kyb_copilot.config import get_settings
from kyb_copilot.db import create_pool
from kyb_copilot.rag.embeddings import FastEmbedEmbedder
from kyb_copilot.services.indexing import index_document, pending_for_indexing


async def _run(company_numbers: list[str], reindex: bool) -> None:
    settings = get_settings()
    pool = create_pool(settings.database_url, max_size=2)
    await pool.open()
    try:
        targets: list[str | None] = [normalise_company_number(n) for n in company_numbers]
        targets = targets or [None]
        docs = [d for t in targets for d in await pending_for_indexing(pool, t, reindex)]
        print(f"{len(docs)} document(s) to index")
        if not docs:
            return
        embedder = await asyncio.to_thread(
            FastEmbedEmbedder, settings.embedding_model, settings.model_cache_dir
        )
        for doc_id, company, made_up in docs:
            start = time.perf_counter()
            r = await index_document(pool, embedder, doc_id, company, made_up)
            warn = f" | {r.truncated} over limit!" if r.truncated else ""
            print(
                f"  doc {doc_id} ({company}, {made_up}): {r.chunks} chunks"
                f" in {time.perf_counter() - start:.1f}s{warn}"
            )
    finally:
        await pool.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("company_numbers", nargs="*")
    parser.add_argument("--reindex", action="store_true", help="rebuild already-indexed docs")
    args = parser.parse_args()
    sys.stdout.reconfigure(line_buffering=True)  # type: ignore[union-attr]
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(_run(args.company_numbers, args.reindex))


if __name__ == "__main__":
    main()
