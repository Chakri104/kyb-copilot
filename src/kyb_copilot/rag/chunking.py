"""Split page Markdown into retrieval chunks.

Rules (from measuring Tesco's pages against bge-small's 512-token input limit):
- a heading starts a new chunk, and every chunk remembers its section;
- chunks hold at most `max_tokens` tokens, counted with the embedding model's tokenizer;
- tables are only ever split between rows, and each piece repeats the header row;
- chunks may run across a page break; page_start/page_end record the span for citations.
"""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Literal

TokenCounter = Callable[[str], int]

_HEADING = re.compile(r"^#{1,6}\s+(.+)$")
_BOLD_LINE = re.compile(r"^\*\*([^*]+)\*\*:?$")  # OCR often renders headings as bold lines
_SENTENCE_END = re.compile(r"(?<=[.!?;:])\s+")
_TABLE_SEPARATOR = re.compile(r"^\|[\s:|-]+\|?$")


@dataclass(frozen=True)
class Page:
    number: int
    text: str


@dataclass(frozen=True)
class Block:
    kind: Literal["heading", "table", "text"]
    text: str
    page: int


@dataclass(frozen=True)
class Chunk:
    text: str
    section: str | None
    page_start: int
    page_end: int
    token_count: int


def _as_heading(line: str) -> str | None:
    m = _HEADING.match(line)
    if m is None:
        bold = _BOLD_LINE.match(line)
        # A short bold line with real words is a heading; "**68%**" is not.
        if bold and len(bold.group(1).split()) <= 12 and re.search(r"[A-Za-z]{3}", bold.group(1)):
            m = bold
    return m.group(1).strip().strip("*").strip() if m else None


def split_blocks(pages: list[Page]) -> list[Block]:
    blocks: list[Block] = []
    for page in pages:
        if page.text.strip() in ("", "[blank page]"):
            continue
        buf: list[str] = []
        kind: Literal["table", "text"] | None = None

        def flush(page_no: int = page.number) -> None:
            nonlocal buf, kind
            if buf and kind:
                blocks.append(Block(kind, "\n".join(buf), page_no))
            buf, kind = [], None

        for raw in page.text.splitlines():
            line = raw.strip()
            if not line:
                flush()
                continue
            if line.startswith("|"):
                if kind != "table":
                    flush()
                    kind = "table"
                buf.append(line)
                continue
            if kind == "table":
                flush()
            heading = _as_heading(line)
            if heading:
                flush()
                blocks.append(Block("heading", heading, page.number))
                continue
            kind = "text"
            buf.append(line)
        flush()
    return blocks


def _pack(units: list[str], count: TokenCounter, max_tokens: int, sep: str) -> Iterator[str]:
    """Greedily join units into pieces of at most max_tokens (a unit never splits)."""
    current: list[str] = []
    for unit in units:
        candidate = sep.join([*current, unit])
        if current and count(candidate) > max_tokens:
            yield sep.join(current)
            current = [unit]
        else:
            current.append(unit)
    if current:
        yield sep.join(current)


def _split_words(text: str, count: TokenCounter, max_tokens: int) -> Iterator[str]:
    yield from _pack(text.split(), count, max_tokens, " ")


def _cells(line: str) -> list[str]:
    return [c.strip().replace("<br>", " ").strip() for c in line.strip().strip("|").split("|")]


def _split_row(header_line: str, row: str, count: TokenCounter, max_tokens: int) -> Iterator[str]:
    """A single row too big for one chunk (e.g. paragraphs inside cells).

    Rewrite it as labelled text ("Principal risk: People. Key responses: ...") and split
    at sentence ends, starting every piece with the row's first cell so it stays findable.
    """
    # strict=False on purpose: OCR'd rows can have a different cell count from the header.
    pairs = zip(_cells(header_line), _cells(row), strict=False)
    labelled = [f"{n}: {v}" if n else v for n, v in pairs if v]
    if not labelled:
        return
    lead = labelled[0][:200]
    for piece in _pack(_SENTENCE_END.split(" ".join(labelled)), count, max_tokens // 2, " "):
        text = piece if piece.startswith(lead) else f"{lead} (continued) {piece}"
        if count(text) <= max_tokens:
            yield text
        else:
            yield from _split_words(text, count, max_tokens)


def _split_oversized(block: Block, count: TokenCounter, max_tokens: int) -> Iterator[str]:
    if count(block.text) <= max_tokens:
        yield block.text
        return
    if block.kind == "table":
        lines = block.text.splitlines()
        header_len = 2 if len(lines) > 1 and _TABLE_SEPARATOR.match(lines[1]) else 1
        header, rows = lines[:header_len], lines[header_len:]
        budget = max_tokens - count("\n".join(header))
        if rows and budget > 0:
            for piece in _pack(rows, count, budget, "\n"):
                if count(piece) <= budget:
                    yield "\n".join([*header, piece])
                else:  # _pack only exceeds the budget with a single oversized row
                    yield from _split_row(header[0], piece, count, max_tokens)
            return
    # Prose (or a pathological table): split at sentence ends, then words.
    for piece in _pack(_SENTENCE_END.split(block.text), count, max_tokens, " "):
        if count(piece) <= max_tokens:
            yield piece
        else:
            yield from _split_words(piece, count, max_tokens)


def chunk_pages(
    pages: list[Page], count: TokenCounter, max_tokens: int = 400, min_tokens: int = 100
) -> list[Chunk]:
    """min_tokens: a heading only closes the current chunk once it holds this much, so
    infographic pages (a heading over every one-line caption) don't become dozens of
    near-empty chunks; small neighbouring sections are merged instead."""
    chunks: list[Chunk] = []
    parts: list[str] = []
    part_pages: list[int] = []
    has_body = False
    last_was_heading = False
    section: str | None = None
    sections: list[str] = []  # section names covered by the current chunk

    def emit() -> None:
        nonlocal parts, part_pages, has_body, sections
        if has_body:
            text = "\n\n".join(parts)
            label = "; ".join(sections[:3]) or None
            chunks.append(Chunk(text, label, min(part_pages), max(part_pages), count(text)))
        parts, part_pages, has_body, sections = [], [], False, []

    for block in split_blocks(pages):
        if block.kind == "heading":
            if has_body and count("\n\n".join(parts)) >= min_tokens:
                emit()
            section = block.text
            if last_was_heading and sections:
                sections[-1] = (
                    section  # "Strategic report" then "Principal risks": keep the specific one
                )
            elif section not in sections:
                sections.append(section)
            parts.append(f"## {block.text}")
            part_pages.append(block.page)
            last_was_heading = True
            continue
        for piece in _split_oversized(block, count, max_tokens):
            if has_body and count("\n\n".join([*parts, piece])) > max_tokens:
                emit()
                sections = [section] if section else []
            parts.append(piece)
            part_pages.append(block.page)
            has_body = True
            last_was_heading = False
    emit()
    return chunks
