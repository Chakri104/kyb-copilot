"""Fetch and index a company's latest accounts just before a live report.

Until this existed, only companies indexed ahead of time (Tesco, the bakery) had filing
text, so every other report could use registry data only. Now the latest accounts filing
is downloaded and, when it is iXBRL (digital accounts, the common case for small
companies), parsed and indexed in place: no LLM calls, so no API cost. PDF accounts need
paid OCR, so PDFs are stored but not transcribed, and the agent's documents note says so.

Failures here never block a report: the agent falls back to registry data.
"""

import asyncio
import datetime as dt
import logging
import time
from dataclasses import dataclass
from typing import Literal

from psycopg_pool import AsyncConnectionPool

from kyb_copilot.companies_house import CompaniesHouseClient
from kyb_copilot.companies_house.client import normalise_company_number
from kyb_copilot.llm.base import PageTranscriber, Transcription
from kyb_copilot.rag.embeddings import Embedder
from kyb_copilot.services.indexing import index_document, pending_for_indexing
from kyb_copilot.services.ingestion import ingest_company_accounts
from kyb_copilot.services.parsing import parse_document, pending_documents
from kyb_copilot.storage import DocumentStore

logger = logging.getLogger("kyb_copilot")

PrepStatus = Literal["indexed", "already_indexed", "no_accounts", "pdf_only", "error"]

_locks: dict[str, asyncio.Lock] = {}  # one preparation per company at a time


@dataclass(frozen=True)
class PrepResult:
    status: PrepStatus
    detail: str
    made_up_date: dt.date | None = None
    chunks: int = 0
    seconds: float = 0.0


class _NoOCR(PageTranscriber):
    """Scanned PDFs are filtered out before parsing; reaching this is a bug."""

    async def transcribe(self, png: bytes) -> Transcription:
        raise RuntimeError("OCR is disabled for on-demand ingestion")


async def ensure_latest_accounts(
    company_number: str,
    ch: CompaniesHouseClient,
    pool: AsyncConnectionPool,
    store: DocumentStore,
    embedder: Embedder,
) -> PrepResult:
    number = normalise_company_number(company_number)
    lock = _locks.setdefault(number, asyncio.Lock())
    start = time.perf_counter()
    async with lock:
        try:
            result = await _prepare(number, ch, pool, store, embedder)
        except Exception as exc:  # never block the report on this
            logger.warning("on-demand ingest failed for %s: %r", number, exc)
            result = PrepResult("error", "Could not fetch the latest accounts; registry data only.")
    took = round(time.perf_counter() - start, 1)
    return PrepResult(result.status, result.detail, result.made_up_date, result.chunks, took)


async def _prepare(
    number: str,
    ch: CompaniesHouseClient,
    pool: AsyncConnectionPool,
    store: DocumentStore,
    embedder: Embedder,
) -> PrepResult:
    ingested = await ingest_company_accounts(number, ch, pool, store, max_filings=1)
    if not ingested or ingested[0].status in ("no_document", "unsupported_format"):
        return PrepResult("no_accounts", "No downloadable accounts on the register.")
    latest = ingested[0]
    fmt = latest.source_format
    if fmt is None and latest.ch_document_id:  # already stored: the format is in the db
        async with pool.connection() as conn:
            cur = await conn.execute(
                "SELECT source_format FROM documents WHERE ch_document_id = %s",
                (latest.ch_document_id,),
            )
            row = await cur.fetchone()
        fmt = row[0] if row else None

    parsed = 0
    for doc in await pending_documents(pool, number):
        if doc.source_format != "ixbrl":
            continue  # PDF: needs paid OCR, not done on demand
        report = await parse_document(doc, pool, store, _NoOCR())
        parsed += report.complete

    chunks = 0
    for doc_id, company, made_up in await pending_for_indexing(pool, number, False):
        chunks += (await index_document(pool, embedder, doc_id, company, made_up)).chunks

    period = f" (filed {latest.filing_date})" if latest.filing_date else ""
    if fmt != "ixbrl":
        return PrepResult(
            "pdf_only",
            f"Latest accounts{period} were filed as a PDF; this demo indexes only digital "
            "(iXBRL) accounts on demand, so the report uses registry data.",
            latest.filing_date,
        )
    if latest.status == "already_stored" and not parsed and not chunks:
        return PrepResult(
            "already_indexed", f"Latest accounts{period} already indexed.", latest.filing_date
        )
    return PrepResult(
        "indexed",
        f"Downloaded and indexed the latest accounts{period} ({chunks} passages).",
        latest.filing_date,
        chunks,
    )
