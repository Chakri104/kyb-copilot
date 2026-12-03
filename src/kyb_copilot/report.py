"""Command line: run the KYB agent on a company and write its risk report.

Usage: python -m kyb_copilot.report 00445790 [--focus "Who controls the company?"]
Prints the report as Markdown and the agent's trace; saves the full run as JSON
(report, evidence, trace, cost) to data/reports/<number>-<timestamp>.json.
"""

import argparse
import asyncio
import logging
import time
from pathlib import Path

import anthropic

from kyb_copilot.agent import Toolbox, run_agent
from kyb_copilot.agent.render import to_markdown
from kyb_copilot.companies_house import CompaniesHouseClient, normalise_company_number
from kyb_copilot.config import get_settings
from kyb_copilot.db import create_pool
from kyb_copilot.rag.factory import build_retriever
from kyb_copilot.telemetry import setup_tracing

OUT = Path("data/reports")


async def _run(company_number: str, focus: str | None) -> None:
    s = get_settings()
    provider = setup_tracing(s.tracing, "kyb-copilot-cli")
    number = normalise_company_number(company_number)
    pool = create_pool(s.database_url, max_size=4)
    await pool.open()
    ch = CompaniesHouseClient(
        s.companies_house_api_key.get_secret_value(), s.companies_house_base_url
    )
    key = s.anthropic_api_key.get_secret_value() if s.anthropic_api_key else None
    try:
        retriever = await build_retriever(pool, s)
        toolbox = Toolbox(number, ch, retriever, pool, top_k=s.answer_top_k)
        run = await run_agent(
            toolbox,
            anthropic.AsyncAnthropic(api_key=key, max_retries=5),
            model=s.llm_model,
            effort=s.llm_effort,
            focus=focus,
        )
    finally:
        await ch.aclose()
        await pool.close()
        if provider is not None:
            provider.shutdown()

    print(to_markdown(run))
    print("## Trace")
    for st in run.trace:
        if st.kind == "llm":
            u = st.usage or {}
            print(
                f"  turn {st.turn:>2} {st.name:<18} {st.ms:>6} ms  stop={st.stop_reason:<9}"
                f" in={u.get('input_tokens', 0)} cache_r={u.get('cache_read_tokens', 0)}"
                f" cache_w={u.get('cache_write_tokens', 0)} out={u.get('output_tokens', 0)}"
            )
        else:
            arg = ", ".join(f"{k}={v!r}" for k, v in (st.input or {}).items())
            err = " ERROR" if st.is_error else ""
            print(f"          {st.name}({arg}) {st.ms} ms -> {' '.join(st.evidence_ids)}{err}")
    print(
        f"\nstatus={run.status} turns={run.turns} tool_calls={run.tool_calls}"
        f" cost=${run.cost_usd:.3f} latency={run.latency_ms / 1000:.1f}s"
    )
    OUT.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
    path = OUT / f"{number}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(run.model_dump_json(indent=2))  # noqa: ASYNC240
    print(f"saved {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("company_number")
    parser.add_argument("--focus", help="a specific question for the agent to address")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(_run(args.company_number, args.focus))


if __name__ == "__main__":
    main()
