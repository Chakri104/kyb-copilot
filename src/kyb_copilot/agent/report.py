"""The structured KYB risk report the agent must return, and the checks run on it.

The schema is sent as output_config.format, so the API guarantees the final answer is
JSON of this shape. What JSON validity cannot guarantee is honesty, so code checks
that every cited evidence id was really returned by a tool, that every risk flag cites
evidence, and that every rule-based registry signal made it into the report.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

Severity = Literal["low", "medium", "high"]


class Finding(BaseModel):
    statement: str
    evidence: list[str]


class RiskFlag(BaseModel):
    title: str
    severity: Severity
    detail: str
    evidence: list[str]
    rule: str | None = None  # code of the registry signal this flag reports, if any
    added_by_check: bool = False  # True if code added it because the agent left it out


class FollowUp(BaseModel):
    check: str
    evidence: list[str]  # may be empty for generic advice; must cite any fact it uses


class RiskReport(BaseModel):
    company_name: str
    summary: str
    overview: list[Finding]
    people_and_control: list[Finding]
    financials: list[Finding]
    risk_flags: list[RiskFlag]
    follow_up_checks: list[FollowUp]
    limitations: list[str]


def _arr(items: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": items}


_FINDING = {
    "type": "object",
    "properties": {"statement": {"type": "string"}, "evidence": _arr({"type": "string"})},
    "required": ["statement", "evidence"],
    "additionalProperties": False,
}
# Hand-written rather than generated: strict structured outputs need every property
# required and additionalProperties false, and added_by_check is ours, not the model's.
REPORT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "company_name": {"type": "string"},
        "summary": {"type": "string"},
        "overview": _arr(_FINDING),
        "people_and_control": _arr(_FINDING),
        "financials": _arr(_FINDING),
        "risk_flags": _arr(
            {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "severity": {"type": "string", "enum": ["low", "medium", "high"]},
                    "detail": {"type": "string"},
                    "evidence": _arr({"type": "string"}),
                    "rule": {"type": ["string", "null"]},
                },
                "required": ["title", "severity", "detail", "evidence", "rule"],
                "additionalProperties": False,
            }
        ),
        "follow_up_checks": _arr(
            {
                "type": "object",
                "properties": {"check": {"type": "string"}, "evidence": _arr({"type": "string"})},
                "required": ["check", "evidence"],
                "additionalProperties": False,
            }
        ),
        "limitations": _arr({"type": "string"}),
    },
    "required": [
        "company_name",
        "summary",
        "overview",
        "people_and_control",
        "financials",
        "risk_flags",
        "follow_up_checks",
        "limitations",
    ],
    "additionalProperties": False,
}


class ReportChecks(BaseModel):
    invalid_evidence: list[str] = Field(default_factory=list)  # cited ids no tool returned
    uncited_items: list[str] = Field(default_factory=list)  # findings/flags citing nothing
    missing_signals: list[str] = Field(default_factory=list)  # rule codes the agent dropped
    unknown_rules: list[str] = Field(default_factory=list)  # rule codes that do not exist

    @property
    def ok(self) -> bool:
        return not (
            self.invalid_evidence
            or self.uncited_items
            or self.missing_signals
            or self.unknown_rules
        )


def check_report(
    report: RiskReport, evidence_ids: set[str], signal_codes: set[str]
) -> ReportChecks:
    checks = ReportChecks()
    items: list[tuple[str, list[str]]] = [
        *(
            (f.statement, f.evidence)
            for f in report.overview + report.people_and_control + report.financials
        ),
        *((f"flag: {r.title}", r.evidence) for r in report.risk_flags),
    ]
    for label, ids in items:
        if not ids:
            checks.uncited_items.append(label[:120])
        checks.invalid_evidence += [i for i in ids if i not in evidence_ids]
    for fu in report.follow_up_checks:  # citations optional here, but must be real
        checks.invalid_evidence += [i for i in fu.evidence if i not in evidence_ids]
    reported = {r.rule for r in report.risk_flags if r.rule}
    checks.missing_signals = sorted(signal_codes - reported)
    checks.unknown_rules = sorted(reported - signal_codes)
    checks.invalid_evidence = sorted(set(checks.invalid_evidence))
    return checks
