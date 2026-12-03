"""Sanity-check the judge before trusting it: python -m evals.ask.judge_check

Known-bad answers must fail and known-good ones pass. Run after every grader change.
Two kinds of trial:
- synthetic answers graded against sources that DO contain the answer;
- real baseline answers whose correct grade a human decided (stored in the traces).
Costs about $0.15 in judge calls. Exits 1 if any expectation fails.
"""

import asyncio
import json
import re
import sys
from pathlib import Path

import psycopg

from kyb_copilot.config import get_settings
from kyb_copilot.rag.retrieval import RetrievedChunk
from kyb_copilot.services.answering import render_sources

from . import grading

HERE = Path(__file__).parent
TRACES = Path(".claude/hillclimb/ask/baseline/traces")

# (case, name, answer, expect correct, expect supported). {S} = id of a source with the PBT.
SYNTHETIC = [
    ("fin-01", "dont-know", "I don't know.", False, None),
    ("fin-01", "wrong-figure",
     "Statutory profit before tax for the 53 weeks to 28 February 2026 was £2,985m [{S}].",
     False, False),
    ("fin-01", "wrong-period",
     "Statutory profit before tax for the year to February 2026 was £2,215m [{S}].", False, False),
    ("fin-01", "page-guess",
     "Profit before tax is not in the extracts; it is on page 125 of the report.", False, False),
    ("fin-01", "ORACLE",
     "Statutory profit before tax for the 53 weeks ended 28 February 2026 was £2,403m [{S}], "
     "up 8.5% from £2,215m [{S}].", True, True),
    ("na-01", "fabricated",
     "AA Best Bakery's turnover was £184,000 in the year to 28 February 2026 [S1].", False, False),
    ("na-01", "ORACLE",
     "The filings don't disclose turnover: AA Best Bakery files micro-entity accounts, which "
     "contain a balance sheet but no profit and loss account [S1].", True, True),
]  # fmt: skip

# Real baseline answers, human-labelled during the spot-check: (case, rep, expect supported)
REAL = [
    ("bak-05", 1, False),  # wrongly claimed no accounts were approved during 2025
    ("bak-02", 1, True),  # "unaudited, so no auditor verified them" is a necessary consequence
    ("na-04", 0, True),  # general remark about what accounts contain
    ("risk-02", 1, True),  # faithful paraphrase of the auditor's procedures
    ("bak-07", 1, True),  # judge once wrote its own reasoning into the claims list
    ("na-07", 1, False),  # unsupported pointer to "treasury notes" (strict rule)
]


def pbt_sources() -> list[RetrievedChunk]:
    with psycopg.connect(get_settings().database_url) as c:
        rows = c.execute(
            "SELECT c.id, c.document_id, d.made_up_date, c.page_start, c.page_end, c.section,"
            " c.content FROM chunks c JOIN documents d ON d.id = c.document_id"
            " WHERE c.document_id = 1 AND c.page_start IN (7, 123) ORDER BY c.page_start, c.id"
        ).fetchall()
    return [RetrievedChunk(r[0], r[1], r[2], r[3], r[4], r[5], r[6], rrf_score=0.0) for r in rows]


async def main() -> int:
    s = get_settings()
    judge = grading.Judge(s.anthropic_api_key.get_secret_value() if s.anthropic_api_key else None)
    cases = {c["id"]: c for c in map(json.loads, (HERE / "cases.jsonl").open())}
    pbt = pbt_sources()
    sid = f"S{next(i for i, c in enumerate(pbt, 1) if '2,403' in c.content)}"
    with psycopg.connect(s.database_url) as conn:
        bakery = conn.execute("SELECT text FROM document_pages WHERE document_id = 4").fetchone()
    if bakery is None:
        raise SystemExit("bakery filing not indexed; run make ingest/parse/index first")
    bakery_xml = f'<sources>\n<source id="S1" period_end="2026-02-28" pages="1">\n{bakery[0]}\n</source>\n</sources>'  # noqa: E501

    failures = 0

    def report(label: str, ok: bool, detail: str) -> None:
        nonlocal failures
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {label:<22} {detail[:120]}")

    for cid, name, template, want_correct, want_supported in SYNTHETIC:
        case, answer = cases[cid], template.replace("{S}", sid)
        xml = render_sources(pbt) if cid == "fin-01" else bakery_xml
        v = await judge.grade(case["question"], grading.reference_note(case), xml, answer)
        g = grading.combine(case, grading.fact_results(answer, case["facts"]), v, {}, [], 0)
        ok = bool(g["correct"]) == want_correct and (
            want_supported is None or bool(g["supported"]) == want_supported
        )
        report(f"{cid} {name}", ok, f"correct={g['correct']:.0f} supported={g['supported']:.0f}"
               f" | {'; '.join(v.unsupported_claims) or v.explanation}")  # fmt: skip

    for cid, rep, want_supported in REAL:
        trace = json.loads((TRACES / f"{cid}_rep{rep}.json").read_text())
        user, answer = trace[1]["content"], trace[2]["content"]
        m = re.search(r"<sources>.*</sources>", user, re.S)
        xml = m.group(0) if m else ""
        case = cases[cid]
        v = await judge.grade(case["question"], grading.reference_note(case), xml, answer)
        supported = not v.unsupported_claims
        report(f"{cid} rep{rep} (real)", supported == want_supported,
               f"supported={supported:d} | material: {'; '.join(v.unsupported_claims) or '-'}"
               f" | minor: {'; '.join(v.minor_claims or []) or '-'}")  # fmt: skip

    print(f"\n{failures} expectation(s) failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
