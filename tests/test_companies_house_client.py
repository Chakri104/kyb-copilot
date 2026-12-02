import httpx
import pytest

from kyb_copilot.companies_house import (
    CompaniesHouseClient,
    CompaniesHouseError,
    CompanyNotFoundError,
    InvalidCompanyNumberError,
    normalise_company_number,
)
from tests.conftest import SAMPLE_FILINGS, SAMPLE_OFFICERS, SAMPLE_PROFILE, SAMPLE_PSCS


def make_client(handler: httpx.MockTransport) -> CompaniesHouseClient:
    return CompaniesHouseClient(api_key="k", base_url="https://ch.test", transport=handler)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("445790", "00445790"), (" sc123456 ", "SC123456"), ("OC301234", "OC301234")],
)
def test_normalise_company_number(raw: str, expected: str) -> None:
    assert normalise_company_number(raw) == expected


@pytest.mark.parametrize("raw", ["", "ABC", "123456789", "12-34567"])
def test_normalise_rejects_invalid(raw: str) -> None:
    with pytest.raises(InvalidCompanyNumberError):
        normalise_company_number(raw)


async def test_snapshot_fetches_all_resources() -> None:
    routes = {
        "/company/00445790": SAMPLE_PROFILE,
        "/company/00445790/officers": SAMPLE_OFFICERS,
        "/company/00445790/persons-with-significant-control": SAMPLE_PSCS,
        "/company/00445790/filing-history": SAMPLE_FILINGS,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"].startswith("Basic ")
        return httpx.Response(200, json=routes[request.url.path])

    client = make_client(httpx.MockTransport(handler))
    snap = await client.get_snapshot("445790")
    await client.aclose()

    assert snap.profile.company_name == "EXAMPLE TRADING LIMITED"
    assert len(snap.officers) == 2
    assert snap.pscs[0].natures_of_control == ["ownership-of-shares-75-to-100-percent"]
    assert snap.filings[0].category == "accounts"


async def test_missing_pscs_returns_empty_list() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={})

    client = make_client(httpx.MockTransport(handler))
    assert await client.get_pscs("00445790") == []


async def test_officers_are_paginated() -> None:
    total = 230
    seen_start_indexes: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        start = int(request.url.params["start_index"])
        size = int(request.url.params["items_per_page"])
        seen_start_indexes.append(start)
        page = [{"name": f"OFFICER {i}"} for i in range(start, min(start + size, total))]
        return httpx.Response(200, json={"items": page, "total_results": total})

    client = make_client(httpx.MockTransport(handler))
    officers = await client.get_officers("00445790")
    assert len(officers) == total
    assert seen_start_indexes == [0, 100, 200]
    assert officers[-1].name == "OFFICER 229"


async def test_pagination_respects_max_items() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        size = int(request.url.params["items_per_page"])
        return httpx.Response(200, json={"items": [{"name": "X"}] * size, "total_results": 10_000})

    client = make_client(httpx.MockTransport(handler))
    assert len(await client.get_officers("00445790", max_items=150)) == 150


async def test_unknown_company_raises_not_found() -> None:
    client = make_client(httpx.MockTransport(lambda r: httpx.Response(404, json={})))
    with pytest.raises(CompanyNotFoundError):
        await client.get_company("00000001")


async def test_retries_on_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr("asyncio.sleep", no_sleep)
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(429)
        return httpx.Response(200, json=SAMPLE_PROFILE)

    client = make_client(httpx.MockTransport(handler))
    profile = await client.get_company("00445790")
    assert profile.company_number == "00445790"
    assert calls["n"] == 3


async def test_gives_up_after_max_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr("asyncio.sleep", no_sleep)
    client = make_client(httpx.MockTransport(lambda r: httpx.Response(503)))
    with pytest.raises(CompaniesHouseError):
        await client.get_company("00445790")
