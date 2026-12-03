"""Async client for the UK Companies House public data API.

Docs: https://developer-specs.company-information.service.gov.uk/
Auth: HTTP basic, API key as username, empty password.
Rate limit: 600 requests per 5 minutes per key, so we back off on HTTP 429.
"""

import asyncio
import re
from typing import Any

import httpx

from kyb_copilot.companies_house.models import (
    CompanyProfile,
    CompanySearchItem,
    CompanySnapshot,
    DocumentMetadata,
    Filing,
    Officer,
    PersonWithSignificantControl,
)

_COMPANY_NUMBER_RE = re.compile(r"^[A-Z0-9]{8}$")
DOCUMENT_API_HOST = "document-api.company-information.service.gov.uk"
MAX_DOCUMENT_BYTES = 50 * 1024 * 1024


class CompaniesHouseError(Exception):
    """Any failure talking to Companies House."""


class CompanyNotFoundError(CompaniesHouseError):
    """The company (or resource) does not exist."""


class InvalidCompanyNumberError(ValueError):
    """The input cannot be a UK company number."""


def normalise_company_number(raw: str) -> str:
    """Normalise user input to the 8-character Companies House format.

    "123456" -> "00123456", " sc123456 " -> "SC123456".
    """
    number = raw.strip().upper().replace(" ", "")
    if number.isdigit():
        number = number.zfill(8)
    if not _COMPANY_NUMBER_RE.match(number):
        raise InvalidCompanyNumberError(f"Not a valid UK company number: {raw!r}")
    return number


def _require_document_api_url(url: str) -> None:
    """Only fetch document URLs on the official host.

    These URLs come from API responses, so we check them rather than trust them:
    a defence against being steered into requesting arbitrary URLs with our key.
    """
    parsed = httpx.URL(url)
    if parsed.scheme != "https" or parsed.host != DOCUMENT_API_HOST:
        raise CompaniesHouseError(f"Refusing unexpected document URL host: {parsed.host!r}")


def _check_size(data: bytes, max_bytes: int) -> bytes:
    if len(data) > max_bytes:
        raise CompaniesHouseError(f"Document larger than {max_bytes} bytes")
    return data


