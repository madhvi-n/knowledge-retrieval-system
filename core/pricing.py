"""What a model call costs.

PLACEHOLDER PRICES: the numbers below are illustrative, not a price list. Set real ones with the
MODEL_PRICES_JSON environment variable (see api/config.py) or by editing this table.
"""

PRICES_USD_PER_MILLION: dict[str, tuple[float, float]] = {
    # model id -> (input, output) US dollars per million tokens. PLACEHOLDERS.
    "claude-haiku-4-5-20251001": (1.00, 5.00),
    "claude-sonnet-5-5": (3.00, 15.00),
    "claude-opus-5-5": (15.00, 75.00),
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-3.8-flash": (0.30, 2.50),
    # Embedding models: input only.
    "gemini-embedding-001": (0.15, 0.0),
    "BAAI/bge-small-en-v1.5": (0.0, 0.0),  # runs locally, so no per-token cost
}


def cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    overrides: dict[str, tuple[float, float]] | None = None,
) -> float:
    """Dollars for one call: tokens times the per-million price. Unknown models cost 0.0.

    The prices are PLACEHOLDERS (see the module note). `overrides` wins over the built-in table.
    """
    prices = {**PRICES_USD_PER_MILLION, **(overrides or {})}
    price_in, price_out = prices.get(model, (0.0, 0.0))
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000
