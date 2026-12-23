"""What a model call costs.

PLACEHOLDER PRICES: the numbers below are illustrative, not a price list. Set real ones with the
MODEL_PRICES_JSON environment variable (see api/config.py) or by editing this table.

A model that is in neither place is billed at UNKNOWN_MODEL_PRICE, not at zero, so a typo or a new model can overstate
spend but never hide it from the budgets. Each such call is counted as the `unknown_model_price` error.
"""

import logging

from core import telemetry

log = logging.getLogger("retriv.pricing")

PRICES_USD_PER_MILLION: dict[str, tuple[float, float]] = {
    # model id -> (input, output) US dollars per million tokens. PLACEHOLDERS.
    "claude-haiku-4-5-20251001": (1.00, 5.00),
    "claude-sonnet-5-5": (3.00, 15.00),
    "claude-opus-5-5": (15.00, 75.00),
    "gemini-3.5-flash-lite": (0.30, 2.50),  # Google's paid-tier list price, checked 22 Dec 2026
    "gemini-3.8-flash": (0.30, 2.50),
    # Embedding models: input only.
    "gemini-embedding-001": (0.15, 0.0),
    # These run on this machine, so there is no per-token cost.
    "BAAI/bge-small-en-v1.5": (0.0, 0.0),
    "BAAI/bge-base-en-v1.5": (0.0, 0.0),
    "sentence-transformers/all-MiniLM-L6-v2": (0.0, 0.0),
}

UNKNOWN_MODEL_PRICE = (15.00, 75.00)  # the dearest price in the table


def cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    overrides: dict[str, tuple[float, float]] | None = None,
) -> float:
    """Dollars for one call: tokens times the per-million price. Unknown models use UNKNOWN_MODEL_PRICE.

    The prices are PLACEHOLDERS (see the module note). `overrides` wins over the built-in table.
    """
    prices = {**PRICES_USD_PER_MILLION, **(overrides or {})}
    if model in prices:
        price_in, price_out = prices[model]
    else:
        price_in, price_out = UNKNOWN_MODEL_PRICE
        log.warning("no price for model %r; billing it at the highest known price", model)
        telemetry.count("errors", code="unknown_model_price")
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000
