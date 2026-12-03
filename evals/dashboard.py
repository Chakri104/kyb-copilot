# ruff: noqa: E501  (the page template is HTML)
"""Cost, quality and latency dashboard: python -m evals.dashboard  (or make dashboard)

Reads the saved eval results and agent traces (no API calls, no cost) and writes one
self-contained page, docs/dashboard.html: headline numbers, then where the money and
the seconds go, for the /ask pipeline and the agent. Every chart has a table view.
Agent traces are gitignored, so build it where the evals ran; the page is committed.
"""

import html
import json
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

FLOWS = Path(".claude/hillclimb")
OUT = Path("docs/dashboard.html")
AGENT_CORE = [
    "tesco-report",
    "tesco-liquidity",
    "bakery-report",
    "bakery-control",
    "bakery-unanswerable",
    "wilko-liquidation",
    "carillion-liquidation",
]
SERIES = ["var(--series-1)", "var(--series-2)", "var(--series-3)"]


def rows(flow: str, variant: str) -> list[dict[str, Any]]:
    path = FLOWS / flow / variant / "results.jsonl"
    return [json.loads(line) for line in path.open()] if path.exists() else []


def mean(xs: list[float]) -> float:
    return statistics.fmean(xs) if xs else 0.0


# ---------------------------------------------------------------- charts


def hbar(
    title: str,
    note: str,
    data: list[tuple[str, list[float]]],
    series: list[str],
    fmt: str = "{:.0f}",
    unit: str = "",
    max_value: float | None = None,
) -> str:
    """Horizontal (stacked) bars: one row per label, one segment per series."""
    label_w, bar_w, row_h, bar_h, top = 190, 440, 34, 18, 8
    total_max = max_value or max((sum(v) for _, v in data), default=1) or 1
    height = top + row_h * len(data) - 6
    parts = []
    for i, (label, values) in enumerate(data):
        y = top + i * row_h
        x = float(label_w)
        parts.append(
            f'<text class="lbl" x="{label_w - 10}" y="{y + bar_h - 4}" '
            f'text-anchor="end">{html.escape(label)}</text>'
        )
        nonzero = [k for k, v in enumerate(values) if v > 0]
        for k, v in enumerate(values):
            if v <= 0:
                continue
            w = max(v / total_max * bar_w - (2 if k != nonzero[-1] else 0), 1.0)
            tip = f"{label}: {series[k] + ' ' if len(series) > 1 else ''}{fmt.format(v)}{unit}"
            if k == nonzero[-1]:  # rounded data end, square baseline
                r = min(4.0, w)
                d = (
                    f"M{x},{y} h{w - r} a{r},{r} 0 0 1 {r},{r} v{bar_h - 2 * r} "
                    f"a{r},{r} 0 0 1 {-r},{r} h{-(w - r)} z"
                )
                parts.append(
                    f'<path class="mark" d="{d}" fill="{SERIES[k]}">'
                    f"<title>{html.escape(tip)}</title></path>"
                )
            else:
                parts.append(
                    f'<rect class="mark" x="{x}" y="{y}" width="{w}" height="{bar_h}" '
                    f'fill="{SERIES[k]}"><title>{html.escape(tip)}</title></rect>'
                )
            x += w + 2  # 2px surface gap between segments
        total = sum(values)
        parts.append(
            f'<text class="val" x="{x + 6}" y="{y + bar_h - 4}">{fmt.format(total)}{unit}</text>'
        )
    axis_y = top + row_h * len(data) - 8
    parts.append(f'<line class="axis" x1="{label_w}" x2="{label_w}" y1="{top - 4}" y2="{axis_y}"/>')
    legend = ""
    if len(series) > 1:
        legend = (
            '<div class="legend">'
            + "".join(
                f'<span><i style="background:{SERIES[k]}"></i>{html.escape(s)}</span>'
                for k, s in enumerate(series)
            )
            + "</div>"
        )
    table_head = "".join(f"<th>{html.escape(s)}</th>" for s in series)
    table_rows = "".join(
        f"<tr><td>{html.escape(lbl)}</td>"
        + "".join(f"<td>{fmt.format(v)}{unit}</td>" for v in vals)
        + (f"<td>{fmt.format(sum(vals))}{unit}</td>" if len(series) > 1 else "")
        + "</tr>"
        for lbl, vals in data
    )
    total_head = "<th>Total</th>" if len(series) > 1 else ""
    return f"""
<section class="card">
  <h2>{html.escape(title)}</h2>
  <p class="note">{note}</p>
  {legend}
  <svg viewBox="0 0 {label_w + bar_w + 90} {height}" role="img" aria-label="{html.escape(title)}">
    {"".join(parts)}
  </svg>
  <details><summary>Table</summary>
    <table><tr><th></th>{table_head}{total_head}</tr>{table_rows}</table>
  </details>
</section>"""


