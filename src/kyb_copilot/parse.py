"""Command line: parse downloaded documents that have not been parsed yet.

Usage: python -m kyb_copilot.parse [COMPANY_NUMBER ...]
"""

import argparse
import asyncio
import logging
import sys
import time

from kyb_copilot.companies_house import normalise_company_number
from kyb_copilot.config import get_settings
from kyb_copilot.db import create_pool
from kyb_copilot.llm.pricing import estimate_cost_usd
from kyb_copilot.llm.vision import AnthropicPageTranscriber
from kyb_copilot.services.parsing import parse_document, pending_documents
from kyb_copilot.storage import LocalDocumentStore


async def _run(company_numbers: list[str]) -> None:
    settings = get_settings()
    pool = create_pool(settings.database_url, max_size=settings.ocr_concurrency + 2)
    store = LocalDocumentStore(settings.document_store_dir)
    transcriber = AnthropicPageTranscriber(
        model=settings.ocr_model,
        api_key=(
            settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
        ),
    )
    await pool.open()
    total_cost = 0.0
    try:
        targets: list[str | None] = [normalise_company_number(n) for n in company_numbers]
        targets = targets or [None]  # no arguments: every unparsed document
        docs = [d for t in targets for d in await pending_documents(pool, t)]
        print(f"{len(docs)} document(s) to parse")
        for doc in docs:
            start = time.perf_counter()
            r = await parse_document(doc, pool, store, transcriber, settings.ocr_concurrency)
            cost = sum(
                estimate_cost_usd(m, r.input_tokens, r.output_tokens) or 0.0 for m in r.models
            )
            total_cost += cost
            status = "OK " if r.complete else "INCOMPLETE"
            print(
                f"{status} {doc.company_number} {doc.source_format:<5} pages {r.pages_total:>3}"
                f" (ocr {r.pages_transcribed}, blank {r.pages_blank},"
                f" resumed {r.pages_already_done}) facts {r.facts:>3}"
                f" | {time.perf_counter() - start:5.1f}s | ~${cost:.3f}"
            )
            for err in r.errors[:5]:
                print(f"     ! {err}")
        print(f"Estimated OCR cost: ~${total_cost:.3f}")
    finally:
        await pool.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("company_numbers", nargs="*")
    args = parser.parse_args()
    sys.stdout.reconfigure(line_buffering=True)  # type: ignore[union-attr]  # live progress in logs
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(_run(args.company_numbers))


if __name__ == "__main__":
    main()
