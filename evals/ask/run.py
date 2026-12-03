"""Run the /ask eval: python -m evals.ask.run [--variant baseline] [--reps 1] [--cases id,id]

Calls the real entry point (services.answering.answer_question) with the real retriever
and LLM, records what search returned and what Claude saw, grades each answer, and
writes to .claude/hillclimb/ask/<variant>/:
  results.jsonl        one row per (case, rep), written as each case finishes
  traces/<id>_rep<k>.json  the exact system prompt, sources+question, and answer
  errors.jsonl         attempts that produced nothing scorable (timeouts, API errors,
                       wrong model served, grader crash) - never scored as wrong
Re-running skips (case, rep) pairs already in results.jsonl, so a crash loses nothing.

Harness gate: the runner, grader and cases are hashed; if they changed since the user
last approved them, the run stops until it is re-run with --approve-harness.
"""

import argparse
import asyncio
import hashlib
import json
import math
import statistics
import sys
import time
from pathlib import Path
from typing import Any

from kyb_copilot.config import get_settings
from kyb_copilot.db import create_pool
from kyb_copilot.llm.anthropic_provider import AnthropicProvider
from kyb_copilot.llm.base import LLMError, LLMRefusalError, LLMResponse
from kyb_copilot.llm.pricing import estimate_cost_usd
from kyb_copilot.rag.factory import build_retriever, retrieval_config
from kyb_copilot.rag.retrieval import HybridRetriever, RetrievalResult
from kyb_copilot.services.answering import SYSTEM_PROMPT, answer_question, render_sources

from . import grading

HERE = Path(__file__).parent
CASES = HERE / "cases.jsonl"
FLOW = Path(".claude/hillclimb/ask")
# Held-out set: written before tuning; run only on the baseline and the final winner,
# and its transcripts are never read when choosing changes.
SETS = {
    "dev": (CASES, FLOW),
    "holdout": (HERE / "holdout.jsonl", Path(".claude/hillclimb/ask-holdout")),
}
HARNESS_FILES = [
    HERE / "run.py",
    HERE / "grading.py",
    HERE / "regrade.py",
    CASES,
    HERE / "holdout.jsonl",
]


class RecordingRetriever:
    def __init__(self, inner: HybridRetriever) -> None:
        self.inner = inner
        self.result: RetrievalResult | None = None

    async def retrieve(self, company_number: str, query: str, top_k: int = 6) -> RetrievalResult:
        self.result = await self.inner.retrieve(company_number, query, top_k)
        return self.result


class RecordingLLM:
    def __init__(self, inner: AnthropicProvider) -> None:
        self.inner = inner
        self.user: str | None = None
        self.response: LLMResponse | None = None

    async def complete(self, *, system: str, user: str, max_tokens: int = 16000) -> LLMResponse:
        self.user = user
        self.response = await self.inner.complete(system=system, user=user, max_tokens=max_tokens)
        return self.response


class HarnessError(Exception):
    def __init__(self, failure_class: str, message: str, extra: dict[str, Any] | None = None):
        super().__init__(message)
        self.failure_class = failure_class
        self.extra = extra or {}


def harness_sha() -> str:
    h = hashlib.sha256()
    for p in HARNESS_FILES:
        h.update(p.name.encode() + b"\0" + p.read_bytes())
    return h.hexdigest()


def append(path: Path, row: dict[str, Any]) -> None:
    with path.open("a") as fh:
        fh.write(json.dumps(row, default=str) + "\n")


