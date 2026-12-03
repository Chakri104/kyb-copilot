# /ask eval results

| Round | Change | Dev correct (52x2) | Held-out correct (26x2) | Answer reaches LLM (held-out) | Median latency | $/answer |
|---|---|---|---|---|---|---|
| baseline | bge-reranker-base, 30 candidates, all filings, 6 sources | 65.4% ± 9.1 | 53.8% ± 13.5 | 40.5% | 41s / 53s | $0.041 |
| **v1 (adopted)** | tie-break fix; latest filing unless a period is named; jina-reranker-v1-turbo, 60 candidates, 8 sources | **69.2%** | **63.5%** | **64.3%** | **13s / 16s** | $0.042 |

Paired change in correct (95% CI): dev **+3.8 ± 10.7** points, held-out **+9.6 ± 18.0** points.
Both intervals include zero: the correctness gain is **directional, not proven**. Clear wins:
- 3x faster answers (reranking 33s -> 6s median)
- held-out answer-in-candidates 59.5% -> 95.2%
No guardrail regressed: declining unanswerable questions 100%, valid citations 100%, supported claims held.

How v1 was chosen: a free retrieval-only sweep of 10 configs on the dev set (`python -m evals.ask.sweep`),
scored by whether the required figures reach the LLM. The held-out set was written before tuning and run
only on the baseline and v1. Its answers were never read when choosing changes.

Open lead for the next round: most regressions (per-03, per-04, cmp-04, plus two held-out cases) are
questions naming a specific year. Those still search every filing, and the smaller reranker is weaker
when years compete. Restricting to the named year's filing is the next candidate.
