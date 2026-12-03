import datetime as dt

from kyb_copilot.rag.retrieval import RetrievedChunk, reciprocal_rank_fusion
from kyb_copilot.services.answering import check_citations, render_sources


def test_rrf_rewards_items_ranked_well_in_both_lists() -> None:
    scores = reciprocal_rank_fusion([1, 2, 3], [3, 4, 1], k=60)
    ranked = sorted(scores, key=lambda i: scores[i], reverse=True)
    assert ranked[:2] == [1, 3]  # in both lists beats top of only one
    assert scores[1] == 1 / 61 + 1 / 63
    assert set(scores) == {1, 2, 3, 4}


def test_citation_check_flags_invented_ids_and_uncited_claims() -> None:
    answer = (
        "Tesco's revenue was £73,712m for the 53 weeks to February 2026 [S1].\n"
        "Operating profit was £2,985m [S2][S9].\n"
        "**Key risks**\n"
        "- The company faces intense competition in UK grocery retail.\n"
        "Sources:"
    )
    check = check_citations(answer, n_sources=3)
    assert check.cited_ids == {"S1", "S2"}
    assert check.invalid == ["S9"]  # never provided: a hallucinated citation
    assert check.uncited == ["The company faces intense competition in UK grocery retail."]


def test_citation_check_accepts_grouped_ids() -> None:
    check = check_citations("Both years show a profit of £2m and £3m [S1, S3].", 3)
    assert check.cited_ids == {"S1", "S3"} and not check.invalid and not check.uncited


def test_sources_are_wrapped_and_attributes_escaped() -> None:
    chunk = RetrievedChunk(
        chunk_id=7, document_id=1, made_up_date=dt.date(2026, 2, 28), page_start=44,
        page_end=45, section='Risks "and" <uncertainties>', content="Body text.", rrf_score=0.1,
    )  # fmt: skip
    rendered = render_sources([chunk])
    assert rendered.startswith("<sources>\n<source ")
    assert 'id="S1" period_end="2026-02-28" pages="44-45"' in rendered
    assert "&quot;and&quot; &lt;uncertainties&gt;" in rendered  # can't break out of the tag


def test_names_period_detects_years_and_comparisons() -> None:
    from kyb_copilot.rag.retrieval import names_period

    for q in ["What was PBT in 2023/24?", "How did cash change versus last year?",
              "Is revenue growing?", "Compare the dividend with the prior year",
              "When were the 2025 accounts approved?"]:  # fmt: skip
        assert names_period(q), q
    for q in ["What was Tesco's operating profit last year?", "Who audits the accounts?",
              "Is the company a going concern?"]:  # fmt: skip
        assert not names_period(q), q
