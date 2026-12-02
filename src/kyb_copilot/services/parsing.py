"""Parse stored documents into page text (and, for iXBRL, financial facts).

- iXBRL: exact facts from the tags + the visible text as one page. No LLM involved.
- PDF:   each page rendered to an image and transcribed by a vision model (OCR).

Resumable: each page is saved as soon as it is done, and already-saved pages are
skipped, so a failure or Ctrl-C midway costs nothing to recover from.
"""

import asyncio
import json
import logging
from dataclasses import dataclass, field

from psycopg_pool import AsyncConnectionPool

from kyb_copilot.llm.base import LLMError, LLMRateLimitError, PageTranscriber, Transcription
from kyb_copilot.parsing.ixbrl import IXBRLParseError, parse_ixbrl
from kyb_copilot.parsing.pdf import PdfRenderer
from kyb_copilot.storage import DocumentStore

logger = logging.getLogger(__name__)

RATE_LIMIT_ATTEMPTS = 4
RATE_LIMIT_DEFAULT_WAIT_S = 30.0


@dataclass(frozen=True)
class PendingDocument:
    id: int
    company_number: str
    ch_document_id: str
    source_format: str
    storage_path: str


@dataclass
class ParseReport:
    document: PendingDocument
    pages_total: int = 0
    pages_transcribed: int = 0
    pages_blank: int = 0
    pages_already_done: int = 0
    facts: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    models: set[str] = field(default_factory=set)
    errors: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not self.errors


async def pending_documents(
    pool: AsyncConnectionPool, company_number: str | None = None
) -> list[PendingDocument]:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT id, company_number, ch_document_id, source_format, storage_path"
            " FROM documents WHERE parsed_at IS NULL"
            " AND (%(c)s::text IS NULL OR company_number = %(c)s) ORDER BY id",
            {"c": company_number},
        )
        return [PendingDocument(*row) for row in await cur.fetchall()]


async def _save_page(
    pool: AsyncConnectionPool,
    document_id: int,
    page_number: int,
    text: str,
    method: str,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO document_pages (document_id, page_number, text, method,"
            " input_tokens, output_tokens) VALUES (%s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (document_id, page_number) DO NOTHING",
            (document_id, page_number, text, method, input_tokens, output_tokens),
        )


async def _mark_parsed(pool: AsyncConnectionPool, document_id: int) -> None:
    async with pool.connection() as conn:
        await conn.execute("UPDATE documents SET parsed_at = now() WHERE id = %s", (document_id,))


async def _parse_ixbrl(
    doc: PendingDocument, data: bytes, pool: AsyncConnectionPool, report: ParseReport
) -> None:
    try:
        parsed = await asyncio.to_thread(parse_ixbrl, data)
    except IXBRLParseError as exc:
        report.errors.append(str(exc))
        return
    async with pool.connection() as conn, conn.transaction():
        async with conn.cursor() as cur:
            await cur.executemany(
                "INSERT INTO financial_facts (document_id, company_number, concept, value, unit,"
                " period_start, period_end, dimensions, decimals)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                [
                    (doc.id, doc.company_number, f.concept, f.value, f.unit, f.period_start,
                     f.period_end, json.dumps(f.dimensions, sort_keys=True), f.decimals)
                    for f in parsed.facts
                ],
            )  # fmt: skip
        await conn.execute(
            "INSERT INTO document_pages (document_id, page_number, text, method)"
            " VALUES (%s, 1, %s, 'ixbrl-html') ON CONFLICT DO NOTHING",
            (doc.id, parsed.text),
        )
    report.pages_total = report.pages_transcribed = 1
    report.facts = len(parsed.facts)


async def _transcribe_with_backoff(transcriber: PageTranscriber, png: bytes) -> Transcription:
    """Wait out rate limits at the page level, beyond the SDK's short retries.

    A tokens-per-minute limit resets within a minute, so waiting the time the API
    suggests (or 30s) succeeds where immediate retries keep hitting the same wall.
    """
    for attempt in range(1, RATE_LIMIT_ATTEMPTS + 1):
        try:
            return await transcriber.transcribe(png)
        except LLMRateLimitError as exc:
            if attempt == RATE_LIMIT_ATTEMPTS:
                raise
            wait = exc.retry_after if exc.retry_after is not None else RATE_LIMIT_DEFAULT_WAIT_S
            logger.info("Rate limited; waiting %.0fs (attempt %d)", wait, attempt)
            await asyncio.sleep(wait)
    raise AssertionError("unreachable")  # pragma: no cover


async def _parse_pdf(
    doc: PendingDocument,
    data: bytes,
    pool: AsyncConnectionPool,
    transcriber: PageTranscriber,
    report: ParseReport,
    concurrency: int,
) -> None:
    renderer = await asyncio.to_thread(PdfRenderer, data)
    try:
        report.pages_total = renderer.page_count
        async with pool.connection() as conn:
            cur = await conn.execute(
                "SELECT page_number FROM document_pages WHERE document_id = %s", (doc.id,)
            )
            done = {row[0] for row in await cur.fetchall()}
        report.pages_already_done = len(done)
        semaphore = asyncio.Semaphore(concurrency)

        async def one_page(page_number: int) -> None:
            async with semaphore:
                page = await renderer.render(page_number)
                if page.is_blank:
                    await _save_page(pool, doc.id, page_number, "[blank page]", "blank")
                    report.pages_blank += 1
                    return
                try:
                    result = await _transcribe_with_backoff(transcriber, page.png)
                except LLMError as exc:
                    report.errors.append(f"page {page_number}: {exc}")
                    return
                await _save_page(
                    pool, doc.id, page_number, result.text, f"ocr:{result.model}",
                    result.input_tokens, result.output_tokens,
                )  # fmt: skip
                report.pages_transcribed += 1
                report.input_tokens += result.input_tokens
                report.output_tokens += result.output_tokens
                report.models.add(result.model)

        todo = [n for n in range(1, renderer.page_count + 1) if n not in done]
        await asyncio.gather(*(one_page(n) for n in todo))
    finally:
        renderer.close()


async def parse_document(
    doc: PendingDocument,
    pool: AsyncConnectionPool,
    store: DocumentStore,
    transcriber: PageTranscriber,
    concurrency: int = 8,
) -> ParseReport:
    report = ParseReport(document=doc)
    data = await store.read(doc.storage_path)
    if doc.source_format == "ixbrl":
        await _parse_ixbrl(doc, data, pool, report)
    else:
        await _parse_pdf(doc, data, pool, transcriber, report, concurrency)
    if report.complete:
        await _mark_parsed(pool, doc.id)
    else:
        logger.warning("%s incomplete: %s", doc.ch_document_id, report.errors[:3])
    return report
