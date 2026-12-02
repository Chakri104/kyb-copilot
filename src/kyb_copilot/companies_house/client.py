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
    Filing,
    Officer,
    PersonWithSignificantControl,
)

_COMPANY_NUMBER_RE = re.compile(r"^[A-Z0-9]{8}$")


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

    async def aclose(self) -> None:
        await self._http.aclose()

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
        self, path: str, max_items: int, page_size: int = 100
    ) -> list[dict[str, Any]]:
        """Page through a list endpoint ({"items": [...], "total_results": n}).

        A 404 means 'none on record'. Stops at max_items so one huge company
        cannot exhaust the rate limit or the LLM context.
        """
        items: list[dict[str, Any]] = []
        while len(items) < max_items:
            size = min(page_size, max_items - len(items))
            try:
                data = await self._get(path, {"items_per_page": size, "start_index": len(items)})
            except CompanyNotFoundError:
                break
            page: list[dict[str, Any]] = data.get("items", [])
            items.extend(page)
            total = data.get("total_results")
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

    async def get_filing_history(self, company_number: str, max_items: int = 25) -> list[Filing]:
        """Most recent filings first (the API's default order)."""
        number = normalise_company_number(company_number)
        items = await self._get_items(f"/company/{number}/filing-history", max_items)
        return [Filing.model_validate(i) for i in items]

    async def get_snapshot(self, company_number: str) -> CompanySnapshot:
        """Fetch profile, officers, PSCs and filings concurrently."""
        profile, officers, pscs, filings = await asyncio.gather(
            self.get_company(company_number),
            self.get_officers(company_number),
            self.get_pscs(company_number),
            self.get_filing_history(company_number),
        )
        return CompanySnapshot(profile=profile, officers=officers, pscs=pscs, filings=filings)