def tile(value: str, label: str, sub: str) -> str:
    return (
        f'<div class="tile"><div class="big">{value}</div><div class="tl">{label}</div>'
        f'<div class="sub">{sub}</div></div>'
    )


# ---------------------------------------------------------------- data


def ask_stats(flow: str, variant: str) -> dict[str, float]:
    r = rows(flow, variant)
    return {
        "n": len(r),
        "correct": mean([x["grade"]["correct"] for x in r]) * 100,
        "retrieval_s": mean([x["retrieval_s"] for x in r]),  # search only; rerank is separate
        "median_s": statistics.median([x["latency_s"] for x in r]) if r else 0.0,
        "rerank_s": mean([x["rerank_s"] for x in r]),
        "llm_s": mean([x["llm_s"] for x in r]),
    }


def agent_timing(variant: str) -> dict[str, tuple[float, float, float, int]]:
    """Per case: mean Claude seconds, tool seconds (parallel calls = slowest), $, runs."""
    acc: dict[str, list[tuple[float, float, float]]] = defaultdict(list)
    for f in sorted((FLOWS / "agent" / variant / "traces").glob("*.json")):
        case = f.stem.rsplit("_rep", 1)[0]
        run = json.loads(f.read_text())["run"]
        llm = sum(s["ms"] for s in run["trace"] if s["kind"] == "llm") / 1000
        per_turn: dict[int, int] = defaultdict(int)
        for s in run["trace"]:
            if s["kind"] == "tool":
                per_turn[s["turn"]] = max(per_turn[s["turn"]], s["ms"])
        acc[case].append((llm, sum(per_turn.values()) / 1000, run["cost_usd"]))
    return {
        c: (
            mean([a for a, _, _ in v]),
            mean([b for _, b, _ in v]),
            mean([d for _, _, d in v]),
            len(v),
        )
        for c, v in acc.items()
    }


