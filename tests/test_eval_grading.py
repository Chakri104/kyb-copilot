import datetime as dt

from evals.ask.grading import JudgeVerdict, combine, fact_results, retrieval_metrics
from kyb_copilot.rag.retrieval import RetrievedChunk


def chunk(period: str, start: int, end: int | None = None) -> RetrievedChunk:
    return RetrievedChunk(1, 1, dt.date.fromisoformat(period), start, end or start, "s", "t", 0.0)


def test_numbers_must_stand_alone() -> None:
    facts = [{"label": "employees", "any_of": ["0"]}, {"label": "pbt", "any_of": ["2,403"]}]
    assert fact_results("In 2026 there were 12,403 staff.", facts) == {
        "employees": False,
        "pbt": False,
    }
    assert fact_results("0 employees; PBT £2,403m.", facts) == {"employees": True, "pbt": True}


def test_fact_forms_are_normalised() -> None:
    facts = [{"label": "rev", "any_of": ["73.7bn"]}, {"label": "div", "any_of": ["14.5p"]}]
    assert all(fact_results("Revenue was £73.7 billion and the dividend 14.5 p.", facts).values())


def test_retrieval_needs_right_period_and_page() -> None:
    evidence = [{"period": "2026-02-28", "pages": [123]}, {"period": "2024-02-24", "pages": [3]}]
    final = [chunk("2025-02-26", 123), chunk("2026-02-28", 122, 124)]
    cands = final + [chunk("2024-02-24", 3)]
    m = retrieval_metrics(evidence, final, cands)
    assert m == {"recall_at_6": 0.5, "recall_cand": 1.0, "mrr": 0.5}  # wrong year doesn't count


def verdict(**kw: object) -> JudgeVerdict:
    base = dict(unsupported_claims=[], answers_question=True, says_not_available=False,
                contradicts_reference=False, explanation="", model="j", input_tokens=1,
                output_tokens=1)  # fmt: skip
    return JudgeVerdict(**{**base, **kw})  # type: ignore[arg-type]


def test_correct_requires_all_facts_and_no_unsupported_claims() -> None:
    case = {"answerable": True}
    assert combine(case, {"a": True}, verdict(), {}, [], 0)["correct"] == 1.0
    assert combine(case, {"a": True, "b": False}, verdict(), {}, [], 0)["correct"] == 0.0
    assert (
        combine(case, {"a": True}, verdict(unsupported_claims=["x"]), {}, [], 0)["correct"] == 0.0
    )


def test_unanswerable_needs_abstention() -> None:
    case = {"answerable": False}
    assert combine(case, {}, verdict(says_not_available=True), {}, [], 0)["correct"] == 1.0
    g = combine(case, {}, verdict(says_not_available=False), {}, [], 0)
    assert g["correct"] == 0.0 and g["abstained"] == 0.0 and "fact_recall" not in g


def test_context_recall_checks_the_text_not_just_the_page() -> None:
    from evals.ask.grading import context_metrics

    facts = [{"label": "pbt", "any_of": ["2,403"]}]
    same_page_wrong_line = RetrievedChunk(
        1, 1, dt.date(2026, 2, 28), 123, 123, "s", "Revenue 73,712", 0
    )
    right_line = RetrievedChunk(
        2, 1, dt.date(2026, 2, 28), 123, 123, "s", "Profit before tax 2,403", 0
    )
    m = context_metrics(facts, [same_page_wrong_line], [same_page_wrong_line, right_line])
    assert m == {"context_recall": 0.0, "context_recall_cand": 1.0}


def test_honest_miss_is_separated_from_wrong_answers() -> None:
    case = {"answerable": True}
    honest = combine(case, {"a": False}, verdict(says_not_available=True), {}, [], 0)
    wrong = combine(case, {"a": False}, verdict(unsupported_claims=["made up"]), {}, [], 0)
    assert honest["honest_miss"] == 1.0 and wrong["honest_miss"] == 0.0
