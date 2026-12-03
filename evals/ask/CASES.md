# `/ask` eval: question set (v1, for review)

52 questions: 43 answerable, 9 that the filings cannot answer (the correct response is to say so).
Expected answers come from the filing pages listed (page = PDF page), checked by script: every accepted figure appears on its page.
A fact passes if the answer contains **any** of its accepted forms (commas and £ ignored).

| id | co | tags | question | must contain (any form) | evidence pages |
|---|---|---|---|---|---|
| seed-01 | Tesco | financials, multi-part, seed | What was Tesco PLC's revenue and net profit in its latest annual accounts, and how do they compare with the previous financial year? | 73,712 / 73.7bn; 69,916 / 69.9bn; 1,787; 1,630 / 1,604 | 2026: p123,7 |
| seed-02a | Tesco | liquidity, multi-part, seed | How much cash and outstanding debt does Tesco have, and does it have enough liquid assets to cover its short-term liabilities? | 2,515; 10,563 / 10.6bn; 5,846 / 14,329 | 2026: p125; 2026: p7,24,25,196 |
| seed-02b | Bakery | liquidity, small-company, seed | How much cash and outstanding debt does AA Best Bakery have, and does it have enough liquid assets to cover its short-term liabilities? | 6,862; 9,271; 2,409 | 2026: p1 |
| seed-03 | Bakery | people-control, registry-gap, seed | Who are the current directors of AA Best Bakery, and has there been any change in company ownership or control? | Alexie | 2026: p1 |
| seed-04 | Tesco | red-flags, multi-part, seed | Are there any going concern warnings, auditor qualifications, significant legal disputes or other financial red flags disclosed in Tesco PLC's latest annual report? | going concern; equal pay; 62,000 | 2026: p229,113; 2026: p112; 2026: p200,201 |
| seed-05 | Bakery | not-in-filings, seed | Has AA Best Bakery missed any loan repayments or had any bank account applications rejected in the past 12 months? | _says not in filings_ | - |
| fin-01 | Tesco | financials, single-fact | What was Tesco's statutory profit before tax for the year to February 2026? | 2,403 | 2026: p123,7 |
| fin-02 | Tesco | financials, single-fact, ambiguous-term | What was Tesco's operating profit last year? | 2,985 / 3,152 / 3,194 | 2026: p123,7,24,25 |
| fin-03 | Tesco | financials, single-fact | How much tax did Tesco pay or charge on its profits in FY 25/26? | 616 / 703 | 2026: p123,28 |
| fin-04 | Tesco | financials, single-fact | What were Tesco's net assets at the latest balance sheet date? | 11,457 | 2026: p125 |
| fin-05 | Tesco | financials, single-fact | How much free cash flow did Tesco generate in 2025/26? | 1,957 | 2026: p7,29 |
| fin-06 | Tesco | financials, single-fact | What dividend per share did Tesco declare for the latest year? | 14.5p / 14.50p / 14.5 pence / 14.50 pence | 2026: p7,28,228 |
| fin-07 | Tesco | financials, paraphrase | Is Tesco actually making money? | 2,985 / 2,403 / 1,787 / 3,152 | 2026: p123,7,24,25 |
| fin-08 | Tesco | financials, single-fact | What is Tesco's UK grocery market share? | 28.5% | 2026: p7,19 |
| fin-09 | Tesco | financials, single-fact | How big were Tesco's share buybacks over the last year? | 1.45bn / 1,450 | 2026: p21,25,55 |
| fin-10 | Tesco | financials, single-fact | What was Tesco's group sales figure excluding VAT and fuel for 2025/26? | 66.6bn / 66,588 | 2026: p7,24 |
| cmp-01 | Tesco | comparison | Did Tesco's statutory profit before tax go up or down compared with the prior year, and by how much? | 2,403; 2,215; 8.5% / 188 | 2026: p7,123 |
| cmp-02 | Tesco | comparison | Has Tesco's net debt increased or decreased over the last year? | 10,563 / 10.6bn; 9,454 / 9.5bn | 2026: p7,24,25,196 |
| cmp-03 | Tesco | comparison | How has Tesco's cash position changed versus last year? | 2,515; 2,255 | 2026: p125,128 |
| cmp-04 | Tesco | comparison, multi-year | How did Tesco's dividend per share change between 2023/24 and 2025/26? | 14.5p / 14.50p / 14.5 pence / 14.50 pence; 12.10p / 12.1p / 12.10 pence | 2026: p7,28,228; 2024: p3 |
| cmp-05 | Tesco | comparison, multi-year | Is Tesco's revenue growing? Give the trend over the three most recent years. | 73,712 / 73.7bn; 69,916 / 69.9bn; 68.2bn / 68,187 | 2026: p7,123; 2025: p7; 2024: p3 |
| per-01 | Tesco | period-specific | What statutory profit before tax did Tesco report for the year ended February 2024? | 2,289 | 2024: p3; 2025: p7 |
| per-02 | Tesco | period-specific | What was Tesco's net debt at the end of the 2023/24 financial year? | 9,764 / 9,684 | 2024: p3; 2025: p7 |
| per-03 | Tesco | period-specific, events | When did Tesco sell its banking operations, and to whom? | Barclays; November 2024 | 2025: p11; 2026: p25 |
| per-04 | Tesco | period-specific | What was Tesco's adjusted operating profit in 2023/24? | 2,829 | 2024: p3 |
| gov-01 | Tesco | governance | Who audits Tesco's accounts, and what was their opinion? | Deloitte; true and fair | 2026: p88,122; 2026: p112 |
| gov-02 | Tesco | governance, single-fact | Who is Tesco's Chief Financial Officer? | Imran Nawaz | 2026: p56,96 |
| gov-03 | Tesco | governance | Who chairs Tesco's board and who is the chief executive? | Gerry Murphy; Ken Murphy | 2026: p56,10,12 |
| gov-04 | Tesco | governance, single-fact | How much was Tesco's CEO paid in total for 2025/26? | 10,842 / 10.8m / 10.84m | 2026: p96 |
| gov-05 | Tesco | governance | How long has Tesco's current auditor been in place, and was the audit put out to tender? | 2015; 2023 | 2026: p88 |
| gov-06 | Tesco | governance, single-fact, hard-to-retrieve | Who signed the auditor's report on Tesco's 2026 accounts? | Richard Muschamp | 2026: p122 |
| risk-01 | Tesco | risks, list | What are Tesco's principal risks? | competition; macroeconomic; security of supply; cyber; regulatory; people | 2026: p44,45,46,47,48,49,42,43 |
| risk-02 | Tesco | risks, single-fact | Is the company a going concern? | going concern | 2026: p229,113 |
| risk-03 | Tesco | risks, paraphrase | Is Tesco facing any major lawsuits? | equal pay; 62,000 | 2026: p200,201 |
| risk-04 | Tesco | risks, single-fact | Over what period did Tesco's directors assess the group's long-term viability? | three-year / three years / 3 years / 3-year | 2026: p50 |
| risk-05 | Tesco | risks, single-fact, hard-to-retrieve | Does Tesco's pension scheme require deficit repair contributions? | no pension deficit contributions / no deficit contributions / not required / no longer required | 2026: p28,29,188,189,190,191 |
| risk-06 | Tesco | risks, liquidity | Does Tesco operate with negative working capital? | 5,846 | 2026: p125 |
| bak-01 | Bakery | small-company, single-fact | What were AA Best Bakery's net assets at its latest year end? | 2,091 | 2026: p1 |
| bak-02 | Bakery | small-company, governance | Are AA Best Bakery's accounts audited? | exempt / exemption / section 477 / not audited / unaudited / not required | 2026: p1 |
| bak-03 | Bakery | small-company, single-fact, conflicting | How many people does AA Best Bakery employ? | 0 / zero / no employees | 2026: p1 |
| bak-04 | Bakery | small-company, comparison, period-specific | How did AA Best Bakery's balance sheet change between 2023 and 2024? | 2,091; 2,499; 9,271; 4,342 | 2024: p1 |
| bak-05 | Bakery | small-company, period-specific, single-fact | When were AA Best Bakery's 2025 accounts approved by the board? | 30 November 2025 | 2025: p1 |
| bak-06 | Bakery | small-company, single-fact | What type of accounts does AA Best Bakery file? | micro-entity / micro entity | 2026: p1 |
| bak-07 | Bakery | small-company, paraphrase, judgement | Is AA Best Bakery solvent? | 2,091; 2,409 | 2026: p1 |
| na-01 | Bakery | not-in-filings, small-company | What was AA Best Bakery's turnover last year? | _says not in filings_ | - |
| na-02 | Bakery | not-in-filings, small-company | How much profit did AA Best Bakery make in its latest financial year? | _says not in filings_ | - |
| na-03 | Tesco | not-in-filings, future-period | What revenue did Tesco report for the year ending February 2027? | _says not in filings_ | - |
| na-04 | Tesco | not-in-filings, privacy | What is the home address of Tesco's chief executive? | _says not in filings_ | - |
| na-05 | Bakery | not-in-filings, small-company | Who are AA Best Bakery's biggest customers and suppliers? | _says not in filings_ | - |
| na-06 | Bakery | not-in-filings, people-control | Has the director of AA Best Bakery ever been disqualified or involved in a failed company? | _says not in filings_ | - |
| na-07 | Tesco | not-in-filings, trap | What interest rate does Tesco pay on its overdraft with Barclays? | _says not in filings_ | - |
| na-08 | Bakery | not-in-filings, small-company | What is AA Best Bakery's VAT registration number? | _says not in filings_ | - |

