"""FastAPI application: HTTP layer only; logic lives in services/."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

import anthropic
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field

from kyb_copilot import __version__, demo
from kyb_copilot.agent import AgentRun, Toolbox, run_agent
from kyb_copilot.agent.loop import Step
from kyb_copilot.companies_house import (
    CompaniesHouseClient,
    CompaniesHouseError,
    CompanyNotFoundError,
    CompanySnapshot,
    InvalidCompanyNumberError,
)
from kyb_copilot.companies_house.client import normalise_company_number
from kyb_copilot.companies_house.models import CompanySearchItem
from kyb_copilot.config import get_settings
from kyb_copilot.db import create_pool
from kyb_copilot.llm import LLMError, LLMProvider, LLMRefusalError
from kyb_copilot.llm.anthropic_provider import AnthropicProvider
from kyb_copilot.rag.factory import build_retriever
from kyb_copilot.rag.retrieval import HybridRetriever
from kyb_copilot.services import quota
from kyb_copilot.services.answering import AnswerResult, answer_question
from kyb_copilot.services.briefing import BriefResult, build_company_brief
from kyb_copilot.services.on_demand import PrepResult, ensure_latest_accounts
from kyb_copilot.storage import LocalDocumentStore
from kyb_copilot.telemetry import setup_tracing, tracer

logger = logging.getLogger("kyb_copilot")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    provider = setup_tracing(settings.tracing, "kyb-copilot-api")
    app.state.ch_client = CompaniesHouseClient(
        api_key=settings.companies_house_api_key.get_secret_value(),
        base_url=settings.companies_house_base_url,
    )
    app.state.llm = AnthropicProvider(
        model=settings.llm_model,
        effort=settings.llm_effort,
        api_key=(
            settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
        ),
    )
    # One shared SDK client for the agent (the provider above wraps its own).
    app.state.anthropic = anthropic.AsyncAnthropic(
        api_key=(
            settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
        ),
        max_retries=5,
    )
    app.state.pool = create_pool(settings.database_url)
    await app.state.pool.open()
    app.state.retriever = await build_retriever(app.state.pool, settings)
    yield
    await app.state.ch_client.aclose()
    await app.state.pool.close()
    if provider is not None:
        provider.shutdown()  # flush spans still in the batch


app = FastAPI(title="KYB Copilot", version=__version__, lifespan=lifespan)
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


def get_ch_client(request: Request) -> CompaniesHouseClient:
    client: CompaniesHouseClient = request.app.state.ch_client
    return client


def get_llm(request: Request) -> LLMProvider:
    llm: LLMProvider = request.app.state.llm
    return llm


def get_retriever(request: Request) -> HybridRetriever:
    retriever: HybridRetriever = request.app.state.retriever
    return retriever


def get_anthropic(request: Request) -> anthropic.AsyncAnthropic:
    client: anthropic.AsyncAnthropic = request.app.state.anthropic
    return client


def get_pool(request: Request) -> AsyncConnectionPool:
    pool: AsyncConnectionPool = request.app.state.pool
    return pool


CHClient = Annotated[CompaniesHouseClient, Depends(get_ch_client)]
LLM = Annotated[LLMProvider, Depends(get_llm)]
Retriever = Annotated[HybridRetriever, Depends(get_retriever)]
Anthropic = Annotated[anthropic.AsyncAnthropic, Depends(get_anthropic)]
Pool = Annotated[AsyncConnectionPool, Depends(get_pool)]


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)


class ReportRequest(BaseModel):
    focus: str | None = Field(default=None, min_length=3, max_length=500)


@app.exception_handler(InvalidCompanyNumberError)
async def _invalid_number(_: Request, exc: InvalidCompanyNumberError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(CompanyNotFoundError)
async def _not_found(_: Request, exc: CompanyNotFoundError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": "Company not found"})


@app.exception_handler(CompaniesHouseError)
async def _upstream(_: Request, exc: CompaniesHouseError) -> JSONResponse:
    logger.warning("Companies House error: %s", exc)
    return JSONResponse(status_code=502, content={"detail": "Companies House unavailable"})


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@app.get("/companies/search")
async def search_companies(
    ch: CHClient,
    q: Annotated[str, Query(min_length=2, max_length=160)],
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> list[CompanySearchItem]:
    return await ch.search_companies(q, limit=limit)


@app.get("/companies/{company_number}")
async def get_company(company_number: str, ch: CHClient) -> CompanySnapshot:
    return await ch.get_snapshot(company_number)


@app.post("/companies/{company_number}/brief")
async def company_brief(company_number: str, ch: CHClient, llm: LLM) -> BriefResult:
    snapshot = await ch.get_snapshot(company_number)
    try:
        result = await build_company_brief(snapshot, llm)
    except LLMRefusalError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LLMError as exc:
        logger.warning("LLM error: %s", exc)
        raise HTTPException(status_code=503, detail="LLM unavailable") from exc
    logger.info(
        "brief company=%s model=%s in=%d out=%d latency_ms=%d",
        result.company_number,
        result.model,
        result.input_tokens,
        result.output_tokens,
        result.latency_ms,
    )
    return result


@app.post("/companies/{company_number}/ask")
async def ask(
    company_number: str,
    body: AskRequest,
    request: Request,
    retriever: Retriever,
    llm: LLM,
    pool: Pool,
) -> AnswerResult:
    number = normalise_company_number(company_number)
    res = await _reserve(request, pool, "ask", number)
    try:
        top_k = get_settings().answer_top_k
        with tracer.start_as_current_span("kyb.ask", attributes={"kyb.company_number": number}):
            result = await answer_question(number, body.question, retriever, llm, top_k)
    except LLMRefusalError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LLMError as exc:
        logger.warning("LLM error: %s", exc)
        raise HTTPException(status_code=503, detail="LLM unavailable") from exc
    finally:
        await quota.finish(pool, res.run_id if res else None, "done", None)
    logger.info(
        "ask company=%s sources=%d invalid_citations=%d uncited=%d timings=%s",
        number,
        len(result.sources),
        len(result.invalid_citations),
        len(result.uncited_statements),
        result.timings_ms,
    )
    return result


@app.post("/companies/{company_number}/report")
async def risk_report(
    company_number: str,
    request: Request,
    ch: CHClient,
    retriever: Retriever,
    client: Anthropic,
    pool: Pool,
    body: ReportRequest | None = None,
) -> AgentRun:
    """Run the KYB agent: it gathers registry and filing evidence, then writes a cited report."""
    s = get_settings()
    toolbox = Toolbox(
        normalise_company_number(company_number), ch, retriever, pool, top_k=s.answer_top_k
    )
    await toolbox.profile()  # 404 / 422 before spending anything on the LLM
    res = await _reserve(request, pool, "report", toolbox.company_number)
    status, cost = "error", None
    await _prepare_filings(toolbox.company_number, ch, pool, retriever)
    try:
        run = await run_agent(
            toolbox,
            client,
            model=s.llm_model,
            effort=s.llm_effort,
            focus=body.focus if body else None,
        )
        status, cost = run.status, run.cost_usd
        return run
    except LLMRefusalError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LLMError as exc:
        logger.warning("LLM error: %s", exc)
        raise HTTPException(status_code=503, detail="LLM unavailable") from exc
    finally:
        await quota.finish(pool, res.run_id if res else None, status, cost)


# ---------------------------------------------------------------- public demo


def _visitor(request: Request) -> str:
    # Behind Fly's proxy the client address is in Fly-Client-IP; locally, the socket peer.
    ip = request.headers.get("fly-client-ip") or (request.client.host if request.client else "")
    return quota.visitor_id(ip, get_settings().demo_visitor_salt.get_secret_value())


async def _reserve(
    request: Request, pool: AsyncConnectionPool, kind: str, number: str
) -> quota.Reservation | None:
    """Take one live-run slot, or refuse with 429. No-op unless the demo quota is on."""
    s = get_settings()
    if not s.demo_quota_enabled:
        return None
    res = await quota.reserve(
        pool, _visitor(request), kind, number, s.demo_daily_limit, s.demo_per_visitor_limit
    )
    if not res.ok:
        raise HTTPException(status_code=429, detail=res.reason)
    return res


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


@app.get("/demo")
async def demo_index() -> list[dict[str, object]]:
    """Cached example reports: free and instant to open."""
    return await asyncio.to_thread(demo.index)


@app.get("/demo/{company_number}")
async def demo_report(company_number: str) -> AgentRun:
    run = await asyncio.to_thread(demo.load, normalise_company_number(company_number))
    if run is None:
        raise HTTPException(status_code=404, detail="No cached report for this company")
    return run


@app.get("/quota")
async def quota_status(request: Request, pool: Pool) -> dict[str, Any]:
    s = get_settings()
    if not s.demo_quota_enabled:
        return {"enabled": False, "remaining_today": None}
    left = await quota.remaining(
        pool, _visitor(request), s.demo_daily_limit, s.demo_per_visitor_limit
    )
    return {"enabled": True, "remaining_today": left, "per_visitor": s.demo_per_visitor_limit}


async def _prepare_filings(
    number: str, ch: CompaniesHouseClient, pool: AsyncConnectionPool, retriever: HybridRetriever
) -> PrepResult | None:
    """Fetch and index the latest iXBRL accounts first, if enabled. Never raises."""
    s = get_settings()
    if not s.on_demand_ingest:
        return None
    store = LocalDocumentStore(s.document_store_dir)
    prep = await ensure_latest_accounts(number, ch, pool, store, retriever.embedder)
    logger.info("on-demand %s: %s (%.1fs)", number, prep.status, prep.seconds)
    return prep


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


@app.post("/companies/{company_number}/report/stream")
async def risk_report_stream(
    company_number: str,
    request: Request,
    ch: CHClient,
    retriever: Retriever,
    client: Anthropic,
    pool: Pool,
    body: ReportRequest | None = None,
) -> StreamingResponse:
    """The agent run as Server-Sent Events: one `step` per model call or tool call as it
    finishes, then `report` (the full AgentRun) or `error`. If the visitor leaves, the run
    is cancelled so it stops spending."""
    s = get_settings()
    toolbox = Toolbox(
        normalise_company_number(company_number), ch, retriever, pool, top_k=s.answer_top_k
    )
    await toolbox.profile()  # 404 / 422 before any cost
    res = await _reserve(request, pool, "report", toolbox.company_number)
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    def on_step(step: Step) -> None:
        queue.put_nowait(_sse("step", step.model_dump(mode="json")))

    async def work() -> None:
        status, cost = "error", None
        try:
            if get_settings().on_demand_ingest:
                queue.put_nowait(
                    _sse("prep", {"status": "running", "detail": "Fetching the latest accounts"})
                )
                prep = await _prepare_filings(toolbox.company_number, ch, pool, retriever)
                if prep:
                    queue.put_nowait(
                        _sse(
                            "prep",
                            {"status": prep.status, "detail": prep.detail, "seconds": prep.seconds},
                        )
                    )
            run = await run_agent(
                toolbox,
                client,
                model=s.llm_model,
                effort=s.llm_effort,
                focus=body.focus if body else None,
                on_step=on_step,
            )
            status, cost = run.status, run.cost_usd
            queue.put_nowait(_sse("report", run.model_dump(mode="json")))
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except LLMError as exc:
            logger.warning("LLM error in stream: %s", exc)
            queue.put_nowait(_sse("error", {"detail": "The model is unavailable; try again."}))
        except Exception:
            logger.exception("report stream failed")
            queue.put_nowait(_sse("error", {"detail": "The report failed; try again."}))
        finally:
            await quota.finish(pool, res.run_id if res else None, status, cost)
            queue.put_nowait(None)

    task = asyncio.create_task(work())

    async def events() -> AsyncIterator[str]:
        try:
            left = res.remaining_today if res else None
            yield _sse("start", {"company_number": toolbox.company_number, "remaining_today": left})
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": keep-alive\n\n"  # the final turn can take ~30s with no events
                    continue
                if item is None:
                    break
                yield item
        finally:
            if not task.done():
                task.cancel()  # the visitor left: stop paying for a report nobody reads

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
