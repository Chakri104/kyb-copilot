"""Application settings, loaded from environment variables or a .env file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Companies House (free key: https://developer.company-information.service.gov.uk/)
    companies_house_api_key: SecretStr
    companies_house_base_url: str = "https://api.company-information.service.gov.uk"

    # LLM. If anthropic_api_key is unset, the SDK resolves credentials itself
    # (ANTHROPIC_API_KEY in the real environment, or an `ant auth login` profile).
    anthropic_api_key: SecretStr | None = None
    llm_model: str = "claude-opus-5-5"
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"

    # OCR for scanned PDF filings (model chosen by a 3-model comparison; see llm/vision.py)
    ocr_model: str = "claude-haiku-5-5"
    ocr_concurrency: int = 8

    # Local embedding model; changing it requires `make index ARGS=--reindex`
    # and a matching vector(...) size in the chunks table.
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    reranker_model: str = "jinaai/jina-reranker-v1-turbo-en"
    # Retrieval settings chosen by the eval (evals/ask/RESULTS.md, round v1).
    # Override via env vars, e.g. RETRIEVAL_RECENCY=none.
    retrieval_candidates: int = 60  # chunks reranked per question
    retrieval_recency: Literal["none", "boost", "latest_only"] = "latest_only"
    answer_top_k: int = 8  # sources passed to the LLM
    # Downloaded model files. The library's default is a temp folder the OS may clear.
    model_cache_dir: Path = Path("data/models")

    # Postgres + pgvector (used from Phase 2 onwards)
    database_url: str = "postgresql://kyb:kyb@localhost:5432/kyb"

    # Downloaded filings (gitignored)
    document_store_dir: Path = Path("data/documents")

    log_level: str = "INFO"
    # Before a live report, fetch + index the latest iXBRL accounts (services/on_demand.py)
    on_demand_ingest: bool = False
    # Public demo: caps on live (paid) runs per UTC day (services/quota.py). Off locally.
    demo_quota_enabled: bool = False
    demo_daily_limit: int = 20  # all visitors together; ~$0.35 max per report
    demo_per_visitor_limit: int = 3
    demo_visitor_salt: SecretStr = SecretStr("change-me")  # set a random value in production
    # OpenTelemetry: off | console | otlp (see telemetry.py)
    tracing: Literal["off", "console", "otlp"] = "off"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
