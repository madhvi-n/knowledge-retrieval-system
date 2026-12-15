import pytest

from core.pricing import PRICES_USD_PER_MILLION, UNKNOWN_MODEL_PRICE, cost_usd


def test_cost_is_tokens_times_the_per_million_price() -> None:
    price_in, price_out = PRICES_USD_PER_MILLION["claude-sonnet-5-5"]
    assert cost_usd("claude-sonnet-5-5", 2_000_000, 500_000) == pytest.approx(2 * price_in + 0.5 * price_out)


def test_an_unknown_model_is_billed_at_the_highest_price_never_for_free() -> None:
    assert cost_usd("no-such-model", 1_000_000, 1_000_000) == pytest.approx(sum(UNKNOWN_MODEL_PRICE))  # never free


def test_local_embeddings_are_free_and_embeddings_have_no_output_price() -> None:
    assert cost_usd("BAAI/bge-small-en-v1.5", 1_000_000, 0) == 0.0
    assert PRICES_USD_PER_MILLION["gemini-embedding-001"][1] == 0.0


def test_overrides_win_over_the_table() -> None:
    assert cost_usd("claude-sonnet-5-5", 1_000_000, 0, {"claude-sonnet-5-5": (7.0, 0.0)}) == pytest.approx(7.0)
    assert cost_usd("my-model", 1_000_000, 1_000_000, {"my-model": (1.0, 2.0)}) == pytest.approx(3.0)
