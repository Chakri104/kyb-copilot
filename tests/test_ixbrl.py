import datetime as dt
from decimal import Decimal

import pytest

from kyb_copilot.parsing.ixbrl import IXBRLParseError, parse_ixbrl, parse_number

SAMPLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"
      xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"
      xmlns:ixt2="http://www.xbrl.org/inlineXBRL/transformation/2011-07-31"
      xmlns:xbrli="http://www.xbrl.org/2003/instance"
      xmlns:xbrldi="http://xbrl.org/2006/xbrldi"
      xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<head><title>Accounts</title><style>.x{}</style></head>
<body>
<div style="display:none"><ix:header><ix:resources>
  <xbrli:context id="now"><xbrli:entity><xbrli:identifier scheme="s">1</xbrli:identifier>
    </xbrli:entity><xbrli:period><xbrli:instant>2025-02-28</xbrli:instant></xbrli:period>
  </xbrli:context>
  <xbrli:context id="year"><xbrli:entity><xbrli:identifier scheme="s">1</xbrli:identifier>
    </xbrli:entity><xbrli:period><xbrli:startDate>2024-03-01</xbrli:startDate>
    <xbrli:endDate>2025-02-28</xbrli:endDate></xbrli:period></xbrli:context>
  <xbrli:context id="dir1"><xbrli:entity><xbrli:identifier scheme="s">1</xbrli:identifier>
    <xbrli:segment><xbrldi:explicitMember dimension="uk-bus:EntityOfficersDimension"
    >uk-bus:Director1</xbrldi:explicitMember></xbrli:segment></xbrli:entity>
    <xbrli:period><xbrli:instant>2025-02-28</xbrli:instant></xbrli:period></xbrli:context>
  HIDDEN-HEADER-TEXT
</ix:resources></ix:header></div>
<h1>Balance sheet</h1>
<table>
 <tr><td>Current assets</td><td><ix:nonFraction name="uk-core:CurrentAssets" contextRef="now"
   unitRef="GBP" decimals="0" format="ixt2:numdotdecimal">6,862</ix:nonFraction></td></tr>
 <tr><td>Net current liabilities</td><td>(<ix:nonFraction name="uk-core:NetCurrentAssetsLiabilities"
   contextRef="now" unitRef="GBP" sign="-" format="ixt2:numdotdecimal"
   >2,409</ix:nonFraction>)</td></tr>
 <tr><td>Turnover</td><td><ix:nonFraction name="uk-core:TurnoverRevenue" contextRef="year"
   unitRef="GBP" scale="3" format="ixt2:numdotdecimal">1,250</ix:nonFraction></td></tr>
 <tr><td>Fixed assets</td><td><ix:nonFraction name="uk-core:FixedAssets" contextRef="now"
   unitRef="GBP" format="ixt2:zerodash">-</ix:nonFraction></td></tr>
 <tr><td>Advances</td><td><ix:nonFraction name="uk-core:AdvancesCreditsDirectors" contextRef="dir1"
   unitRef="GBP" format="ixt2:numdotdecimal">500</ix:nonFraction></td></tr>
 <tr><td>Nil</td><td><ix:nonFraction name="uk-core:Stocks" contextRef="now" unitRef="GBP"
   xsi:nil="true"/></td></tr>
</table>
</body></html>"""


def test_parses_facts_with_sign_scale_zero_and_dimensions() -> None:
    parsed = parse_ixbrl(SAMPLE)
    facts = {f.concept: f for f in parsed.facts}

    assert facts["uk-core:CurrentAssets"].value == Decimal("6862")
    assert facts["uk-core:CurrentAssets"].period_start is None  # instant
    assert facts["uk-core:CurrentAssets"].period_end == dt.date(2025, 2, 28)
    assert facts["uk-core:NetCurrentAssetsLiabilities"].value == Decimal("-2409")
    assert facts["uk-core:TurnoverRevenue"].value == Decimal("1250000")
    assert facts["uk-core:TurnoverRevenue"].period_start == dt.date(2024, 3, 1)
    assert facts["uk-core:FixedAssets"].value == Decimal("0")
    assert facts["uk-core:AdvancesCreditsDirectors"].dimensions == {
        "uk-bus:EntityOfficersDimension": "uk-bus:Director1"
    }
    assert "uk-core:Stocks" not in facts  # nil values are skipped, not stored as 0


def test_text_keeps_tables_and_drops_hidden_header() -> None:
    text = parse_ixbrl(SAMPLE).text
    assert "Balance sheet" in text
    assert "Current assets | 6,862" in text
    assert "HIDDEN-HEADER-TEXT" not in text
    assert ".x{}" not in text  # CSS is not text


@pytest.mark.parametrize(
    ("text", "fmt", "scale", "sign", "expected"),
    [
        ("1,234.56", "ixt2:numdotdecimal", None, None, "1234.56"),
        ("1.234,56", "ixt2:numcommadecimal", None, None, "1234.56"),
        ("1 234", "ixt4:num-dot-decimal", None, None, "1234"),
        ("12", "ixt2:numdotdecimal", "6", None, "12000000"),
        ("(45)", "ixt2:numdotdecimal", None, "-", "-45"),
        ("—", "ixt2:numdotdecimal", None, None, "0"),
        ("", "ixt4:fixed-zero", None, None, "0"),
    ],
)
def test_parse_number(
    text: str, fmt: str, scale: str | None, sign: str | None, expected: str
) -> None:
    assert parse_number(text, fmt, scale, sign) == Decimal(expected)


def test_rejects_malformed_and_malicious_xml() -> None:
    with pytest.raises(IXBRLParseError):
        parse_ixbrl(b"<html><body>unclosed")
    billion_laughs = (
        b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
        b'<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]><r>&lol2;</r>'
    )
    with pytest.raises(IXBRLParseError):
        parse_ixbrl(billion_laughs)
