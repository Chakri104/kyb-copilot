"""Rule-based registry risk signals: plain code, no LLM.

These are the checks a KYB analyst runs on every company. Computing them in code means
they are exact, cheap and testable, and the agent cannot forget one: after the agent
writes its report, every signal found here must appear in it (see agent/loop.py).
The LLM's job is to explain and investigate them, not to detect them.
"""

import datetime as dt
from typing import Literal

from pydantic import BaseModel

from kyb_copilot.companies_house.models import CompanySnapshot

Severity = Literal["low", "medium", "high"]

UK = {
    "united kingdom",
    "uk",
    "england",
    "wales",
    "scotland",
    "northern ireland",
    "great britain",
    "england & wales",
    "england and wales",
    "britain",
}


class Signal(BaseModel):
    code: str  # stable id, e.g. ACCOUNTS_OVERDUE
    severity: Severity
    title: str
    detail: str


def _years(a: dt.date, b: dt.date) -> float:
    return (b - a).days / 365.25


def _is_director(role: str | None) -> bool:
    r = (role or "").lower()
    return "director" in r or r.endswith("member")  # LLP members act as directors


# Strike-off: a first Gazette notice (GAZ1 compulsory, GAZ1(A) voluntary) or a
# voluntary application (DS01) starts it; DISS40 (filings brought up to date) or DS02
# (application withdrawn) ends it. Found by the agent in the filing history of a
# company the register still showed as "active", then made a rule.
_STRIKE_OFF_START = {"GAZ1", "GAZ1(A)", "DS01"}
_STRIKE_OFF_END = {"DISS40", "DS02"}


def _strike_off_signals(snap: CompanySnapshot) -> list[Signal]:
    detail = (snap.profile.company_status_detail or "").replace("-", " ")
    dated = [f for f in snap.filings if f.date and f.type]
    starts = [f for f in dated if f.type in _STRIKE_OFF_START]
    ends = [f for f in dated if f.type in _STRIKE_OFF_END]
    out = []
    last_start = max(starts, key=lambda f: f.date or dt.date.min, default=None)
    last_end = max((f.date for f in ends if f.date), default=None)
    if last_start and last_start.date and (last_end is None or last_end < last_start.date):
        kind = "voluntary" if last_start.type in ("DS01", "GAZ1(A)") else "compulsory"
        out.append(
            Signal(
                code="STRIKE_OFF_PENDING",
                severity="high",
                title=f"{kind.capitalize()} strike-off in progress",
                detail=f"{last_start.type} filed {last_start.date} and not withdrawn or "
                "discontinued since: the company may soon be dissolved.",
            )
        )
    elif "strike off" in detail:  # the register's own status detail
        out.append(
            Signal(
                code="STRIKE_OFF_PENDING",
                severity="high",
                title="Strike-off proposed",
                detail=f"Register status detail: {snap.profile.company_status_detail}.",
            )
        )
    compulsory = sorted(str(f.date) for f in dated if f.type == "GAZ1")
    if compulsory:
        out.append(
            Signal(
                code="COMPULSORY_STRIKE_OFF_HISTORY",
                severity="medium",
                title=f"{len(compulsory)} compulsory strike-off notice(s) on record",
                detail="First Gazette notices for compulsory strike-off, usually for late "
                f"filing: {', '.join(compulsory)}.",
            )
        )
    return out


def registry_signals(snap: CompanySnapshot, today: dt.date) -> list[Signal]:
    p, out = snap.profile, []
    year_ago = today - dt.timedelta(days=365)

    status = (p.company_status or "unknown").lower()
    if status != "active":
        out.append(
            Signal(
                code="STATUS_NOT_ACTIVE",
                severity="high",
                title=f"Company status is '{status}'",
                detail="The register does not show the company as active.",
            )
        )
    if p.has_insolvency_history:
        out.append(
            Signal(
                code="INSOLVENCY_HISTORY",
                severity="high",
                title="Insolvency history on record",
                detail="has_insolvency_history is true on the company profile.",
            )
        )
    if p.accounts and p.accounts.overdue:
        out.append(
            Signal(
                code="ACCOUNTS_OVERDUE",
                severity="high",
                title="Annual accounts are overdue",
                detail="The register marks the accounts as overdue.",
            )
        )
    if p.confirmation_statement and p.confirmation_statement.overdue:
        out.append(
            Signal(
                code="CONFIRMATION_OVERDUE",
                severity="medium",
                title="Confirmation statement is overdue",
                detail="The register marks the confirmation statement as overdue.",
            )
        )
    if p.date_of_creation:
        age = _years(p.date_of_creation, today)
        if age < 2:
            out.append(
                Signal(
                    code="NEW_COMPANY",
                    severity="medium" if age < 1 else "low",
                    title=f"Recently incorporated ({p.date_of_creation})",
                    detail=f"Company is {age:.1f} years old; little trading history.",
                )
            )
    if p.has_charges:
        out.append(
            Signal(
                code="HAS_CHARGES",
                severity="low",
                title="Charges registered against the company",
                detail="has_charges is true: lenders hold security over assets.",
            )
        )

    out += _strike_off_signals(snap)

    directors = [o for o in snap.officers if _is_director(o.officer_role)]
    active = [o for o in directors if o.resigned_on is None]
    if not active:
        out.append(
            Signal(
                code="NO_ACTIVE_DIRECTORS",
                severity="high",
                title="No current directors on record",
                detail="No officer with a director role lacks a resignation date.",
            )
        )
    changes = [
        o
        for o in directors
        if (o.appointed_on and o.appointed_on >= year_ago)
        or (o.resigned_on and o.resigned_on >= year_ago)
    ]
    if len(changes) >= 2:
        names = ", ".join(sorted({o.name for o in changes}))
        out.append(
            Signal(
                code="DIRECTOR_CHURN",
                severity="medium",
                title=f"{len(changes)} director changes in the last 12 months",
                detail=f"Appointed or resigned since {year_ago}: {names}.",
            )
        )

    current_pscs = [x for x in snap.pscs if x.ceased_on is None]
    is_plc = (p.type or "").lower() == "plc"
    if not current_pscs and not is_plc:
        out.append(
            Signal(
                code="NO_PSC",
                severity="medium",
                title="No person with significant control on record",
                detail="Private companies must register their PSCs or a statement.",
            )
        )
    recent = [
        x
        for x in snap.pscs
        if (x.notified_on and x.notified_on >= year_ago)
        or (x.ceased_on and x.ceased_on >= year_ago)
    ]
    if recent:
        out.append(
            Signal(
                code="CONTROL_CHANGE",
                severity="medium",
                title="Change in significant control in the last 12 months",
                detail="PSC notified or ceased since "
                f"{year_ago}: {', '.join(x.name or '?' for x in recent)}.",
            )
        )
    abroad = [
        x
        for x in current_pscs
        if x.country_of_residence and x.country_of_residence.strip().lower() not in UK
    ]
    if abroad:
        out.append(
            Signal(
                code="PSC_OUTSIDE_UK",
                severity="low",
                title="Person with significant control resident outside the UK",
                detail=", ".join(f"{x.name} ({x.country_of_residence})" for x in abroad),
            )
        )
    return out
