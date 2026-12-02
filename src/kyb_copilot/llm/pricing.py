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


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float | None:
    prices = PRICES_PER_MTOK.get(model)
    if prices is None:
        return None
    return input_tokens / 1e6 * prices[0] + output_tokens / 1e6 * prices[1]
