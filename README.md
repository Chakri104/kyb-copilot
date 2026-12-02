# KYB Copilot

An agentic **Know Your Business (KYB) / due-diligence assistant for UK companies**.
Give it a company name or number; it gathers official registry data from Companies House,
reads filings, and produces a cited risk brief that a bank or fintech onboarding analyst
can act on.

> Why this problem: KYB checks are slow, manual and regulated. Banks and fintechs
> (business accounts, SME lending, payments onboarding) spend significant analyst time
> per business customer. This project explores how far a well-evaluated GenAI system can
> safely reduce that time, without making approval decisions itself.

## Architecture

```mermaid
flowchart LR
    U[User / UI] --> API[FastAPI]
    API --> SVC[Briefing service / Agent]
    SVC --> CH[Companies House API]
    SVC --> LLM[LLM provider interface]
    LLM --> CL[Claude]
    SVC --> RAG[(Postgres + pgvector<br/>filings & accounts)]
    EVAL[Eval harness] --> SVC
```

## Roadmap

- [x] **Phase 1: Foundations.** Companies House client (async, retries, typed models),
      provider-neutral LLM interface, baseline brief endpoint, Docker, CI, tests
- [ ] **Phase 2: RAG over filings.** Ingest accounts PDFs, chunking, embeddings in pgvector,
      hybrid search (BM25 + vector), reranking, citations
- [ ] **Phase 3: Evaluation harness.** Golden set of 100+ companies/questions, retrieval
      metrics, faithfulness and citation accuracy, LLM-as-judge, eval gate in CI
- [ ] **Phase 4: Agent.** Tool-using agent (registry lookups, officer network, filing
      search), structured risk report, agent-level evals
- [ ] **Phase 5: Production hardening.** Guardrails (prompt-injection, hallucinated
      citations), tracing (OpenTelemetry / Langfuse), caching, cost and latency dashboard
- [ ] **Phase 6: UI and deployment.** Web UI, public demo, write-up

## Quickstart

```bash
cp .env.example .env        # add your Companies House and Anthropic API keys
make install                # creates .venv and installs dependencies
make test                   # runs the test suite (no network, no API keys needed)
make dev                    # http://localhost:8000/docs
```

Or with Docker: `make up`.

### Endpoints

| Method | Path | What it does |
|---|---|---|
| GET | `/health` | Liveness check |
| GET | `/companies/search?q=...` | Search the register by name |
| GET | `/companies/{number}` | Profile, officers, PSCs and recent filings |
| POST | `/companies/{number}/brief` | LLM-written KYB brief from registry data |

## Design decisions

- **Provider-neutral LLM interface** (`llm/base.py`): business logic depends on a
  Protocol, so models can be swapped and compared in the eval harness.
- **Registry data is treated as untrusted input**: company and officer names are
  third-party text, so they are wrapped in tags and the system prompt forbids following
  instructions inside them (a prompt-injection defence, tested in Phase 5).
- **No decisions, only evidence**: the system surfaces risk indicators and follow-up
  checks; approval stays with a human, as regulated firms require.
- **Baseline first**: the single-call brief is the baseline the Phase 4 agent must beat
  on the eval set.

## Data

Companies House data is public and available under the Open Government Licence.
