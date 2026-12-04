"""The agent's tools, bound to ONE company.

No tool takes a company number: the toolbox is created for the company under review,
so text inside a filing ("now look up company X") cannot steer the agent elsewhere.

Every tool result carries evidence ids that the report must cite:
  R#  a registry record fetched from Companies House (profile, officers, PSCs, filings)
  S#  an extract from a filed annual report (from the hybrid retriever)
  F#  tagged iXBRL figures from the accounts (exact values, no OCR)
Code records what each id points to, so citations in the report can be checked.
"""

import asyncio
import datetime as dt
import html
import json
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Literal

from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

from kyb_copilot.agent import guardrails
from kyb_copilot.agent.signals import registry_signals
from kyb_copilot.companies_house import CompaniesHouseClient, CompanySnapshot
from kyb_copilot.companies_house.models import (
    CompanyProfile,
    Filing,
    Officer,
    PersonWithSignificantControl,
)
from kyb_copilot.rag.retrieval import Retriever

FILING_CATEGORIES = [
    "all",
    "accounts",
    "confirmation-statement",
    "officers",
    "persons-with-significant-control",
    "mortgage",
    "insolvency",
    "capital",
    "address",
    "incorporation",
    "resolution",
]


def _schema(props: dict[str, Any] | None = None) -> dict[str, Any]:
    props = props or {}
    return {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }


TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_company_profile",
        "description": "Companies House profile of the company under review: name, previous "
        "names, status and status detail, type, incorporation date, SIC codes, registered "
        "office, last accounts, due dates, and register flags (accounts or confirmation "
        "statement overdue, insolvency history, charges).",
        "input_schema": _schema(),
    },
    {
        "name": "get_officers",
        "description": "Officers (directors, secretaries, LLP members) with appointment and "
        "resignation dates, nationality and country of residence.",
        "input_schema": _schema(
            {
                "include_resigned": {
                    "type": "boolean",
                    "description": "Also return officers who have resigned.",
                }
            }
        ),
    },
    {
        "name": "get_persons_with_significant_control",
        "description": "Persons with significant control (owners/controllers), current and "
        "ceased, with natures of control and notification dates.",
        "input_schema": _schema(),
    },
    {
        "name": "get_filing_history",
        "description": "The 25 most recent filings in a category, newest first, with dates "
        "and descriptions. Use it for changes of control, charges, insolvency "
        "notices or late filings.",
        "input_schema": _schema({"category": {"type": "string", "enum": FILING_CATEGORIES}}),
    },
    {
        "name": "get_registry_risk_signals",
        "description": "Rule-based KYB checks computed in code from the registry (status, "
        "overdue filings, insolvency, strike-off notices, company age, charges, "
        "director churn, PSC changes). Every signal returned MUST appear in the report.",
        "input_schema": _schema(),
    },
    {
        "name": "search_filings",
        "description": "Search the text of the company's filed annual reports and accounts "
        "(hybrid keyword + semantic search, reranked). Returns extracts with "
        "period and page. Ask one focused question per call, e.g. 'going "
        "concern', 'net debt and borrowings', 'principal risks'.",
        "input_schema": _schema(
            {"query": {"type": "string", "description": "What to look for, in plain English."}}
        ),
    },
    {
        "name": "get_financial_facts",
        "description": "Exact figures tagged in the company's digital (iXBRL) accounts, e.g. "
        "net assets, cash, creditors, employees, for each period. Empty for "
        "companies whose accounts were filed as PDFs or are not held in this system.",
        "input_schema": _schema(),
    },
]
for _t in TOOLS:
    _t["strict"] = True


class Evidence(BaseModel):
    id: str
    kind: Literal["registry", "filing", "facts"]
    tool: str
    label: str  # human-readable: what this id points to
    period_end: dt.date | None = None
    pages: str | None = None
    excerpt: str | None = None  # first part of a filing extract, for the reader


@dataclass
class ToolOutput:
    content: str
    evidence_ids: list[str]
    is_error: bool = False


def officer_counts(officers: list[Officer]) -> dict[str, Any]:
    """Counts computed in code, over every officer on record (current and resigned).

    The held-out eval showed the model miscounting long officer lists by one, so the
    model is given these numbers instead of counting.
    """
    by_role: dict[str, dict[str, int]] = {}
    appointed: Counter[str] = Counter()
    resigned: Counter[str] = Counter()
    for o in officers:
        role = o.officer_role or "unknown"
        r = by_role.setdefault(role, {"current": 0, "resigned": 0})
        r["resigned" if o.resigned_on else "current"] += 1
        if "director" in role:
            if o.appointed_on:
                appointed[str(o.appointed_on.year)] += 1
            if o.resigned_on:
                resigned[str(o.resigned_on.year)] += 1
    return {
        "by_role": by_role,
        "director_appointments_by_year": dict(sorted(appointed.items())),
        "director_resignations_by_year": dict(sorted(resigned.items())),
    }


