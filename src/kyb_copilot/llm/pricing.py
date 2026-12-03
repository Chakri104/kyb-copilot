"""Approximate list prices (USD per million tokens) for cost reporting.

Check https://platform.claude.com/docs/en/about-claude/pricing before relying on
these; they are only used to print estimates, never to bill anyone.
"""

PRICES_PER_MTOK: dict[str, tuple[float, float]] = {
    # model: (input, output)
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}


# Prompt caching, as multiples of the input price: writes (5-minute TTL) and reads.
CACHE_WRITE_MULT = 1.25
CACHE_READ_MULT: dict[str, float] = {"claude-opus-5-5": 0.05, "claude-sonnet-5-5": 0.05}
DEFAULT_CACHE_READ_MULT = 0.1


def estimate_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_write_tokens: int = 0,
    cache_read_tokens: int = 0,
) -> float | None:
    """input_tokens are the uncached ones, as the API's usage block reports them."""
    prices = PRICES_PER_MTOK.get(model)
    if prices is None:
        return None
    read_mult = CACHE_READ_MULT.get(model, DEFAULT_CACHE_READ_MULT)
    effective_input = (
        input_tokens + cache_write_tokens * CACHE_WRITE_MULT + cache_read_tokens * read_mult
    )
    return effective_input / 1e6 * prices[0] + output_tokens / 1e6 * prices[1]
