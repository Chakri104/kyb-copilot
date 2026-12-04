import httpx
import pytest
from fastapi.testclient import TestClient

from kyb_copilot.api.main import app, get_ch_client, get_llm, get_pool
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
app.dependency_overrides[get_pool] = lambda: None  # only used by the demo quota, off in tests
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


class FakeRetriever:
    async def retrieve(self, company_number: str, query: str, top_k: int = 6):  # type: ignore[no-untyped-def]
        import datetime as dt

        from kyb_copilot.rag.retrieval import RetrievalResult, RetrievedChunk

        chunk = RetrievedChunk(
            1, 1, dt.date(2026, 2, 28), 44, 44, "Risks", "Competition.", 0.1, 5.0
        )
        return RetrievalResult([chunk], [1], [1], {"vector_ms": 1})


class CitingLLM(FakeLLM):
    async def complete(self, *, system: str, user: str, max_tokens: int = 16000) -> LLMResponse:
        self.last_user = user
        return LLMResponse("Competition is the main risk [S1]. Also [S7].", "fake", 10, 5, 1)


def test_ask_returns_answer_with_checked_citations() -> None:
    from kyb_copilot.api.main import get_retriever

    app.dependency_overrides[get_retriever] = FakeRetriever
    app.dependency_overrides[get_llm] = CitingLLM
    try:
        resp = client.post("/companies/445790/ask", json={"question": "What are the risks?"})
    finally:
        app.dependency_overrides[get_llm] = lambda: fake_llm
    assert resp.status_code == 200
    body = resp.json()
    assert body["company_number"] == "00445790"
    assert body["sources"][0]["cited"] is True
    assert body["invalid_citations"] == ["S7"]


def test_ask_validates_question_length() -> None:
    resp = client.post("/companies/00445790/ask", json={"question": "?"})
    assert resp.status_code == 422


def test_report_unknown_company_404_before_llm() -> None:
    from kyb_copilot.api.main import get_anthropic, get_retriever

    called = []
    app.dependency_overrides[get_anthropic] = lambda: called.append(1)
    app.dependency_overrides[get_retriever] = lambda: None
    try:
        resp = client.post("/companies/99999999/report")
    finally:
        for dep in (get_anthropic, get_retriever):
            app.dependency_overrides.pop(dep)
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Company not found"}


def test_demo_reports_are_served() -> None:
    listing = client.get("/demo").json()
    assert {d["company_number"] for d in listing} >= {"00445790", "12485364"}
    run = client.get("/demo/12485364").json()
    assert run["report"]["risk_flags"] and run["evidence"][0]["excerpt"]
    assert client.get("/demo/99999999").status_code == 404


def test_index_page_is_served() -> None:
    resp = client.get("/")
    assert resp.status_code == 200 and "KYB Copilot" in resp.text


def test_report_stream_sends_steps_then_report(monkeypatch: pytest.MonkeyPatch) -> None:
    """SSE contract the web UI relies on: start, one step per agent step, then report."""
    import json

    from kyb_copilot import demo
    from kyb_copilot.api import main
    from kyb_copilot.api.main import get_anthropic, get_retriever

    cached = demo.load("12485364")
    assert cached is not None

    async def fake_run_agent(toolbox, client, *, on_step=None, **_):  # type: ignore[no-untyped-def]
        for step in cached.trace[:3]:
            on_step(step)
        return cached

    monkeypatch.setattr(main, "run_agent", fake_run_agent)
    app.dependency_overrides[get_anthropic] = lambda: None
    app.dependency_overrides[get_retriever] = lambda: None
    try:
        resp = client.post("/companies/00445790/report/stream")
    finally:
        for dep in (get_anthropic, get_retriever):
            app.dependency_overrides.pop(dep)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    events = [b.split("\n") for b in resp.text.strip().split("\n\n")]
    names = [e[0].removeprefix("event: ") for e in events]
    assert names == ["start", "step", "step", "step", "report"]
    report = json.loads(events[-1][1].removeprefix("data: "))
    assert report["report"]["risk_flags"]


def test_report_stream_fetches_filings_first_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    from kyb_copilot import demo
    from kyb_copilot.api import main
    from kyb_copilot.api.main import get_anthropic, get_retriever
    from kyb_copilot.config import get_settings
    from kyb_copilot.services.on_demand import PrepResult

    cached = demo.load("12485364")
    calls: list[str] = []

    async def fake_prepare(number, ch, pool, retriever):  # type: ignore[no-untyped-def]
        calls.append(number)
        return PrepResult("indexed", "Downloaded and indexed the latest accounts", None, 2, 0.8)

    async def fake_run_agent(toolbox, client, **_):  # type: ignore[no-untyped-def]
        assert calls, "filings must be fetched before the agent starts"
        return cached

    monkeypatch.setattr(get_settings(), "on_demand_ingest", True)
    monkeypatch.setattr(main, "_prepare_filings", fake_prepare)
    monkeypatch.setattr(main, "run_agent", fake_run_agent)
    app.dependency_overrides[get_anthropic] = lambda: None
    app.dependency_overrides[get_retriever] = lambda: None
    try:
        resp = client.post("/companies/00445790/report/stream")
    finally:
        for dep in (get_anthropic, get_retriever):
            app.dependency_overrides.pop(dep)
    names = [b.split("\n")[0].removeprefix("event: ") for b in resp.text.strip().split("\n\n")]
    assert names == ["start", "prep", "prep", "report"]
    assert calls == ["00445790"]
