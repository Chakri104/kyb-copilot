# KYB Copilot

An agentic **Know Your Business (KYB) / due-diligence assistant for UK companies**.
Give it a company name or number; it gathers official registry data from Companies House,
reads filings, and produces a cited risk brief that a bank or fintech onboarding analyst
can act on.

![KYB Copilot: a cached Tesco report with one citation's evidence open](docs/img/report-evidence.png)

**Live demo:** [kyb-copilot-demo.fly.dev](https://kyb-copilot-demo.fly.dev) (example: [Tesco report](https://kyb-copilot-demo.fly.dev/#demo=00445790)) ·
**Write-up:** [`docs/WRITEUP.md`](docs/WRITEUP.md): what the evals found and what changed ·
**Dashboard:** [`docs/dashboard.html`](docs/dashboard.html)

| | |
|---|---|
| Agent reports fully correct | **100%** on the 7 tuned cases (baseline 71%); **72%** on 9 held-out companies at first, **89%** after two fixes |
| Prompt-injection attack runs resisted | **12/12** (3 attacks x 2 runs, with and without the scanner) |
| Cost per report | **$0.08-0.33** (mean $0.16) |
| `/ask` median answer time | **16 s** (was 53 s) |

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
- [x] **Phase 2: RAG over filings.** Download accounts (iXBRL preferred, OCR for scanned
      PDFs), structure-aware chunking, local embeddings in pgvector, hybrid search
      (vector + keyword, RRF), cross-encoder reranking, answers with checked citations
- [x] **Phase 3: Evaluation harness.** 52-question golden set plus 26 held-out, with
      human-verified answers, layer-by-layer metrics, judge with a sanity suite, one
      measured improvement round (held-out 54% -> 64% correct, 3x faster)
- [x] **Phase 4: Agent.** Hand-written tool-use loop over 7 tools
      (registry + filing search + iXBRL facts), rule-based registry signals, structured
      cited risk report with code-side checks; agent eval 71% -> 100% on 7 cases x 2
      (`evals/agent/RESULTS.md`)
- [x] **Phase 5: Production hardening.** Prompt-injection attacks in the
      eval and a code-side scanner (agent and /ask); OpenTelemetry tracing (agent run >
      turn > Claude request / tool > retrieval > rerank); paid agent eval gate in CI
      (`.github/workflows/eval.yml`); quality, cost and latency dashboard
      (`make dashboard` -> `docs/dashboard.html`)
- [x] **Phase 6: UI and deployment.**
  - [x] Web UI at `/`: cached example reports, company search, live report with the agent's
        steps streamed as they happen (SSE), clickable evidence ids, the code checks per report
  - [x] Public-demo cost controls: daily caps on live runs (total and per visitor, race-safe
        in Postgres), runs cancelled when the visitor leaves, every run's cost logged
  - [x] Fly.io + Neon deploy (`DEPLOY.md`), models baked into the image
  - [x] Screenshots and write-up (`docs/WRITEUP.md`)
  - [x] Live demo: https://kyb-copilot-demo.fly.dev
  - [x] Held-out agent eval (9 unseen companies): 72% first run; fixes for "limitations
        rated as risks" and miscounting (counts now computed in code) -> 89%
  - [x] On-demand filings: before a live report, the latest accounts are fetched and,
        when digital (iXBRL), parsed and indexed in about a second, with no LLM cost

## Quickstart

```bash
cp .env.example .env        # add your Companies House and Anthropic API keys
make install                # creates .venv and installs dependencies
make test                   # runs the test suite (no network, no API keys needed)
make dev                    # web UI at http://localhost:8000, API docs at /docs
```

Or with Docker: `make up`.

### Endpoints

| Method | Path | What it does |
|---|---|---|
| GET | `/health` | Liveness check |
| GET | `/companies/search?q=...` | Search the register by name |
| GET | `/companies/{number}` | Profile, officers, PSCs and recent filings |
| POST | `/companies/{number}/brief` | LLM-written KYB brief from registry data |
| POST | `/companies/{number}/ask` | Answer a question from the company's filings, with page citations |
| POST | `/companies/{number}/report` | KYB agent: investigates registry + filings, returns a cited risk report with its trace and cost |
| POST | `/companies/{number}/report/stream` | The same run as Server-Sent Events: each step as it finishes, then the report |
| GET | `/demo`, `/demo/{number}` | Cached example reports (no API cost); `/#demo={number}` opens one in the UI |
| GET | `/quota` | Live runs left today for this visitor (public demo only) |

## Evaluation

`evals/ask/` measures the `/ask` flow on 52 questions about Tesco PLC and a micro-entity
bakery, written from five analyst seed questions. 9 of them cannot be answered from the
filings, where the right answer is to say so. Expected answers were taken from the filing
pages and checked by script.

Each answer is graded layer by layer, so a failure says *where* it broke:

| Metric | Graded by | Question it answers |
|---|---|---|
| Answer in 30 candidates / in top 6 | code | Did search find the figure? Did it survive reranking? |
| Fact recall | code | Are the required figures in the answer? |
| Supported | Sonnet 5.5 judge | Any material claim the sources don't support? |
| Says not available | judge | On unanswerable questions, does it decline instead of guessing? |
| Correct | all of the above | Headline pass/fail |

**Baseline: 65.4% ± 9.1% correct.** 91% of failures were retrieval (57% never found,
34% dropped by the reranker), not the LLM, so round 1 targeted search. **v1:** latest
filing first, a faster reranker, more candidates. Held-out (never used for tuning)
53.8% → 63.5% correct, and median latency 53s → 16s, with no guardrail regression. The
correctness gain is within noise; the speed gain is not. Details: `evals/ask/RESULTS.md`.

```bash
make eval                   # full run (~$4, ~35 min); resumes if interrupted
make judge-check            # judge sanity suite: known-bad answers must fail
python -m evals.ask.sweep "recency=boost,top_k=8"   # free retrieval-only experiments
```

The runner hashes its own code, grader and questions and refuses to run after a change
until a human re-approves it (`--approve-harness`), so the yardstick can't move silently.

## Tracing

```bash
docker compose --profile tracing up -d jaeger      # local trace UI on :16686
TRACING=otlp make report C=12485364                # or TRACING=console
```

One report is one trace: `kyb.agent.run` > `kyb.agent.turn` > the Claude SDK's own
`anthropic.messages.create` span (model, tokens) and `kyb.tool.*` > `kyb.retrieve` >
`kyb.rerank` (with lock wait vs compute time). Metadata only by default: prompts and
answers are not exported. Any OTLP backend works via `OTEL_EXPORTER_OTLP_ENDPOINT`.

## Design decisions

- **Provider-neutral LLM interface** (`llm/base.py`): business logic depends on a
  Protocol, so models can be swapped and compared in the eval harness.
- **Registry data is treated as untrusted input**: company and officer names are
  third-party text, so they are wrapped in tags and the system prompt forbids following
  instructions inside them (a prompt-injection defence; tested with planted attacks in
  `evals/agent/attacks.py`).
- **No decisions, only evidence**: the system surfaces risk indicators and follow-up
  checks; approval stays with a human, as regulated firms require.
- **Measure before fixing**: the eval showed the reranker, not the prompt or the model,
  was the bottleneck; guessing would have tuned the wrong layer.
- **The model plans, code guarantees** (`agent/`): standard KYB checks (status,
  overdue filings, strike-off, churn, control changes) are rules in code; the agent must
  report each one, and any it drops is added back and flagged. Every finding cites an
  evidence id (R# registry, S# filing extract, F# iXBRL fact) that code checks was really
  returned by a tool. The strike-off rule came from the agent: it found a pending
  voluntary strike-off in a company the register still showed as "active".
- **Prompt injection, measured then defended** (`agent/guardrails.py`): planted
  instructions in filings and registry fields were resisted by the model 6/6; a
  deterministic scanner adds defence in depth (warns the model, logs the hit, guarantees a
  SUSPECTED_INJECTION flag), checked for false positives on all 3,033 real filing chunks.
- **Agent tools are bound to one company**: no tool takes a company number, so text in a
  filing cannot steer the agent to look up anyone else.
- **Baseline first**: the single-call brief is the baseline the Phase 4 agent must beat
  on the eval set.

## Data

Companies House data is public and available under the Open Government Licence.
