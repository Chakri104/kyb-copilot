from kyb_copilot.rag.chunking import Page, chunk_pages, split_blocks


def words(text: str) -> int:
    """Stand-in token counter: one token per word, easy to reason about."""
    return len(text.split())


def test_blocks_detect_headings_tables_and_skip_blank_pages() -> None:
    pages = [
        Page(1, "# Strategic report\n\nWe sell food.\n\n**Principal risks**\nRisk text."),
        Page(2, "[blank page]"),
        Page(3, "| Item | £m |\n|---|---|\n| Revenue | 10 |\nAfter table."),
    ]
    kinds = [(b.kind, b.page) for b in split_blocks(pages)]
    assert kinds == [
        ("heading", 1), ("text", 1), ("heading", 1), ("text", 1),
        ("table", 3), ("text", 3),
    ]  # fmt: skip


def test_bold_numbers_are_not_headings() -> None:
    (block,) = split_blocks([Page(1, "**68%**")])
    assert block.kind == "text"


def test_headings_start_chunks_and_set_section() -> None:
    pages = [Page(1, "# Risks\n\nSupply chain risk.\n\n# Dividends\n\nWe paid 13p.")]
    chunks = chunk_pages(pages, words, max_tokens=50, min_tokens=0)
    assert [(c.section, c.text) for c in chunks] == [
        ("Risks", "## Risks\n\nSupply chain risk."),
        ("Dividends", "## Dividends\n\nWe paid 13p."),
    ]


def test_consecutive_headings_stay_with_their_text() -> None:
    pages = [Page(1, "# Strategic report\n## Principal risks\n\nRisk one.")]
    (chunk,) = chunk_pages(pages, words, max_tokens=50)
    assert chunk.section == "Principal risks"
    assert chunk.text.startswith("## Strategic report\n\n## Principal risks")


def test_long_prose_splits_at_sentences_within_budget() -> None:
    text = " ".join(f"Sentence number {i} is here." for i in range(40))  # 200 words
    chunks = chunk_pages([Page(1, text)], words, max_tokens=50)
    assert len(chunks) >= 4
    assert all(c.token_count <= 50 for c in chunks)
    assert all(c.text.endswith(".") for c in chunks)  # no sentence cut in half


def test_big_table_splits_between_rows_and_repeats_header() -> None:
    header = "| Line item | 2026 £m | 2025 £m |\n|---|---|---|"
    rows = "\n".join(f"| Item {i} | {i} | {i + 1} |" for i in range(30))
    chunks = chunk_pages([Page(7, f"{header}\n{rows}")], words, max_tokens=40)
    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk.text.startswith(header)  # each piece is a readable table
        assert chunk.token_count <= 40
    all_rows = [r for c in chunks for r in c.text.splitlines()[2:]]
    assert all_rows == rows.splitlines()  # every row kept, in order, none duplicated


def test_chunks_record_page_span() -> None:
    pages = [Page(4, "# Going concern\n\nPart one of the statement."), Page(5, "Part two.")]
    (chunk,) = chunk_pages(pages, words, max_tokens=50)
    assert (chunk.page_start, chunk.page_end) == (4, 5)


def test_heading_only_document_produces_no_chunks() -> None:
    assert chunk_pages([Page(1, "# Title\n## Subtitle")], words) == []


def test_small_sections_are_merged_until_min_tokens() -> None:
    page = "\n\n".join(f"# Pillar {i}\n\nOne short caption here." for i in range(6))
    chunks = chunk_pages([Page(9, page)], words, max_tokens=400, min_tokens=12)
    # Each section is 7 "tokens", so two sections reach min_tokens=12 and close a chunk.
    assert len(chunks) == 3  # not 6 near-empty chunks
    assert chunks[0].section == "Pillar 0; Pillar 1"
    assert all("One short caption" in c.text for c in chunks)


def test_oversized_table_row_becomes_labelled_text_pieces() -> None:
    header = "| Principal risk | Key responses and controls |\n|---|---|"
    long_cell = " ".join(f"Control {i} is applied weekly." for i in range(60))  # ~300 words
    table = f"{header}\n| **People** | {long_cell} |\n| Liquidity | Short. |"
    chunks = chunk_pages([Page(44, table)], words, max_tokens=80)
    assert all(c.token_count <= 80 for c in chunks)
    people = [c for c in chunks if "People" in c.text]
    assert len(people) > 1
    assert all(c.text.startswith("Principal risk: **People**") for c in people)
    assert "Key responses and controls: Control 0" in people[0].text
    assert any("| Liquidity | Short. |" in c.text for c in chunks)  # normal rows stay a table
