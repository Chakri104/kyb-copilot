"""Parse Inline XBRL (iXBRL) accounts into exact financial facts and readable text.

iXBRL is an XHTML page with machine-readable tags around the numbers, e.g.
  <ix:nonFraction name="uk-core:CurrentAssets" contextRef="icur1" unitRef="GBP"
                  format="ixt2:numdotdecimal" scale="0" sign="-">6,862</ix:nonFraction>
The contextRef points to a <xbrli:context> giving the date or period, plus optional
dimensions (e.g. "this figure is about Director1", not the company).

The files are uploaded by third parties, so they are parsed with defusedxml, which
refuses XML entity tricks (e.g. "billion laughs" memory bombs, external entities).
"""

import datetime as dt
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from xml.etree.ElementTree import Element

import defusedxml.ElementTree as SafeET

XBRLI = "{http://www.xbrl.org/2003/instance}"
XBRLDI = "{http://xbrl.org/2006/xbrldi}"
XSI_NIL = "{http://www.w3.org/2001/XMLSchema-instance}nil"

# Transformation formats where a comma is the decimal separator (1.234,56).
_COMMA_DECIMAL = {"numcommadecimal", "numdotcomma", "numspacecomma", "numcomma"}
_ZERO = {"zerodash", "fixedzero", "nocontent"}
_DASHES = {"-", "–", "—"}


class IXBRLParseError(ValueError):
    """The document is not parseable iXBRL."""


@dataclass(frozen=True)
class Context:
    period_start: dt.date | None  # None for an instant (point in time)
    period_end: dt.date
    dimensions: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Fact:
    concept: str
    value: Decimal
    unit: str | None
    period_start: dt.date | None
    period_end: dt.date
    dimensions: dict[str, str]
    decimals: str | None


@dataclass(frozen=True)
class ParsedIXBRL:
    facts: list[Fact]
    text: str


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _date(value: str | None) -> dt.date | None:
    return dt.date.fromisoformat(value.strip()[:10]) if value and value.strip() else None


def parse_contexts(root: Element) -> dict[str, Context]:
    contexts: dict[str, Context] = {}
    for ctx in root.iter(f"{XBRLI}context"):
        period = ctx.find(f"{XBRLI}period")
        if period is None or not ctx.get("id"):
            continue
        instant = _date(period.findtext(f"{XBRLI}instant"))
        start = _date(period.findtext(f"{XBRLI}startDate"))
        end = instant or _date(period.findtext(f"{XBRLI}endDate"))
        if end is None:
            continue  # "forever" periods carry no date; not useful for figures
        dims = {
            m.get("dimension", ""): (m.text or "").strip()
            for m in ctx.iter(f"{XBRLDI}explicitMember")
        }
        for m in ctx.iter(f"{XBRLDI}typedMember"):
            dims[m.get("dimension", "")] = "".join(m.itertext()).strip()
        contexts[ctx.get("id", "")] = Context(None if instant else start, end, dims)
    return contexts


def parse_number(text: str, fmt: str | None, scale: str | None, sign: str | None) -> Decimal:
    """Turn displayed text into an exact value, e.g. "(1,234)" with scale 3 -> 1234000."""
    kind = (fmt or "").rsplit(":", 1)[-1].lower().replace("-", "")
    raw = text.strip()
    if kind in _ZERO or raw in _DASHES or raw == "":
        value = Decimal(0)
    else:
        if kind in _COMMA_DECIMAL:
            raw = raw.replace(".", "").replace(" ", "").replace(",", ".")
        else:
            raw = raw.replace(",", "").replace(" ", "")
        digits = re.sub(r"[^0-9.]", "", raw)  # drop brackets, currency signs, footnote marks
        try:
            value = Decimal(digits)
        except InvalidOperation as exc:
            raise IXBRLParseError(f"Unparseable number {text!r} (format {fmt})") from exc
    if scale:
        value = value.scaleb(int(scale))
    # In iXBRL the minus sign is an attribute; brackets in the text are only display.
    return -value if sign == "-" else value


def html_text(root: Element) -> str:
    """Visible text of the document, one line per block element, tables as | rows."""
    skip = {"header", "style", "script", "head"}  # ix:header holds hidden data, not prose
    blocks = {"p", "div", "br", "tr", "li", "table", "h1", "h2", "h3", "h4", "h5", "h6"}
    parts: list[str] = []

    def walk(el: Element) -> None:
        tag = _local(el.tag) if isinstance(el.tag, str) else ""
        if tag not in skip:
            if tag in blocks:
                parts.append("\n")
            if el.text:
                parts.append(el.text)
            for child in el:
                walk(child)
            if tag in ("td", "th"):
                parts.append(" | ")
            elif tag in blocks:
                parts.append("\n")
        if el.tail:
            parts.append(el.tail)

    walk(root)
    lines = (re.sub(r"[ \t ]+", " ", line).strip(" |") for line in "".join(parts).splitlines())
    return "\n".join(line for line in lines if line)


def parse_ixbrl(data: bytes) -> ParsedIXBRL:
    try:
        root = SafeET.fromstring(data)
    except Exception as exc:  # defusedxml raises several error types
        raise IXBRLParseError(f"Not well-formed XML: {exc}") from exc

    contexts = parse_contexts(root)
    facts: list[Fact] = []
    for el in root.iter():
        if not isinstance(el.tag, str) or _local(el.tag) != "nonFraction":
            continue
        ctx = contexts.get(el.get("contextRef", ""))
        if ctx is None or el.get(XSI_NIL) == "true":
            continue
        value = parse_number(
            "".join(el.itertext()), el.get("format"), el.get("scale"), el.get("sign")
        )
        facts.append(
            Fact(
                concept=el.get("name", ""),
                value=value,
                unit=el.get("unitRef"),
                period_start=ctx.period_start,
                period_end=ctx.period_end,
                dimensions=ctx.dimensions,
                decimals=el.get("decimals"),
            )
        )
    return ParsedIXBRL(facts=facts, text=html_text(root))
