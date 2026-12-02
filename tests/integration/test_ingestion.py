"""End-to-end ingestion: fake Companies House, real Postgres, temporary file store."""

from pathlib import Path

import httpx
import pytest

from kyb_copilot.companies_house import CompaniesHouseClient
from kyb_copilot.db import create_pool, migrate
from kyb_copilot.services.ingestion import ingest_company_accounts
from kyb_copilot.storage import LocalDocumentStore

pytestmark = pytest.mark.integration

DOC_API = "https://document-api.company-information.service.gov.uk/document"


def fake_companies_house() -> tuple[httpx.MockTransport, dict[str, int]]:
    downloads = {"count": 0}
    filings = {
        "total_count": 3,
        "items": [
            {"type": "AA", "date": "2026-03-30", "transaction_id": "t1",
             "links": {"document_metadata": f"{DOC_API}/doc-ixbrl"}},
            {"type": "AA01", "date": "2025-12-01", "transaction_id": "t2"},  # not accounts
            {"type": "AA", "date": "2025-03-30", "transaction_id": "t3",
             "links": {"document_metadata": f"{DOC_API}/doc-pdf"}},
        ],
    }  # fmt: skip

    def metadata(doc: str, resources: list[str]) -> dict[str, object]:
        return {
            "significant_date": "2026-02-28T00:00:00Z",
            "significant_date_type": "made-up-date",
            "pages": 9,
            "resources": {r: {"content_length": 10} for r in resources},
            "links": {"document": f"{DOC_API}/{doc}/content"},
        }

    def handler(request: httpx.Request) -> httpx.Response:
        path, host = request.url.path, request.url.host
        if path.endswith("/filing-history"):
            assert request.url.params["category"] == "accounts"
            return httpx.Response(200, json=filings)
        if path == "/document/doc-ixbrl":
            return httpx.Response(
                200, json=metadata("doc-ixbrl", ["application/pdf", "application/xhtml+xml"])
            )
        if path == "/document/doc-pdf":
            return httpx.Response(200, json=metadata("doc-pdf", ["application/pdf"]))
        if path.endswith("/content"):
            fmt = request.headers["accept"].replace("/", "-")
            return httpx.Response(302, headers={"location": f"https://s3.test/{path}/{fmt}"})
        if host == "s3.test":
            downloads["count"] += 1
            return httpx.Response(200, content=f"body of {path}".encode())
        return httpx.Response(404)

    return httpx.MockTransport(handler), downloads


async def test_ingests_accounts_and_is_idempotent(db_url: str, tmp_path: Path) -> None:
    await migrate(db_url)
    transport, downloads = fake_companies_house()
    ch = CompaniesHouseClient(api_key="k", base_url="https://ch.test", transport=transport)
    store = LocalDocumentStore(tmp_path)
    pool = create_pool(db_url)
    await pool.open()
    try:
        first = await ingest_company_accounts("12485364", ch, pool, store)
        assert [(r.status, r.source_format) for r in first] == [
            ("stored", "ixbrl"),  # iXBRL preferred over PDF
            ("stored", "pdf"),  # AA01 filtered out
        ]
        assert downloads["count"] == 2

        second = await ingest_company_accounts("12485364", ch, pool, store)
        assert [r.status for r in second] == ["already_stored", "already_stored"]
        assert downloads["count"] == 2  # nothing downloaded again

        async with pool.connection() as conn:
            cur = await conn.execute(
                "SELECT ch_document_id, made_up_date::text, storage_path FROM documents"
                " ORDER BY filing_date DESC"
            )
            rows = await cur.fetchall()
        assert [r[:2] for r in rows] == [("doc-ixbrl", "2026-02-28"), ("doc-pdf", "2026-02-28")]
        assert all((tmp_path / r[2]).exists() for r in rows)
    finally:
        await pool.close()
        await ch.aclose()
