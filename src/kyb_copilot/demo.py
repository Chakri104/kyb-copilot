"""Cached example reports for the public demo: python -m kyb_copilot.demo

Copies agent runs the eval already produced (and graded fully correct) into
src/kyb_copilot/web/demo/<company>.json, so visitors can open a full report
instantly without a paid run. Evidence excerpts are filled from the recorded tool
results, so every citation in a cached report can be clicked and read.
"""

import json
from pathlib import Path

from kyb_copilot.agent import AgentRun

DEMO_DIR = Path(__file__).parent / "web" / "demo"
TRACES = Path(".claude/hillclimb/agent/v2/traces")
RESULTS = TRACES.parent / "results.jsonl"
CASES = ["tesco-report", "bakery-report", "wilko-liquidation", "carillion-liquidation"]


def load(company_number: str) -> AgentRun | None:
    path = DEMO_DIR / f"{company_number}.json"
    return AgentRun.model_validate_json(path.read_text()) if path.exists() else None


def index() -> list[dict[str, object]]:
    out = []
    for path in sorted(DEMO_DIR.glob("*.json")):
        run = AgentRun.model_validate_json(path.read_text())
        out.append(
            {
                "company_number": run.company_number,
                "company_name": run.report.company_name if run.report else run.company_number,
                "flags": len(run.report.risk_flags) if run.report else 0,
                "high": sum(f.severity == "high" for f in run.report.risk_flags)
                if run.report
                else 0,
                "cost_usd": run.cost_usd,
                "latency_s": round(run.latency_ms / 1000),
            }
        )
    return out


def build() -> None:
    graded = {(r["case"], r["rep"]): r["grade"]["correct"] for r in map(json.loads, RESULTS.open())}
    DEMO_DIR.mkdir(parents=True, exist_ok=True)
    for case in CASES:
        rep = next(r for r in (0, 1) if graded.get((case, r)) == 1.0)
        data = json.loads((TRACES / f"{case}_rep{rep}.json").read_text())
        run = AgentRun.model_validate(data["run"])
        for ev in run.evidence:
            ev.excerpt = (data["contents"].get(ev.id) or ev.excerpt or "")[:1200]
        (DEMO_DIR / f"{run.company_number}.json").write_text(run.model_dump_json())
        print(f"{case} rep{rep} -> {run.company_number}.json")


if __name__ == "__main__":
    build()
