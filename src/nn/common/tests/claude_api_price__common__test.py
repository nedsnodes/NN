import pytest

from nn.common.claude_api_price__common import price_turn


def test_price_turn_opus_with_1h_cache_write():
    usage = {"input_tokens": 1_000_000, "output_tokens": 0, "cache_read_input_tokens": 1_000_000, "cache_creation": {"ephemeral_1h_input_tokens": 1_000_000}}
    assert price_turn("claude-opus-5-5", usage) == pytest.approx(4 + 0.20 + 8)


def test_price_turn_prices_cache_writes_that_the_split_leaves_out_as_5m_writes():
    split = {"ephemeral_1h_input_tokens": 1_000_000, "ephemeral_5m_input_tokens": 0}
    assert price_turn("claude-opus-5-6", {"cache_creation_input_tokens": 3_000_000, "cache_creation": split}) == pytest.approx(8 + 2 * 5)


def test_price_turn_unknown_model_is_free():
    assert price_turn("<synthetic>", {"output_tokens": 10}) == 0.0
    assert price_turn(None, {"output_tokens": 10}) == 0.0


@pytest.mark.parametrize(("model", "expected"), [("claude-opus-5-6", 4 + 0.20 + 20), ("claude-sonnet-5-6", 2 + 0.10 + 10)])
def test_price_turn_5_6_models_have_their_own_rates_not_the_5_0_prefix_match(model, expected):
    # Without their own rows, "claude-opus-5-6" would prefix-match "claude-opus-5" and be priced at Opus 5's rates.
    usage = {"input_tokens": 1_000_000, "output_tokens": 1_000_000, "cache_read_input_tokens": 1_000_000}
    assert price_turn(model, usage) == pytest.approx(expected)


def test_price_turn_adds_the_requests_that_are_not_in_the_usages_own_counts():
    own = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}
    messages = [{"type": "message", "input_tokens": 400_000}, {"type": "message", "input_tokens": 600_000, "output_tokens": 1_000_000}]
    advisor = {"type": "advisor_message", "model": "claude-fable-5-2", "input_tokens": 1_000_000, "output_tokens": 1_000_000}
    unnamed = {"type": "another_kind", "input_tokens": 1_000_000}
    assert price_turn("claude-opus-5-6", own | {"iterations": messages}) == pytest.approx(4 + 20)
    assert price_turn("claude-opus-5-6", own | {"iterations": [messages[0], advisor, unnamed, messages[1]]}) == pytest.approx((4 + 20) + (8 + 40) + 4)
