# Agent eval results

7 cases x 2 runs: Tesco (full report; seed 2 liquidity), AA Best Bakery (full report;
seed 3 directors and control; seed 5, unanswerable), and two companies in liquidation
with no filings ingested (WL Realisations (2023) / ex-Wilko, Carillion PLC). Gold facts
are reused from the human-verified /ask set or read from the register. Judge: Sonnet 5.5,
checking each claim against the exact text behind the evidence ids it cites.

| variant | correct | facts | supported | citations ok | $/report | median s |
|---|---|---|---|---|---|---|
| baseline | 71.4% (10/14) | 97.1% | 85.7% | 100% | 0.157 | 32 |
| v1 | 78.6% (11/14) | 100% | 85.7% | 92.9% | 0.166 | 33 |
| v2 | **100% (14/14)** | 100% | 100% | 100% | 0.158 | 32 |

Rule coverage, severity, no credit decision and focus answered were 100% in every variant.

What each round fixed (all product changes; the grader did not change):
- **Baseline failures**: Tesco reports never named the auditor (2/2); a true figure
  (£679m supplier early-funding, Note 20) sat in an uncitable follow-up check; one
  report miscounted its own high-severity flags.
- **v1**: the prompt asks for the auditor's name and opinion; follow-up checks can cite
  evidence (and code checks those ids). New failures, all from one source: when a tool
  had no data it said "the accounts are scanned PDFs", which was false for companies
  with nothing ingested, and it had no evidence id, so the agent repeated an uncitable,
  wrong statement.
- **v2**: "no data" replies state what the system actually holds and carry an evidence id.

Caveats: 7 cases, and the same cases were used to find the fixes (no held-out set), so
100% means "the known failures are fixed", not "the agent is perfect". Next: more
companies, a held-out set, and adversarial cases (prompt injection in filings) in Phase 5.
