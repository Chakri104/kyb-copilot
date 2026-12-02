import httpx
from fastapi.testclient import TestClient

from kyb_copilot.api.main import app, get_ch_client, get_llm
from kyb_copilot.companies_house import CompaniesHouseClient
from kyb_copilot.llm import LLMResponse
from tests.conftest import SAMPLE_FILINGS, SAMPLE_OFFICERS, SAMPLE_PROFILE, SAMPLE_PSCS


class FakeLLM:
    def __init__(self) -> None:
        self.last_user: str | None = None

    async def complete(self, *, system: str, user: str, max_tokens: int = 16000) -> LLMResponse:
        self.last_user = user
        return LLMResponse(
            text="## Overview\nActive company.",
            model="fake",
            input_tokens=10,
            output_tokens=5,
            latency_ms=1,
        )


def _fake_ch() -> CompaniesHouseClient:
    routes = {
        "/company/00445790": SAMPLE_PROFILE,
        "/company/00445790/officers": SAMPLE_OFFICERS,
        "/company/00445790/persons-with-significant-control": SAMPLE_PSCS,
        "/company/00445790/filing-history": SAMPLE_FILINGS,
        "/search/companies": {"items": [{"company_number": "00445790", "title": "EXAMPLE"}]},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path in routes:
            return httpx.Response(200, json=routes[request.url.path])
        return httpx.Response(404, json={})

    return CompaniesHouseClient(
        api_key="k", base_url="https://ch.test", transport=httpx.MockTransport(handler)
    )


fake_llm = FakeLLM()
app.dependency_overrides[get_ch_client] = _fake_ch
app.dependency_overrides[get_llm] = lambda: fake_llm
client = TestClient(app)  # no `with`: skip lifespan, so no real clients are built


def test_health() -> None:
    assert client.get("/health").json()["status"] == "ok"


def test_search() -> None:
    resp = client.get("/companies/search", params={"q": "example"})
    assert resp.status_code == 200
    assert resp.json()[0]["company_number"] == "00445790"


def test_snapshot() -> None:
    resp = client.get("/companies/445790")
    assert resp.status_code == 200
    assert resp.json()["profile"]["company_name"] == "EXAMPLE TRADING LIMITED"


def test_invalid_number_is_422() -> None:
    assert client.get("/companies/not-a-number").status_code == 422


def test_unknown_company_is_404() -> None:
    assert client.get("/companies/00000001").status_code == 404


def test_brief_wraps_registry_data_as_untrusted() -> None:
    resp = client.post("/companies/00445790/brief")
    assert resp.status_code == 200
    body = resp.json()
    assert body["brief_markdown"].startswith("## Overview")
    assert fake_llm.last_user is not None
    assert fake_llm.last_user.startswith("<company_data>")
    assert "unmodelled_field" not in fake_llm.last_user
