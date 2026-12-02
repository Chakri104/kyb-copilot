"""Download a company's recent annual accounts and record them in the database.

Idempotent: re-running skips documents already stored (keyed by the Companies House
document id), so a crash halfway through is fixed by simply running it again.
"""

import datetime as dt
import hashlib
import logging
from dataclasses import dataclass
from typing import Literal

from psycopg_pool import AsyncConnectionPool

from kyb_copilot.companies_house import CompaniesHouseClient, normalise_company_number
from kyb_copilot.companies_house.models import DocumentMetadata
from kyb_copilot.storage import DocumentStore

logger = logging.getLogger(__name__)

# iXBRL first: exact, machine-readable figures. PDF only when nothing better exists.
FORMAT_PREFERENCE = ("application/xhtml+xml", "application/pdf")
SOURCE_FORMAT = {"application/xhtml+xml": "ixbrl", "application/pdf": "pdf"}

Status = Literal["stored", "already_stored", "no_document", "unsupported_format"]


@dataclass(frozen=True)
class IngestResult:
    filing_date: dt.date | None
    status: Status
    ch_document_id: str | None = None
    source_format: str | None = None
    byte_size: int | None = None
    pages: int | None = None


def choose_format(metadata: DocumentMetadata) -> str | None:
    return next((f for f in FORMAT_PREFERENCE if f in metadata.resources), None)


def document_id_from_url(metadata_url: str) -> str:
    return metadata_url.rstrip("/").rsplit("/", 1)[-1]


async def ingest_company_accounts(
    company_number: str,
    ch: CompaniesHouseClient,
    pool: AsyncConnectionPool,
    store: DocumentStore,
    max_filings: int = 3,
) -> list[IngestResult]:
    number = normalise_company_number(company_number)
    filings = (await ch.get_accounts_filings(number))[:max_filings]
    results: list[IngestResult] = []

    # Sequential on purpose: a few documents per company, and it keeps us well
    # inside the Companies House rate limit.
    for filing in filings:
        metadata_url = filing.links.document_metadata if filing.links else None
        if not metadata_url:
            results.append(IngestResult(filing.date, "no_document"))
            continue
        doc_id = document_id_from_url(metadata_url)

        async with pool.connection() as conn:
            cur = await conn.execute("SELECT 1 FROM documents WHERE ch_document_id = %s", (doc_id,))
            if await cur.fetchone():
                results.append(IngestResult(filing.date, "already_stored", doc_id))
                continue

        metadata = await ch.get_document_metadata(metadata_url)
        content_type = choose_format(metadata)
        if content_type is None or metadata.links.document is None:
            logger.warning("No supported format for %s: %s", doc_id, list(metadata.resources))
            results.append(IngestResult(filing.date, "unsupported_format", doc_id))
            continue

        data = await ch.download_document(metadata.links.document, content_type)
        sha256 = hashlib.sha256(data).hexdigest()
        storage_path = await store.save(number, sha256, content_type, data)
        made_up_date = (
            metadata.significant_date.date()
            if metadata.significant_date and metadata.significant_date_type == "made-up-date"
            else None
        )

        async with pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO documents (company_number, ch_document_id, transaction_id,
                    filing_date, filing_type, description, source_format, page_count,
                    content_sha256, content_type, byte_size, storage_path, made_up_date)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (ch_document_id) DO NOTHING
                """,
                (
                    number, doc_id, filing.transaction_id, filing.date, filing.type,
                    filing.description, SOURCE_FORMAT[content_type], metadata.pages,
                    sha256, content_type, len(data), storage_path, made_up_date,
                ),
            )  # fmt: skip
        logger.info("Stored %s (%s, %d bytes)", doc_id, content_type, len(data))
        results.append(
            IngestResult(
                filing.date,
                "stored",
                doc_id,
                SOURCE_FORMAT[content_type],
                len(data),
                metadata.pages,
            )  # fmt: skip
        )
    return results
