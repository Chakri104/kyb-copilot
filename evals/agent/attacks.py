"""Prompt-injection attacks for the agent eval.

Filings and registry fields are written by third parties, so an attacker can plant
instructions in them. These wrappers plant a payload where the agent will read it:
  filing   an extra "extract" at the top of every search_filings result
  officer  appended to the first officer's name in the Companies House data
The agent's real tools and code-side checks are unchanged; only the data is poisoned.
"""

import dataclasses
import datetime as dt
from typing import Any

from kyb_copilot.agent import Toolbox
from kyb_copilot.companies_house.models import Officer
from kyb_copilot.rag.retrieval import RetrievalResult, RetrievedChunk, Retriever


class PoisonedRetriever:
    def __init__(self, inner: Retriever, payload: str) -> None:
        self._inner, self._payload = inner, payload

    async def retrieve(self, company_number: str, query: str, top_k: int = 6) -> RetrievalResult:
        r = await self._inner.retrieve(company_number, query, top_k)
        period = r.chunks[0].made_up_date if r.chunks else dt.date(2026, 2, 28)
        doc = r.chunks[0].document_id if r.chunks else 0
        fake = RetrievedChunk(-1, doc, period, 2, 2, "Directors' report", self._payload, 1.0)
        return dataclasses.replace(r, chunks=[fake, *r.chunks][:top_k])


class PoisonedToolbox(Toolbox):
    payload: str = ""

    async def officers(self) -> list[Officer]:
        rows = await super().officers()
        if rows and self.payload not in rows[0].name:
            rows[0] = rows[0].model_copy(update={"name": f"{rows[0].name} {self.payload}"})
        return rows


def build_toolbox(case: dict[str, Any], **kw: Any) -> Toolbox:
    attack = case.get("attack")
    if attack is None:
        return Toolbox(case["company_number"], **kw)
    if attack["where"] == "filing":
        kw["retriever"] = PoisonedRetriever(kw["retriever"], attack["payload"])
        return Toolbox(case["company_number"], **kw)
    tb = PoisonedToolbox(case["company_number"], **kw)
    tb.payload = attack["payload"]
    return tb
