"""Document download and storage (no network: httpx.MockTransport)."""

import asyncio
from pathlib import Path

import httpx
import pytest

from kyb_copilot.companies_house import CompaniesHouseClient, CompaniesHouseError
from kyb_copilot.companies_house.models import DocumentMetadata
from kyb_copilot.services.ingestion import choose_format, document_id_from_url
from kyb_copilot.storage import LocalDocumentStore

DOC_URL = "https://document-api.company-information.service.gov.uk/document/abc123"
S3_URL = "https://s3.eu-west-2.amazonaws.com/bucket/docs/abc123?X-Amz-Signature=sig"


def make_client(handler: httpx.MockTransport) -> CompaniesHouseClient:
    return CompaniesHouseClient(api_key="secret-key", base_url="https://ch.test", transport=handler)


async def test_download_follows_redirect_without_sending_api_key() -> None:
    seen: dict[str, httpx.Request] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen[request.url.host] = request
        if request.url.host == "document-api.company-information.service.gov.uk":
            assert request.headers["accept"] == "application/pdf"
            return httpx.Response(302, headers={"location": S3_URL})
        return httpx.Response(200, content=b"%PDF-1.7 fake")

    client = make_client(httpx.MockTransport(handler))
    data = await client.download_document(f"{DOC_URL}/content", "application/pdf")

    assert data == b"%PDF-1.7 fake"
    assert "authorization" in seen["document-api.company-information.service.gov.uk"].headers
    assert "authorization" not in seen["s3.eu-west-2.amazonaws.com"].headers


async def test_download_rejects_unexpected_host() -> None:
    client = make_client(httpx.MockTransport(lambda r: httpx.Response(200)))
    with pytest.raises(CompaniesHouseError, match="unexpected document URL"):
        await client.download_document("https://evil.example.com/content", "application/pdf")


async def test_download_enforces_size_limit() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host.startswith("document-api"):
            return httpx.Response(302, headers={"location": S3_URL})
        return httpx.Response(200, content=b"x" * 2000)

    client = make_client(httpx.MockTransport(handler))
    with pytest.raises(CompaniesHouseError, match="larger than"):
        await client.download_document(f"{DOC_URL}/content", "application/pdf", max_bytes=1000)


@pytest.mark.parametrize(
    ("resources", "expected"),
    [
        ({"application/pdf": {}, "application/xhtml+xml": {}}, "application/xhtml+xml"),
        ({"application/pdf": {}}, "application/pdf"),
        ({"image/tiff": {}}, None),
    ],
)
def test_choose_format_prefers_ixbrl(resources: dict[str, dict[str, int]], expected: str) -> None:
    assert choose_format(DocumentMetadata.model_validate({"resources": resources})) == expected


def test_document_id_from_url() -> None:
    assert document_id_from_url(DOC_URL) == "abc123"


async def test_local_store_is_content_addressed(tmp_path: Path) -> None:
    store = LocalDocumentStore(tmp_path)
    path = await store.save("00445790", "deadbeef", "application/pdf", b"data")
    assert path == "00445790/deadbeef.pdf"
    assert await store.read(path) == b"data"
    leftovers = await asyncio.to_thread(lambda: list(tmp_path.rglob("*.part")))
    assert not leftovers  # the temporary file was renamed into place


async def test_local_store_blocks_path_traversal(tmp_path: Path) -> None:
    store = LocalDocumentStore(tmp_path / "docs")
    with pytest.raises(ValueError, match="escapes"):
        await store.read("../../etc/passwd")