async def run_case(
    case: dict[str, Any], rep: int, retriever: HybridRetriever, llm: AnthropicProvider,
    judge: grading.Judge, requested_model: str, top_k: int, config: dict[str, object],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:  # fmt: skip
    rec_r, rec_l = RecordingRetriever(retriever), RecordingLLM(llm)
    t0 = time.perf_counter()
    refused = False
    try:
        result = await answer_question(
            case["company_number"], case["question"], rec_r, rec_l, top_k
        )
        answer, stop_reason = result.answer_markdown, result.stop_reason
    except LLMRefusalError:
        refused, answer, stop_reason, result = True, "", "refusal", None
    except LLMError as exc:
        raise HarnessError("serving_error", str(exc)) from exc
    wall = time.perf_counter() - t0

    resp = rec_l.response
    if resp is not None and not resp.model.startswith(requested_model):
        raise HarnessError(
            "served_model_mismatch", f"served by {resp.model}, requested {requested_model}",
            {"model": resp.model, "usage": {"input_tokens": resp.input_tokens,
                                            "output_tokens": resp.output_tokens}},
        )  # fmt: skip
    if rec_r.result is None:
        raise HarnessError("harness_error", "retriever was not called")

    final, cands = rec_r.result.chunks, rec_r.result.candidates
    retrieval = grading.retrieval_metrics(case["evidence"], final, cands)
    retrieval |= grading.context_metrics(case["facts"], final, cands)
    facts = grading.fact_results(answer, case["facts"])
    try:
        verdict = await grading.judge_or_refusal(
            judge, case, render_sources(final), answer, refused
        )
    except Exception as exc:  # grader failure is plumbing, not a model failure
        raise HarnessError("grader_error", f"{type(exc).__name__}: {exc}") from exc

    grade = grading.combine(
        case, facts, verdict, retrieval,
        result.invalid_citations if result else [],
        len(result.uncited_statements) if result else 0,
    )  # fmt: skip
    timings = result.timings_ms if result else rec_r.result.timings_ms
    row = {
        "prompt_id": case["id"],
        "rep": rep,
        "prompt": case["question"],
        "tags": case["tags"],
        "status": "truncated" if stop_reason == "max_tokens" else "ok",
        "stop_reason": stop_reason,
        "grade": grade,
        "explanation": {
            "correct": verdict.explanation,
            "supported": "; ".join(verdict.unsupported_claims) or "all claims supported",
            "minor_claims": "; ".join(verdict.minor_claims or []) or "-",
            "fact_recall": ", ".join(f"{k}: {'yes' if v else 'MISSING'}" for k, v in facts.items()),
        },
        "model": resp.model if resp else None,
        "usage": {"input_tokens": resp.input_tokens if resp else 0,
                  "output_tokens": resp.output_tokens if resp else 0},
        "judge_model": verdict.model,
        "judge_usage": {"input_tokens": verdict.input_tokens,
                        "output_tokens": verdict.output_tokens},
        "latency_s": round(wall, 2),
        "retrieval_s": round(
            (timings.get("vector_ms", 0) + timings.get("keyword_ms", 0)) / 1000, 2
        ),
        "rerank_s": round(timings.get("rerank_ms", 0) / 1000, 2),
        "llm_s": round(timings.get("llm_ms", 0) / 1000, 2),
        "refusal": refused,
        "invalid_citations": result.invalid_citations if result else [],
        "meta": {
            "config": config,
            "company_number": case["company_number"],
            "answerable": case["answerable"],
            "sources": [
                {"period": str(c.made_up_date), "pages": [c.page_start, c.page_end],
                 "section": c.section, "rerank": c.rerank_score} for c in final
            ],
            "uncited_statements": result.uncited_statements if result else [],
        },
    }  # fmt: skip
    trace = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": rec_l.user or "(LLM not called)"},
        {"role": "assistant", "content": answer or "(refused)"},
    ]
    return row, trace


def summarise(rows: list[dict[str, Any]], n_errors: int) -> None:
    ok = [r for r in rows if r["status"] == "ok"]
    if not ok:
        print("no scorable rows")
        return

    def mean(metric: str) -> tuple[float, int]:
        vals = [r["grade"][metric] for r in ok if metric in r["grade"]]
        return (statistics.fmean(vals), len(vals)) if vals else (float("nan"), 0)

    p, n = mean("correct")
    half = 1.96 * math.sqrt(p * (1 - p) / n) if n else float("nan")
    print(f"\nCORRECT: {p:.1%} ± {half:.1%} (95% CI, n={n})  | truncated "
          f"{len(rows) - len(ok)} | errors {n_errors}")  # fmt: skip
    shown = [
        "fact_recall",
        "supported",
        "honest_miss",
        "abstained",
        "context_recall",
        "context_recall_cand",
        "recall_at_6",
        "recall_cand",
        "mrr",
        "citations_valid",
    ]
    for m in shown:
        v, k = mean(m)
        print(f"  {m:<16} {v:6.1%}  (n={k})")
    by_tag: dict[str, list[float]] = {}
    for r in ok:
        by_tag.setdefault(r["tags"][0], []).append(r["grade"]["correct"])
    cats = (f"{t} {statistics.fmean(v):.0%} ({len(v)})" for t, v in sorted(by_tag.items()))
    print("  by category: " + ", ".join(cats))
    cost = sum(
        (estimate_cost_usd(r["model"] or "", **r["usage"]) or 0)
        + (estimate_cost_usd(r["judge_model"], **r["judge_usage"]) or 0)
        for r in rows
    )  # fmt: skip
    lat = sorted(r["latency_s"] for r in ok)
    print(f"  cost ${cost:.2f} total (${cost / len(rows):.3f}/case incl. judge) | latency "
          f"median {statistics.median(lat):.1f}s, max {lat[-1]:.1f}s | rerank median "
          f"{statistics.median(r['rerank_s'] for r in ok):.1f}s")  # fmt: skip


