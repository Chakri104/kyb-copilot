"""Command line: download a company's recent annual accounts.

Usage: python -m kyb_copilot.ingest 00445790 [--max-filings 3]
"""

import argparse
import asyncio
import logging

from kyb_copilot.companies_house import CompaniesHouseClient
from kyb_copilot.config import get_settings
from kyb_copilot.db import create_pool
from kyb_copilot.services.ingestion import ingest_company_accounts
from kyb_copilot.storage import LocalDocumentStore


async def _run(company_numbers: list[str], max_filings: int) -> None:
    settings = get_settings()
    ch = CompaniesHouseClient(api_key=settings.companies_house_api_key.get_secret_value())
    pool = create_pool(settings.database_url, max_size=2)
    store = LocalDocumentStore(settings.document_store_dir)
    await pool.open()
    try:
        for number in company_numbers:
            print(f"\n{number}")
            for r in await ingest_company_accounts(number, ch, pool, store, max_filings):
                size = f"{r.byte_size / 1e6:.1f} MB" if r.byte_size else ""
                pages = f"{r.pages} pages" if r.pages else ""
                fmt = r.source_format or ""
                print(f"  {r.filing_date}  {r.status:<18} {fmt:<6} {size:>8}  {pages}")
    finally:
        await pool.close()
        await ch.aclose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("company_numbers", nargs="+")
    parser.add_argument("--max-filings", type=int, default=3)
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(_run(args.company_numbers, args.max_filings))


if __name__ == "__main__":
    main()
