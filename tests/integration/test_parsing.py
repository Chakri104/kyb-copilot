"""Parsing pipeline against real Postgres, with a fake OCR model (no API calls)."""

import asyncio
import io
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from psycopg_pool import AsyncConnectionPool

from kyb_copilot.db import create_pool, migrate
from kyb_copilot.llm.base import LLMError, Transcription
from kyb_copilot.services.parsing import parse_document, pending_documents
from kyb_copilot.storage import LocalDocumentStore
from tests.test_ixbrl import SAMPLE

pytestmark = pytest.mark.integration


class FakeTranscriber:
    def __init__(self, fail_on_call: int | None = None) -> None:
        self.calls = 0
        self.fail_on_call = fail_on_call

    async def transcribe(self, png: bytes) -> Transcription:
        self.calls += 1
        if self.calls == self.fail_on_call:
            raise LLMError("simulated outage")
        return Transcription(f"page text {self.calls}", "fake-ocr", 100, 20)


def make_pdf(pages: list[bool]) -> bytes:
    """A PDF whose pages are images; True = has 'ink' (a dark block), False = blank."""
    images = []
    for has_ink in pages:
        img = Image.new("RGB", (595, 842), "white")
        if has_ink:
            ImageDraw.Draw(img).rectangle((50, 50, 400, 200), fill="black")
        images.append(img)
    buf = io.BytesIO()
    images[0].save(buf, format="PDF", save_all=True, append_images=images[1:])
    return buf.getvalue()


async def add_document(
    pool: AsyncConnectionPool, store: LocalDocumentStore, fmt: str, data: bytes
) -> None:
    content_type = "application/pdf" if fmt == "pdf" else "application/xhtml+xml"
    path = await store.save("12345678", f"sha-{fmt}", content_type, data)
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO documents (company_number, ch_document_id, source_format,"
            " content_sha256, content_type, byte_size, storage_path)"
            " VALUES ('12345678', %s, %s, %s, %s, %s, %s)",
            (f"doc-{fmt}", fmt, f"sha-{fmt}", content_type, len(data), path),
        )


@pytest.fixture
async def setup(db_url: str, tmp_path: Path):  # type: ignore[no-untyped-def]
    await migrate(db_url)
    pool = create_pool(db_url)
    await pool.open()
    yield pool, LocalDocumentStore(tmp_path)
    await pool.close()


async def test_pdf_ocr_skips_blank_pages_and_resumes_after_failure(setup) -> None:  # type: ignore[no-untyped-def]
    pool, store = setup
    pdf = await asyncio.to_thread(make_pdf, [True, False, True, True])
    await add_document(pool, store, "pdf", pdf)
    (doc,) = await pending_documents(pool)

    # First run: the 2nd OCR call fails, so the document stays unparsed.
    flaky = FakeTranscriber(fail_on_call=2)
    report = await parse_document(doc, pool, store, flaky, concurrency=1)
    assert report.pages_total == 4
    assert report.pages_blank == 1  # page 2 never reaches the OCR model
    assert flaky.calls == 3
    assert not report.complete
    assert len(await pending_documents(pool)) == 1

    # Second run: only the failed page is sent; then the document is marked parsed.
    retry = FakeTranscriber()
    report = await parse_document(doc, pool, store, retry, concurrency=1)
    assert retry.calls == 1
    assert report.pages_already_done == 3
    assert report.complete
    assert await pending_documents(pool) == []

    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT page_number, method FROM document_pages ORDER BY page_number"
        )
        methods = await cur.fetchall()
    assert [m for _, m in methods] == ["ocr:fake-ocr", "blank", "ocr:fake-ocr", "ocr:fake-ocr"]


async def test_ixbrl_stores_facts_without_calling_ocr(setup) -> None:  # type: ignore[no-untyped-def]
    pool, store = setup
    await add_document(pool, store, "ixbrl", SAMPLE)
    (doc,) = await pending_documents(pool)
    ocr = FakeTranscriber()

    report = await parse_document(doc, pool, store, ocr)

    assert ocr.calls == 0
    assert report.facts == 5
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT value FROM financial_facts WHERE concept = %s",
            ("uk-core:NetCurrentAssetsLiabilities",),
        )
        assert (await cur.fetchone()) == (-2409,)
        cur = await conn.execute("SELECT method FROM document_pages")
        assert (await cur.fetchone()) == ("ixbrl-html",)