async def main_async(args: argparse.Namespace) -> int:
    cases_file, state_dir = SETS[args.set]
    sha_file = FLOW / "harness.sha256"  # one approval covers both sets
    sha = harness_sha()
    if args.approve_harness:
        FLOW.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240 (startup, before any I/O)
        sha_file.write_text(sha + "\n")
        print(f"harness approved: {sha[:12]}")
    elif not sha_file.exists() or sha_file.read_text().strip() != sha:
        msg = "Harness (runner, grader or cases) changed since it was last approved."
        print(f"{msg}\nReview the change, then re-run with --approve-harness.", file=sys.stderr)
        return 2

    cases = [json.loads(line) for line in cases_file.open()]
    if args.cases:
        wanted = set(args.cases.split(","))
        cases = [c for c in cases if c["id"] in wanted]
    out = state_dir / args.variant
    (out / "traces").mkdir(parents=True, exist_ok=True)
    results, errors = out / "results.jsonl", out / "errors.jsonl"
    done = set()
    if results.exists():
        done = {(r["prompt_id"], r["rep"]) for r in map(json.loads, results.open())}
    todo = [(c, rep) for rep in range(args.reps) for c in cases if (c["id"], rep) not in done]
    print(f"{len(todo)} attempt(s) to run ({len(done)} already done) -> {out}")

    s = get_settings()
    key = s.anthropic_api_key.get_secret_value() if s.anthropic_api_key else None
    pool = create_pool(s.database_url, max_size=4)
    await pool.open()
    try:
        retriever = await build_retriever(pool, s)
        config = {**retrieval_config(s), "llm_model": s.llm_model, "llm_effort": s.llm_effort}
        print(f"config: {config}")
        llm = AnthropicProvider(model=s.llm_model, effort=s.llm_effort, api_key=key)
        judge = grading.Judge(api_key=key)
        sem = asyncio.Semaphore(args.concurrency)

        async def one(case: dict[str, Any], rep: int) -> None:
            async with sem:
                t0 = time.perf_counter()
                try:
                    row, trace = await asyncio.wait_for(
                        run_case(
                            case, rep, retriever, llm, judge, s.llm_model, s.answer_top_k, config
                        ),
                        args.timeout_s,
                    )
                except TimeoutError:
                    append(
                        errors,
                        {
                            "prompt_id": case["id"],
                            "rep": rep,
                            "failure_class": "timeout",
                            "error": f">{args.timeout_s}s",
                        },
                    )
                    print(f"  {case['id']} rep{rep}: TIMEOUT")
                    return
                except HarnessError as exc:
                    append(errors, {"prompt_id": case["id"], "rep": rep,
                                    "failure_class": exc.failure_class, "error": str(exc),
                                    **exc.extra})  # fmt: skip
                    print(f"  {case['id']} rep{rep}: {exc.failure_class}: {exc}")
                    return
                (out / "traces" / f"{case['id']}_rep{rep}.json").write_text(
                    json.dumps(trace, indent=1, ensure_ascii=False)
                )
                append(results, row)
                g = row["grade"]
                print(f"  {case['id']:<9} rep{rep} correct={g['correct']:.0f} "
                      f"facts={g.get('fact_recall', '-')} r@6={g.get('recall_at_6', '-')} "
                      f"({time.perf_counter() - t0:.0f}s)")  # fmt: skip

        await asyncio.gather(*(one(c, r) for c, r in todo))
    finally:
        await pool.close()

    rows = [json.loads(line) for line in results.open()] if results.exists() else []
    n_err = sum(1 for _ in errors.open()) if errors.exists() else 0
    summarise([r for r in rows if r["prompt_id"] in {c["id"] for c in cases}], n_err)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--variant", default="baseline")
    parser.add_argument("--set", choices=sorted(SETS), default="dev")
    parser.add_argument("--reps", type=int, default=1)
    parser.add_argument("--cases", help="comma-separated case ids (default: all)")
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--timeout-s", type=float, default=240)
    parser.add_argument("--approve-harness", action="store_true")
    args = parser.parse_args()
    if args.variant != "baseline" and not args.variant[1:].isdigit():
        parser.error("variant must be 'baseline' or v<N> (the report ignores other names)")
    sys.stdout.reconfigure(line_buffering=True)  # type: ignore[union-attr]
    raise SystemExit(asyncio.run(main_async(args)))


if __name__ == "__main__":
    main()
