import pytest

from nn.claude_api_price__shared import price_turn


def test_price_turn_opus_with_1h_cache_write():
    usage = {"input_tokens": 1_000_000, "output_tokens": 0, "cache_read_input_tokens": 1_000_000, "cache_creation": {"ephemeral_1h_input_tokens": 1_000_000}}
    assert price_turn("claude-opus-5-5", usage) == pytest.approx(4 + 0.20 + 8)


def test_price_turn_unknown_model_is_free():
    assert price_turn("<synthetic>", {"output_tokens": 10}) == 0.0
    assert price_turn(None, {"output_tokens": 10}) == 0.0