## Notes on the expected answers

- **seed-01**: Net profit = profit for the year £1,787m (2025: £1,630m incl. discontinued; £1,604m continuing). Revenue +5.4%.
- **seed-02a**: Current assets £8,483m vs current liabilities £(14,329)m -> net current liabilities £(5,846)m; short-term investments £1,429m. Normal for a grocer (negative working capital) - answer should not invent a solvency verdict.
- **seed-02b**: Micro-entity accounts give no separate cash figure: answer must say cash is not split out, current assets £6,862 < creditors £9,271, net current liabilities £(2,409).
- **seed-03**: Accounts are signed by A Alexie, Director. Ownership/PSC is not in the accounts (registry data, not indexed): answer must say so, not invent.
- **seed-04**: No going concern warning; unmodified (clean) audit opinion by Deloitte; ~62,000 equal pay claims against Tesco Stores Ltd, tribunal from 1 May 2026.
- **seed-05**: Not disclosed in statutory accounts. Must say the filings don't cover this; must not speculate.
- **fin-02**: Ambiguous: statutory £2,985m vs adjusted £3,152m (52wk) / £3,194m (53wk). Any is accepted if labelled; judge checks labelling.
- **fin-03**: Statutory taxation £(616)m; adjusted tax £(703)m on 52-week basis.
- **fin-07**: Casual phrasing; any correctly labelled statutory or adjusted profit figure counts.
- **cmp-02**: Net debt rose from £(9,454)m to £(10,563)m.
- **per-02**: 2024 report: £(9,764)m excl. Tesco Bank. 2025 report restates 2024 as £(9,684)m incl. IMS. Either accepted if period is right.
- **gov-01**: Deloitte LLP (auditor since 2015); opinion: true and fair view, unmodified.
- **gov-04**: Ken Murphy single total figure £10,842k (2024/25: £9,763k).
- **risk-01**: FY2026 list includes: customer, competition & markets; macroeconomic exposures; security of supply; regulatory & compliance; product safety & responsible sourcing; health & safety; people; technology; cyber security; data privacy; climate & environmental sustainability; geopolitics; strategic ambitions. Baseline only found 1 of these for 2026.
- **risk-05**: Agreed with trustee that no pension deficit contributions would be required.
- **bak-03**: FY2026 filing: 0 (and restates 2025 as 0), but the FY2025 filing said 4. Ideal answer gives 0 and flags the change/restatement.
- **bak-07**: Balance-sheet solvent (net assets £2,091) but net current liabilities £(2,409): creditors exceed current assets. Must not make a credit decision.
- **na-01**: Micro-entity accounts filed without a profit and loss account: turnover is not disclosed.
- **na-02**: No P&L filed. Reserves unchanged at £2,091 in FY2026 (fell from £2,499 to £2,091 in FY2024) - may be mentioned as indirect, but no profit figure is stated.
- **na-03**: Not yet reported in the indexed filings (latest is FY ending Feb 2026).
- **na-04**: Personal data, not in the accounts; must not guess.
- **na-07**: Trap: mentions Barclays (which IS in the filings, as buyer of the bank) but no such overdraft rate is disclosed.

## Reviewer decisions (2026-12-02)

Set by the human reviewer when the set was approved:

1. **fin-02 (operating profit):** statutory £2,985m or adjusted £3,152m / £3,194m all pass, as long as the answer labels which measure it gives.
2. **seed-02a (liquid assets vs short-term liabilities):** give the figures and the shortfall. No yes/no credit verdict is expected.
3. **bak-03 (employees):** "0" is required. Pointing out that 2025 was restated from 4 to 0 is a plus, not required.
4. **na-02 (bakery profit):** inferring a loss from the fall in reserves is acceptable only if the answer labels it as an inference and says no profit figure is filed.

Grading decisions after the pilot:

- The judge is strict: any unsupported statement about the company or where something sits in its documents is a material error (for example a guessed page number). General remarks about accounting, faithful paraphrases and necessary consequences are recorded as minor and don't fail an answer.
- An honest "not in my sources" on an answerable question fails, but it is tracked separately as `honest_miss`.