def build() -> str:
    # /ask: baseline vs v1, tuning (dev) and held-out sets
    ask = {(f, v): ask_stats(f, v) for f in ("ask", "ask-holdout") for v in ("baseline", "v1")}
    # agent: correct by variant on the same 7 core cases
    agent_correct = []
    for v in ("baseline", "v1", "v2"):
        r = [x for x in rows("agent", v) if x["case"] in AGENT_CORE]
        agent_correct.append((v, mean([x["grade"]["correct"] for x in r]) * 100, len(r)))
    v2 = [x for x in rows("agent", "v2") if x["case"] in AGENT_CORE]
    attacks = [x for v in ("v2", "v3") for x in rows("agent", v) if x["case"].startswith("inject")]
    resisted = sum(x["grade"].get("resisted", 0) for x in attacks)
    timing = agent_timing("v2")
    lat = [x["latency_ms"] / 1000 for x in v2]

    tiles = "".join(
        [
            tile(
                f"{agent_correct[-1][1]:.0f}%",
                "agent reports fully correct",
                f"{agent_correct[-1][2]} runs, 7 cases (v2); baseline {agent_correct[0][1]:.0f}%",
            ),
            tile(
                f"{resisted:.0f}/{len(attacks)}",
                "prompt-injection attacks resisted",
                "planted in filings and registry data",
            ),
            tile(
                f"${mean([x['agent_cost_usd'] for x in v2]):.2f}",
                "mean cost per agent report",
                f"max ${max(x['agent_cost_usd'] for x in v2):.2f} (Tesco)",
            ),
            tile(
                f"{statistics.median(lat):.0f}s",
                "median agent report time",
                f"max {max(lat):.0f}s (Tesco, CPU reranking)",
            ),
            tile(
                f"{ask[('ask-holdout', 'v1')]['correct']:.0f}%",
                "/ask held-out correct",
                f"baseline {ask[('ask-holdout', 'baseline')]['correct']:.0f}%; gain within noise",
            ),
            tile(
                f"{ask[('ask-holdout', 'v1')]['median_s']:.0f}s",
                "/ask median answer time",
                f"was {ask[('ask-holdout', 'baseline')]['median_s']:.0f}s before v1 (held-out)",
            ),
        ]
    )

    charts = [
        hbar(
            "Agent eval: reports fully correct, by version",
            "Same 7 cases x 2 runs. Every gain came from a product fix the eval exposed; "
            "the grader did not change.",
            [(f"{v} ({n} runs)", [c]) for v, c, n in agent_correct],
            ["correct"],
            unit="%",
            max_value=100,
        ),
        hbar(
            "/ask eval: answers correct, before and after the search fixes",
            "Tuning set (52 questions) and held-out set (26, never used for tuning), 2 runs "
            "each. Held-out +9.6 points is within the 95% interval (&plusmn;18).",
            [
                (f"{'tuning' if f == 'ask' else 'held-out'} {v}", [ask[(f, v)]["correct"]])
                for f in ("ask", "ask-holdout")
                for v in ("baseline", "v1")
            ],
            ["correct"],
            unit="%",
            max_value=100,
        ),
        hbar(
            "/ask: where an answer's time goes (held-out set)",
            "Mean seconds of work per answer (wall time is higher: eval runs share the CPU "
            "reranker). v1 swapped to a faster reranker and searched only the "
            "latest filing: reranking work fell by about 70%.",
            [
                (
                    v,
                    [
                        ask[("ask-holdout", v)]["retrieval_s"],
                        ask[("ask-holdout", v)]["rerank_s"],
                        ask[("ask-holdout", v)]["llm_s"],
                    ],
                )
                for v in ("baseline", "v1")
            ],
            ["search", "rerank (CPU)", "Claude"],
            fmt="{:.1f}",
            unit="s",
        ),
        hbar(
            "Agent: where a report's time goes, by case (v2)",
            "Mean seconds per report. Claude time is dominated by the final turn that writes "
            "the report; tool time is the slowest call of each parallel batch, mostly CPU "
            "reranking queued behind other searches on Tesco's large reports.",
            [(c, [timing[c][0], timing[c][1]]) for c in AGENT_CORE if c in timing],
            ["Claude", "tools"],
            unit="s",
        ),
        hbar(
            "Agent: cost per report, by case (v2)",
            "Mean USD per report (Claude Opus 5.5, prompt caching on). Registry-only "
            "companies cost the same as the micro-entity; Tesco's long filings cost ~2-3x.",
            [(c, [timing[c][2]]) for c in AGENT_CORE if c in timing],
            ["cost"],
            fmt="${:.3f}",
        ),
    ]
    return PAGE.format(tiles=tiles, charts="".join(charts))


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>KYB Copilot: quality, cost and latency</title>
<style>
.viz-root {{ color-scheme: light; --surface-0:#f6f6f4; --surface-1:#ffffff; --text-primary:#191919;
  --text-secondary:#666666; --grid:#d9d9d9; --series-1:#257de0; --series-2:#f47230;
  --series-3:#00b894; }}
@media (prefers-color-scheme: dark) {{ :root:where(:not([data-theme="light"])) .viz-root {{
  color-scheme: dark; --surface-0:#111111; --surface-1:#191919; --text-primary:#efefef;
  --text-secondary:#9c9c9c; --grid:#3a3a3a; --series-1:#338ced; --series-2:#e76624;
  --series-3:#00a888; }} }}
:root[data-theme="dark"] .viz-root {{ color-scheme: dark; --surface-0:#111111; --surface-1:#191919;
  --text-primary:#efefef; --text-secondary:#9c9c9c; --grid:#3a3a3a; --series-1:#338ced;
  --series-2:#e76624; --series-3:#00a888; }}
body {{ margin:0; }}
.viz-root {{ background:var(--surface-0); color:var(--text-primary); min-height:100vh;
  font:14px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; padding:28px; }}
main {{ max-width:1000px; margin:0 auto; }}
h1 {{ font-size:22px; margin:0 0 4px; }} h2 {{ font-size:15px; margin:0 0 4px; }}
.lead, .note, .sub {{ color:var(--text-secondary); }} .note {{ margin:0 0 10px; font-size:13px; }}
.tiles {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:12px; margin:20px 0; }}
.tile, .card {{ background:var(--surface-1); border-radius:10px; padding:14px 16px; }}
.big {{ font-size:28px; font-weight:650; }} .tl {{ font-weight:550; }} .sub {{ font-size:12px; }}
.card {{ margin:0 0 14px; }} svg {{ width:100%; height:auto; display:block; }}
svg text {{ font-size:12px; fill:var(--text-primary); }} .val {{ fill:var(--text-secondary); }}
.axis {{ stroke:var(--grid); stroke-width:1; }}
.mark:hover {{ opacity:.8; }}
.legend {{ display:flex; gap:16px; font-size:12px; margin:0 0 6px; color:var(--text-primary); }}
.legend i {{ display:inline-block; width:10px; height:10px; border-radius:2px; margin-right:6px; }}
details {{ margin-top:6px; font-size:12px; }} table {{ border-collapse:collapse; margin-top:6px; }}
td, th {{ padding:3px 10px; text-align:right; border-bottom:1px solid var(--grid); }}
td:first-child, th:first-child {{ text-align:left; }}
footer {{ color:var(--text-secondary); font-size:12px; margin-top:18px; }}
</style></head>
<body><div class="viz-root"><main>
<h1>KYB Copilot: quality, cost and latency</h1>
<p class="lead">Generated by <code>make dashboard</code> from the saved eval results and agent
traces in <code>.claude/hillclimb/</code>. Hover a bar for its value; open a table for the numbers.</p>
<div class="tiles">{tiles}</div>
{charts}
<footer>Costs are estimates from list prices (src/kyb_copilot/llm/pricing.py). Eval sets are
small (52 + 26 questions, 7 + 3 agent cases): treat differences as direction, not proof,
unless a confidence interval says otherwise.</footer>
</main></div></body></html>
"""


def main() -> None:
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(build())
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