class CompaniesHouseClient:
    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.company-information.service.gov.uk",
        timeout: float = 10.0,
        max_retries: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._max_retries = max_retries
        self._http = httpx.AsyncClient(
            base_url=base_url,
            auth=(api_key, ""),
            timeout=timeout,
            transport=transport,
            headers={"Accept": "application/json"},
        )
        # Separate client WITHOUT credentials, for the pre-signed S3 download URLs
        # the document API redirects to. Our API key must never be sent there.
        self._download_http = httpx.AsyncClient(timeout=120.0, transport=transport)

    async def aclose(self) -> None:
        await self._http.aclose()
        await self._download_http.aclose()

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        for attempt in range(self._max_retries + 1):
            try:
                resp = await self._http.get(path, params=params)
            except httpx.TransportError as exc:
                if attempt == self._max_retries:
                    raise CompaniesHouseError(f"Network error calling {path}: {exc}") from exc
                await asyncio.sleep(2**attempt)
                continue

            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt == self._max_retries:
                    raise CompaniesHouseError(f"HTTP {resp.status_code} from {path}")
                await asyncio.sleep(2**attempt)
                continue
            if resp.status_code == 404:
                raise CompanyNotFoundError(path)
            if resp.status_code >= 400:
                raise CompaniesHouseError(f"HTTP {resp.status_code} from {path}: {resp.text[:200]}")
            data: dict[str, Any] = resp.json()
            return data
        raise CompaniesHouseError(f"Retries exhausted for {path}")  # pragma: no cover

    async def _get_items(
        self,
        path: str,
        max_items: int,
        page_size: int = 100,
        params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Page through a list endpoint ({"items": [...], "total_results": n}).

        A 404 means 'none on record'. Stops at max_items so one huge company
        cannot exhaust the rate limit or the LLM context.
        """
        items: list[dict[str, Any]] = []
        while len(items) < max_items:
            size = min(page_size, max_items - len(items))
            page_params = {**(params or {}), "items_per_page": size, "start_index": len(items)}
            try:
                data = await self._get(path, page_params)
            except CompanyNotFoundError:
                break
            page: list[dict[str, Any]] = data.get("items", [])
            items.extend(page)
            # Officers/PSCs report "total_results"; filing history reports "total_count".
            total = data.get("total_results", data.get("total_count"))
            if not page or len(page) < size or (total is not None and len(items) >= total):
                break
        return items[:max_items]

    async def search_companies(self, query: str, limit: int = 10) -> list[CompanySearchItem]:
        data = await self._get("/search/companies", {"q": query, "items_per_page": limit})
        return [CompanySearchItem.model_validate(i) for i in data.get("items", [])]

    async def get_company(self, company_number: str) -> CompanyProfile:
        number = normalise_company_number(company_number)
        return CompanyProfile.model_validate(await self._get(f"/company/{number}"))

    async def get_officers(self, company_number: str, max_items: int = 500) -> list[Officer]:
        number = normalise_company_number(company_number)
        items = await self._get_items(f"/company/{number}/officers", max_items)
        return [Officer.model_validate(i) for i in items]

    async def get_pscs(
        self, company_number: str, max_items: int = 100
    ) -> list[PersonWithSignificantControl]:
        number = normalise_company_number(company_number)
        items = await self._get_items(
            f"/company/{number}/persons-with-significant-control", max_items
        )
        return [PersonWithSignificantControl.model_validate(i) for i in items]

    async def get_filing_history(
        self, company_number: str, max_items: int = 25, category: str | None = None
    ) -> list[Filing]:
        """Most recent filings first (the API's default order), optionally one category."""
        number = normalise_company_number(company_number)
        params = {"category": category} if category else None
        items = await self._get_items(f"/company/{number}/filing-history", max_items, params=params)
        return [Filing.model_validate(i) for i in items]

    async def get_accounts_filings(self, company_number: str, max_items: int = 10) -> list[Filing]:
        """Annual accounts filings (type AA), most recent first."""
        number = normalise_company_number(company_number)
        items = await self._get_items(
            f"/company/{number}/filing-history", max_items, params={"category": "accounts"}
        )
        return [f for f in (Filing.model_validate(i) for i in items) if f.type == "AA"]

    async def get_document_metadata(self, metadata_url: str) -> DocumentMetadata:
        _require_document_api_url(metadata_url)
        return DocumentMetadata.model_validate(await self._get(metadata_url))

    async def download_document(
        self, content_url: str, content_type: str, max_bytes: int = MAX_DOCUMENT_BYTES
    ) -> bytes:
        """Download one format of a filed document.

        The document API answers with a 302 redirect to a pre-signed S3 URL. We follow
        it by hand with the credential-free client: the S3 URL authenticates itself via
        its query-string signature, and S3 rejects requests carrying a second auth method.
        """
        _require_document_api_url(content_url)
        resp = await self._http.get(content_url, headers={"Accept": content_type})
        if resp.status_code == 404:
            raise CompanyNotFoundError(content_url)
        if resp.status_code == 200:  # served directly, no redirect
            return _check_size(resp.content, max_bytes)
        if resp.status_code not in (301, 302, 303, 307) or "location" not in resp.headers:
            raise CompaniesHouseError(f"HTTP {resp.status_code} downloading {content_url}")

        location = resp.headers["location"]
        for attempt in range(self._max_retries + 1):
            try:
                async with self._download_http.stream("GET", location) as s3:
                    if s3.status_code >= 500 and attempt < self._max_retries:
                        await asyncio.sleep(2**attempt)
                        continue
                    if s3.status_code != 200:
                        raise CompaniesHouseError(f"HTTP {s3.status_code} from document storage")
                    chunks: list[bytes] = []
                    size = 0
                    async for chunk in s3.aiter_bytes():
                        size += len(chunk)
                        if size > max_bytes:
                            raise CompaniesHouseError(f"Document larger than {max_bytes} bytes")
                        chunks.append(chunk)
                    return b"".join(chunks)
            except httpx.TransportError as exc:
                if attempt == self._max_retries:
                    raise CompaniesHouseError(f"Network error downloading document: {exc}") from exc
                await asyncio.sleep(2**attempt)
        raise CompaniesHouseError("Retries exhausted downloading document")

    async def get_snapshot(self, company_number: str) -> CompanySnapshot:
        """Fetch profile, officers, PSCs and filings concurrently."""
        profile, officers, pscs, filings = await asyncio.gather(
            self.get_company(company_number),
            self.get_officers(company_number),
            self.get_pscs(company_number),
            self.get_filing_history(company_number),
        )
        return CompanySnapshot(profile=profile, officers=officers, pscs=pscs, filings=filings)
