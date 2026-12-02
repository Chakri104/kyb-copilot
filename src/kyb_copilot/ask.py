"""Command line: ask a question about a company's filings.

Usage: python -m kyb_copilot.ask 00445790 "What are the principal risks?" [--sources]
"""

import argparse
import asyncio
import logging

from kyb_copilot.companies_house import normalise_company_number
from kyb_copilot.config import get_settings
from kyb_copilot.db import create_pool
from kyb_copilot.llm.anthropic_provider import AnthropicProvider
from kyb_copilot.llm.pricing import estimate_cost_usd
from kyb_copilot.rag.embeddings import FastEmbedEmbedder
from kyb_copilot.rag.reranking import FastEmbedReranker
from kyb_copilot.rag.retrieval import HybridRetriever
from kyb_copilot.services.answering import answer_question


async def _run(company_number: str, questions: list[str], show_sources: bool) -> None:
    s = get_settings()
    pool = create_pool(s.database_url, max_size=2)
    await pool.open()
    try:
        embedder, reranker = await asyncio.gather(
            asyncio.to_thread(FastEmbedEmbedder, s.embedding_model, s.model_cache_dir),
            asyncio.to_thread(FastEmbedReranker, s.reranker_model, s.model_cache_dir),
        )
        retriever = HybridRetriever(pool, embedder, reranker)
        llm = AnthropicProvider(
            model=s.llm_model,
            effort=s.llm_effort,
            api_key=s.anthropic_api_key.get_secret_value() if s.anthropic_api_key else None,
        )
        for q in questions:
            r = await answer_question(normalise_company_number(company_number), q, retriever, llm)
            cost = estimate_cost_usd(r.model, r.input_tokens, r.output_tokens) or 0.0
            print(f"\n{'=' * 80}\nQ: {q}\n{'-' * 80}\n{r.answer_markdown}\n{'-' * 80}")
            if show_sources:
                for src in r.sources:
                    mark = "cited" if src.cited else "     "
                    print(
                        f"  {src.id} [{mark}] {src.period_end} p{src.pages:<7}"
                        f" rerank {src.rerank_score or 0:6.2f}  {(src.section or '')[:50]}"
                    )
            flags = []
            if r.invalid_citations:
                flags.append(f"INVALID citations {r.invalid_citations}")
            if r.uncited_statements:
                flags.append(f"{len(r.uncited_statements)} uncited statement(s)")
            print(f"  checks: {', '.join(flags) or 'all citations valid, no uncited statements'}")
            print(f"  timings {r.timings_ms} | {r.input_tokens}+{r.output_tokens} tok ~${cost:.3f}")
    finally:
        await pool.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("company_number")
    parser.add_argument("questions", nargs="+")
    parser.add_argument("--sources", action="store_true", help="list retrieved sources")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(_run(args.company_number, args.questions, args.sources))


if __name__ == "__main__":
    main()