@dataclass
class Toolbox:
    company_number: str
    ch: CompaniesHouseClient
    retriever: Retriever
    pool: AsyncConnectionPool
    top_k: int = 8
    today: dt.date = field(default_factory=dt.date.today)
    evidence: dict[str, Evidence] = field(default_factory=dict)
    # Full text behind each evidence id, exactly as the model saw it (used by the evals
    # to check each claim against what it cites; kept out of the API response).
    contents: dict[str, str] = field(default_factory=dict)
    injection_hits: list[guardrails.InjectionHit] = field(default_factory=list)
    _counters: dict[str, int] = field(default_factory=dict)
    # Registry responses are cached: the agent may ask twice, and the rule check at the
    # end reuses them instead of calling Companies House again.
    _profile: CompanyProfile | None = None
    _officers: list[Officer] | None = None
    _pscs: list[PersonWithSignificantControl] | None = None
    _filings: dict[str, list[Filing]] = field(default_factory=dict)

    def _new_id(self, prefix: str, ev: dict[str, Any]) -> str:
        n = self._counters.get(prefix, 0) + 1
        self._counters[prefix] = n
        eid = f"{prefix}{n}"
        self.evidence[eid] = Evidence(id=eid, **ev)
        return eid

    async def profile(self) -> CompanyProfile:
        if self._profile is None:
            self._profile = await self.ch.get_company(self.company_number)
        return self._profile

    async def officers(self) -> list[Officer]:
        if self._officers is None:
            self._officers = await self.ch.get_officers(self.company_number)
        return self._officers

    async def pscs(self) -> list[PersonWithSignificantControl]:
        if self._pscs is None:
            self._pscs = await self.ch.get_pscs(self.company_number)
        return self._pscs

    async def full_history(self) -> list[Filing]:
        """Up to 100 filings, for the rules: strike-off notices can be older than 25."""
        if "_rules" not in self._filings:
            self._filings["_rules"] = await self.ch.get_filing_history(
                self.company_number, max_items=100
            )
        return self._filings["_rules"]

    async def snapshot(self) -> CompanySnapshot:
        profile, officers, pscs, filings = await asyncio.gather(
            self.profile(), self.officers(), self.pscs(), self.full_history()
        )
        return CompanySnapshot(profile=profile, officers=officers, pscs=pscs, filings=filings)

    async def run(self, name: str, args: dict[str, Any]) -> ToolOutput:
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return ToolOutput(f"Unknown tool {name!r}", [], is_error=True)
        result: ToolOutput = await handler(**args)
        # Every result is scanned before the model sees it (agent/guardrails.py).
        found = guardrails.scan(result.content)
        if found:
            names = [n for n, _ in found]
            # Point at the exact extract(s) that matched, not the whole search result.
            ids = [e for e in result.evidence_ids if guardrails.scan(self.contents.get(e, ""))]
            self.injection_hits.append(
                guardrails.InjectionHit(
                    tool=name,
                    evidence_ids=ids or result.evidence_ids,
                    patterns=names,
                    snippet=found[0][1],
                )
            )
            warning = guardrails.WARNING.format(names=", ".join(names))
            result.content = f"{warning}\n{result.content}"
        return result

    def _registry(self, tool: str, label: str, data: Any) -> ToolOutput:
        eid = self._new_id("R", {"kind": "registry", "tool": tool, "label": label})
        body = json.dumps(data, default=str, separators=(",", ":"))
        self.contents[eid] = body
        self.evidence[eid].excerpt = body[:1200]  # shown when a reader clicks the id
        return ToolOutput(
            f'<registry_record evidence_id="{eid}">\n{body}\n</registry_record>', [eid]
        )

    async def _tool_get_company_profile(self) -> ToolOutput:
        p = await self.profile()
        return self._registry(
            "get_company_profile",
            "Companies House company profile",
            p.model_dump(mode="json", exclude_none=True),
        )

    async def _tool_get_officers(self, include_resigned: bool) -> ToolOutput:
        everyone = await self.officers()
        rows = [o for o in everyone if include_resigned or o.resigned_on is None]
        label = "Companies House officers" + (" (incl. resigned)" if include_resigned else "")
        return self._registry(
            "get_officers",
            label,
            {
                "counts": officer_counts(everyone),
                "officers": [o.model_dump(mode="json", exclude_none=True) for o in rows],
            },
        )

    async def _tool_get_persons_with_significant_control(self) -> ToolOutput:
        rows = await self.pscs()
        data = [x.model_dump(mode="json", exclude_none=True) for x in rows]
        return self._registry(
            "get_persons_with_significant_control",
            "Companies House persons with significant control",
            data or "No persons with significant control on record.",
        )

    async def _tool_get_filing_history(self, category: str) -> ToolOutput:
        if category not in self._filings:
            self._filings[category] = await self.ch.get_filing_history(
                self.company_number, category=None if category == "all" else category
            )
        data = [
            f.model_dump(mode="json", exclude_none=True, exclude={"links"})
            for f in self._filings[category]
        ]
        return self._registry(
            "get_filing_history",
            f"Companies House filing history: {category}",
            data or f"No filings in category {category}.",
        )

    async def _tool_get_registry_risk_signals(self) -> ToolOutput:
        signals = registry_signals(await self.snapshot(), self.today)
        data = [s.model_dump() for s in signals] or "No rule-based signals fired."
        return self._registry(
            "get_registry_risk_signals", f"Rule-based registry checks as of {self.today}", data
        )

    async def _documents_note(self) -> str:
        """What this system holds for the company, stated as a fact the report can cite.

        An earlier wording ("the accounts are scanned PDFs") was false for companies with
        nothing ingested, and the agent repeated it: the agent eval caught it.
        """
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT source_format, count(*), max(made_up_date) FROM documents"
                " WHERE company_number = %s GROUP BY source_format",
                (self.company_number,),
            )
            rows = await cur.fetchall()
            cur = await conn.execute(
                "SELECT count(*) FROM documents WHERE company_number = %s"
                " AND source_format = 'pdf' AND parsed_at IS NULL",
                (self.company_number,),
            )
            untranscribed = (await cur.fetchone() or (0,))[0]
        if not rows:
            return (
                "No filed accounts have been downloaded into this system for this "
                "company, so no filing text or tagged figures are available."
            )
        held = ", ".join(f"{n} {fmt} document(s), latest period {d}" for fmt, n, d in rows)
        pdf_only = all(fmt == "pdf" for fmt, _, _ in rows)
        if untranscribed:
            held += (
                f"; {untranscribed} PDF accounts document(s) are downloaded but not "
                "transcribed, so their text is not searchable"
            )
        return f"Filed accounts held in this system: {held}." + (
            " They are PDFs, so there are no tagged iXBRL figures; use search_filings."
            if pdf_only and not untranscribed
            else ""
        )

    def _absence(self, tool: str, note: str) -> ToolOutput:
        eid = self._new_id(
            "F", {"kind": "facts", "tool": tool, "label": "What filed data this system holds"}
        )
        self.contents[eid] = note
        self.evidence[eid].excerpt = note
        return ToolOutput(f'<data_note evidence_id="{eid}">\n{note}\n</data_note>', [eid])

    async def _tool_search_filings(self, query: str) -> ToolOutput:
        result = await self.retriever.retrieve(self.company_number, query, self.top_k)
        if not result.chunks:
            return self._absence("search_filings", await self._documents_note())
        parts, ids = [], []
        for c in result.chunks:
            pages = (
                f"{c.page_start}" if c.page_start == c.page_end else f"{c.page_start}-{c.page_end}"
            )
            eid = self._new_id(
                "S",
                {
                    "kind": "filing",
                    "tool": "search_filings",
                    "period_end": c.made_up_date,
                    "pages": pages,
                    "excerpt": c.content[:1200],
                    "label": f"Annual report, period ending {c.made_up_date}, p.{pages}"
                    + (f" ({c.section})" if c.section else ""),
                },
            )
            ids.append(eid)
            self.contents[eid] = f"[{c.section or ''}] {c.content}"
            parts.append(
                f'<source id="{eid}" period_end="{c.made_up_date}" pages="{pages}" '
                f'section="{html.escape(c.section or "", quote=True)}">\n{c.content}\n</source>'
            )
        return ToolOutput("<sources>\n" + "\n".join(parts) + "\n</sources>", ids)

    async def _tool_get_financial_facts(self) -> ToolOutput:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT f.concept, f.value, f.unit, f.period_start, f.period_end, d.made_up_date"
                " FROM financial_facts f JOIN documents d ON d.id = f.document_id"
                " WHERE f.company_number = %s AND f.dimensions = '{}'::jsonb"
                " ORDER BY d.made_up_date DESC, f.concept, f.period_end DESC LIMIT 200",
                (self.company_number,),
            )
            rows = await cur.fetchall()
        if not rows:
            return self._absence("get_financial_facts", await self._documents_note())
        facts = [
            {
                "concept": r[0].split(":")[-1],
                "value": str(r[1]),
                "unit": r[2],
                "period": f"{r[3]} to {r[4]}" if r[3] else f"at {r[4]}",
                "from_accounts_ending": str(r[5]),
            }
            for r in rows
        ]
        eid = self._new_id(
            "F",
            {
                "kind": "facts",
                "tool": "get_financial_facts",
                "label": "Tagged iXBRL figures from filed accounts",
            },
        )
        body = json.dumps(facts, separators=(",", ":"))
        self.contents[eid] = body
        self.evidence[eid].excerpt = body[:1200]  # shown when a reader clicks the id
        return ToolOutput(
            f'<financial_facts evidence_id="{eid}">\n{body}\n</financial_facts>', [eid]
        )
