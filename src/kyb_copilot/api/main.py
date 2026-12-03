"""FastAPI application: HTTP layer only; logic lives in services/."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

import anthropic
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field

from kyb_copilot import __version__
from kyb_copilot.agent import AgentRun, Toolbox, run_agent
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
from kyb_copilot.services.answering import AnswerResult, answer_question
from kyb_copilot.services.briefing import BriefResult, build_company_brief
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
    company_number: str, body: AskRequest, retriever: Retriever, llm: LLM
) -> AnswerResult:
    number = normalise_company_number(company_number)
    try:
        top_k = get_settings().answer_top_k
        with tracer.start_as_current_span("kyb.ask", attributes={"kyb.company_number": number}):
            result = await answer_question(number, body.question, retriever, llm, top_k)
    except LLMRefusalError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LLMError as exc:
        logger.warning("LLM error: %s", exc)
        raise HTTPException(status_code=503, detail="LLM unavailable") from exc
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
    try:
        return await run_agent(
            toolbox,
            client,
            model=s.llm_model,
            effort=s.llm_effort,
            focus=body.focus if body else None,
        )
    except LLMRefusalError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LLMError as exc:
        logger.warning("LLM error: %s", exc)
        raise HTTPException(status_code=503, detail="LLM unavailable") from exc
