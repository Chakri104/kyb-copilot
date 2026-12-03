"""Render an agent run as Markdown for people (the API returns the JSON)."""

from kyb_copilot.agent.loop import AgentRun
from kyb_copilot.agent.report import Finding

_ICON = {"high": "HIGH", "medium": "MED", "low": "LOW"}


def _cite(ids: list[str]) -> str:
    return " " + "".join(f"[{i}]" for i in ids) if ids else ""


def _findings(title: str, items: list[Finding]) -> list[str]:
    return [f"## {title}", *(f"- {f.statement}{_cite(f.evidence)}" for f in items), ""]


def to_markdown(run: AgentRun) -> str:
    if run.report is None:
        return f"# No report ({run.status})\n"
    r = run.report
    order = {"high": 0, "medium": 1, "low": 2}
    lines = [f"# KYB risk report: {r.company_name} ({run.company_number})", "", r.summary, ""]
    lines += ["## Risk flags"]
    for f in sorted(r.risk_flags, key=lambda f: order[f.severity]):
        tag = f" `{f.rule}`" if f.rule else ""
        added = " _(added by rule check)_" if f.added_by_check else ""
        lines.append(
            f"- **{_ICON[f.severity]}** {f.title}{tag}{added}: {f.detail}{_cite(f.evidence)}"
        )
    lines.append("")
    lines += _findings("Overview", r.overview)
    lines += _findings("People and control", r.people_and_control)
    lines += _findings("Financials", r.financials)
    lines += [
        "## Suggested follow-up checks",
        *(f"- {x.check}{_cite(x.evidence)}" for x in r.follow_up_checks),
        "",
    ]
    lines += ["## Limitations", *(f"- {x}" for x in r.limitations), ""]
    lines += ["## Evidence", *(f"- **{e.id}** {e.label}" for e in run.evidence), ""]
    c = run.checks
    if c is not None:
        lines += [
            "## Checks on the agent's report",
            f"- invalid evidence ids: {', '.join(c.invalid_evidence) or 'none'}",
            f"- uncited items: {len(c.uncited_items)}",
            f"- rule signals the agent missed: {', '.join(c.missing_signals) or 'none'}",
            "",
        ]
    return "\n".join(lines)
