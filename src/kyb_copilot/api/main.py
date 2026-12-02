"""FastAPI application: HTTP layer only; logic lives in services/."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from kyb_copilot import __version__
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
from kyb_copilot.rag.embeddings import FastEmbedEmbedder
from kyb_copilot.rag.reranking import FastEmbedReranker
from kyb_copilot.rag.retrieval import HybridRetriever
from kyb_copilot.services.answering import AnswerResult, answer_question
from kyb_copilot.services.briefing import BriefResult, build_company_brief

logger = logging.getLogger("kyb_copilot")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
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
    app.state.pool = create_pool(settings.database_url)
    await app.state.pool.open()
    # Local models load once at startup (a few seconds), not per request.
    embedder, reranker = await asyncio.gather(
        asyncio.to_thread(FastEmbedEmbedder, settings.embedding_model, settings.model_cache_dir),
        asyncio.to_thread(FastEmbedReranker, settings.reranker_model, settings.model_cache_dir),
    )
    app.state.retriever = HybridRetriever(app.state.pool, embedder, reranker)
    yield
    await app.state.ch_client.aclose()
    await app.state.pool.close()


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


CHClient = Annotated[CompaniesHouseClient, Depends(get_ch_client)]
LLM = Annotated[LLMProvider, Depends(get_llm)]
Retriever = Annotated[HybridRetriever, Depends(get_retriever)]


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)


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
        result = await answer_question(number, body.question, retriever, llm)
    except LLMRefusalError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LLMError as exc:
        logger.warning("LLM error: %s", exc)
        raise HTTPException(status_code=503, detail="LLM unavailable") from exc
    logger.info(
        "ask company=%s sources=%d invalid_citations=%d uncited=%d timings=%s",
        number, len(result.sources), len(result.invalid_citations),
        len(result.uncited_statements), result.timings_ms,
    )  # fmt: skip
    return result
