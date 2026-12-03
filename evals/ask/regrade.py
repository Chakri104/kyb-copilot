"""Re-grade saved answers after a grader change: python -m evals.ask.regrade [--variant baseline]

The answers in traces/ are kept; only grading is redone. Retrieval is re-run (local and
deterministic) to rebuild the candidate list, and the script asserts it returns the same
sources the answer was written from; any mismatch is reported and that row is left as is.
The previous results file is kept as results.<timestamp>.jsonl.
"""

import argparse
import asyncio
import json
import re
import sys
import time
from typing import Any

from kyb_copilot.config import get_settings
from kyb_copilot.db import create_pool
from kyb_copilot.rag.embeddings import FastEmbedEmbedder
from kyb_copilot.rag.reranking import FastEmbedReranker
from kyb_copilot.rag.retrieval import HybridRetriever, RetrievalResult

from . import grading
from .run import CASES, FLOW, harness_sha, summarise


async def main_async(variant: str) -> int:
    sha_file = FLOW / "harness.sha256"
    if not sha_file.exists() or sha_file.read_text().strip() != harness_sha():
        print("Harness changed since last approval: run evals.ask.run --approve-harness "
              "(with --cases <one id>) first.", file=sys.stderr)  # fmt: skip
        return 2
    out = FLOW / variant
    results = out / "results.jsonl"
    rows = [json.loads(line) for line in results.open()]
    cases = {c["id"]: c for c in map(json.loads, CASES.open())}

    s = get_settings()
    key = s.anthropic_api_key.get_secret_value() if s.anthropic_api_key else None
    pool = create_pool(s.database_url, max_size=4)
    await pool.open()
    try:
        embedder, reranker = await asyncio.gather(
            asyncio.to_thread(FastEmbedEmbedder, s.embedding_model, s.model_cache_dir),
            asyncio.to_thread(FastEmbedReranker, s.reranker_model, s.model_cache_dir),
        )
        retriever = HybridRetriever(pool, embedder, reranker)
        judge = grading.Judge(api_key=key)
        retrievals: dict[str, RetrievalResult] = {}
        for cid in sorted({r["prompt_id"] for r in rows}):
            c = cases[cid]
            retrievals[cid] = await retriever.retrieve(c["company_number"], c["question"])
        sem = asyncio.Semaphore(6)

        async def regrade(row: dict[str, Any]) -> dict[str, Any]:
            case, ret = cases[row["prompt_id"]], retrievals[row["prompt_id"]]
            now = [{"period": str(c.made_up_date), "pages": [c.page_start, c.page_end]}
                   for c in ret.chunks]  # fmt: skip
            then = [{"period": x["period"], "pages": x["pages"]} for x in row["meta"]["sources"]]
            if now != then:
                print(f"  {row['prompt_id']} rep{row['rep']}: retrieval differs - left as is")
                return row
            trace = json.loads((out / "traces" / f"{row['prompt_id']}_rep{row['rep']}.json")
                               .read_text())  # fmt: skip
            m = re.search(r"<sources>.*</sources>", trace[1]["content"], re.S)
            answer = trace[2]["content"] if not row["refusal"] else ""
            retrieval = grading.retrieval_metrics(case["evidence"], ret.chunks, ret.candidates)
            retrieval |= grading.context_metrics(case["facts"], ret.chunks, ret.candidates)
            facts = grading.fact_results(answer, case["facts"])
            async with sem:
                verdict = await grading.judge_or_refusal(
                    judge, case, m.group(0) if m else "", answer, row["refusal"]
                )
            grade = grading.combine(
                case, facts, verdict, retrieval, row["invalid_citations"],
                len(row["meta"]["uncited_statements"]),
            )  # fmt: skip
            return {
                **row,
                "grade": grade,
                "explanation": {
                    "correct": verdict.explanation,
                    "supported": "; ".join(verdict.unsupported_claims) or "all claims supported",
                    "minor_claims": "; ".join(verdict.minor_claims or []) or "-",
                    "fact_recall": ", ".join(
                        f"{k}: {'yes' if v else 'MISSING'}" for k, v in facts.items()
                    ),
                },
                "judge_model": verdict.model,
                "judge_usage": {
                    "input_tokens": verdict.input_tokens,
                    "output_tokens": verdict.output_tokens,
                },  # fmt: skip
                "meta": {**row["meta"], "regraded_with": harness_sha()[:12]},
            }

        new_rows = await asyncio.gather(*(regrade(r) for r in rows))
    finally:
        await pool.close()

    results.rename(out / f"results.{time.strftime('%Y%m%d-%H%M%S')}.jsonl")
    tmp = out / "results.jsonl.tmp"
    tmp.write_text("".join(json.dumps(r, default=str) + "\n" for r in new_rows))
    tmp.rename(results)
    errors = out / "errors.jsonl"
    summarise(new_rows, sum(1 for _ in errors.open()) if errors.exists() else 0)
    changed = [(o["prompt_id"], o["rep"], o["grade"]["correct"], n["grade"]["correct"])
               for o, n in zip(rows, new_rows, strict=True)
               if o["grade"]["correct"] != n["grade"]["correct"]]  # fmt: skip
    print(f"\n{len(changed)} verdict(s) changed: " + ", ".join(
        f"{c}/rep{r} {a:.0f}->{b:.0f}" for c, r, a, b in changed))  # fmt: skip
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--variant", default="baseline")
    args = parser.parse_args()
    sys.stdout.reconfigure(line_buffering=True)  # type: ignore[union-attr]
    raise SystemExit(asyncio.run(main_async(args.variant)))


if __name__ == "__main__":
    main()
