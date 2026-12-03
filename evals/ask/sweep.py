"""Free retrieval sweep on the DEV set: python -m evals.ask.sweep CONFIG [CONFIG ...]

Each CONFIG is comma-separated key=value pairs, e.g.
    recency=boost,candidates=40,reranker=BAAI/bge-reranker-base,top_k=8
Keys: recency (none|boost|latest_only), candidates, reranker (fastembed id or "none"),
top_k. Runs search only - no LLM, no judge, no cost - and reports, over answerable
questions, how often the required figures are in the sources Claude would see.

Reranker scores are cached per (model, question, chunk), so configs sharing candidates
only pay once; reranker speed is measured on uncached calls (seconds per passage).
Never pass the held-out set here: it is for the final confirmation only.
"""

import asyncio
import json
import statistics
import sys
import time
from typing import Any

from kyb_copilot.config import get_settings
from kyb_copilot.db import create_pool
from kyb_copilot.rag.embeddings import FastEmbedEmbedder
from kyb_copilot.rag.reranking import FastEmbedReranker
from kyb_copilot.rag.retrieval import HybridRetriever

from . import grading
from .run import CASES


class CachedReranker:
    def __init__(self, inner: FastEmbedReranker, cache: dict[tuple[str, str, str], float]):
        self.model_name = inner.model_name
        self._inner, self._cache = inner, cache
        self.timed: list[tuple[int, float]] = []  # (passages, seconds) for uncached calls

    async def score(self, query: str, passages: list[str]) -> list[float]:
        missing = [p for p in passages if (self.model_name, query, p) not in self._cache]
        if missing:
            t0 = time.perf_counter()
            scores = await self._inner.score(query, missing)
            self.timed.append((len(missing), time.perf_counter() - t0))
            for p, sc in zip(missing, scores, strict=True):
                self._cache[(self.model_name, query, p)] = sc
        return [self._cache[(self.model_name, query, p)] for p in passages]

    def seconds_per_passage(self) -> float | None:
        n = sum(k for k, _ in self.timed)
        return sum(t for _, t in self.timed) / n if n else None


def parse(spec: str) -> dict[str, Any]:
    cfg: dict[str, Any] = {"recency": "none", "candidates": 30,
                           "reranker": "BAAI/bge-reranker-base", "top_k": 6}  # fmt: skip
    for part in filter(None, spec.split(",")):
        key, value = part.split("=", 1)
        if key not in cfg:
            raise SystemExit(f"unknown key {key!r}")
        cfg[key] = int(value) if key in ("candidates", "top_k") else value
    return cfg


async def main(specs: list[str]) -> None:
    s = get_settings()
    cases = [c for c in map(json.loads, CASES.open()) if c["answerable"]]
    pool = create_pool(s.database_url, max_size=4)
    await pool.open()
    embedder = FastEmbedEmbedder(s.embedding_model, s.model_cache_dir)
    rerankers: dict[str, CachedReranker] = {}
    cache: dict[tuple[str, str, str], float] = {}
    print(f"{len(cases)} answerable dev questions\n")
    print(f"{'config':<72} {'ans@k':>6} {'ans@cand':>8} {'page@k':>6} {'mrr':>5} {'s/q':>5}")
    try:
        for spec in specs:
            cfg = parse(spec)
            reranker = None
            if cfg["reranker"] != "none":
                if cfg["reranker"] not in rerankers:
                    inner = FastEmbedReranker(cfg["reranker"], s.model_cache_dir)
                    rerankers[cfg["reranker"]] = CachedReranker(inner, cache)
                reranker = rerankers[cfg["reranker"]]
            retriever = HybridRetriever(
                pool, embedder, reranker, candidates=cfg["candidates"], recency=cfg["recency"]
            )
            ctx, ctx_c, page, mrr = [], [], [], []
            per_cat: dict[str, list[float]] = {}
            for c in cases:
                r = await retriever.retrieve(c["company_number"], c["question"], cfg["top_k"])
                m = grading.context_metrics(c["facts"], r.chunks, r.candidates)
                rm = grading.retrieval_metrics(c["evidence"], r.chunks, r.candidates)
                ctx.append(m["context_recall"])
                ctx_c.append(m["context_recall_cand"])
                page.append(rm["recall_at_6"])
                mrr.append(rm["mrr"])
                per_cat.setdefault(c["tags"][0], []).append(m["context_recall"])
            spp = reranker.seconds_per_passage() if reranker else 0.0
            est = f"{spp * cfg['candidates']:5.1f}" if spp is not None else "    ?"
            label = ",".join(f"{k}={v}" for k, v in cfg.items())
            print(f"{label:<72} {statistics.fmean(ctx):6.1%} {statistics.fmean(ctx_c):8.1%}"
                  f" {statistics.fmean(page):6.1%} {statistics.fmean(mrr):5.2f} {est}")  # fmt: skip
            print("    " + "  ".join(f"{k} {statistics.fmean(v):.0%}"
                                     for k, v in sorted(per_cat.items())))  # fmt: skip
    finally:
        await pool.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)  # type: ignore[union-attr]
    asyncio.run(main(sys.argv[1:] or [""]))
