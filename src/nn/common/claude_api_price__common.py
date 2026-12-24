"""Dollar cost of one Claude API response from its usage block, at Claude 5 list prices.

Shared by every NN tool that prices Claude Code transcripts, so there is one rate table to update.
"""

from __future__ import annotations

from typing import Any

# $ per 1M tokens: input, output, cache read. Cache writes cost 1.25x input (5 min) or 2x input (1 h).
_RATES: dict[str, tuple[float, float, float]] = {
    "claude-opus-5-6": (4, 20, 0.20),
    "claude-opus-5-5": (4, 20, 0.20),
    "claude-opus-5": (5, 25, 0.50),
    "claude-fable-5-2": (8, 40, 0.20),
    "claude-fable-5-1": (10, 50, 0.25),
    "claude-sonnet-5-6": (2, 10, 0.10),
    "claude-sonnet-5-5": (2, 10, 0.10),
    "claude-sonnet-5": (2, 10, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}


def price_turn(model: str | None, usage: dict[str, Any]) -> float:
    """Dollar cost of one API request from its usage block; 0 for unknown or synthetic models."""
    key = next((k for k in sorted(_RATES, key=len, reverse=True) if model and model.startswith(k)), None)
    if key is None:
        return 0.0
    inp, out, read = _RATES[key]
    creation = usage.get("cache_creation") or {}
    if creation:
        write5, write1 = creation.get("ephemeral_5m_input_tokens", 0) or 0, creation.get("ephemeral_1h_input_tokens", 0) or 0
    else:
        write5, write1 = 0, usage.get("cache_creation_input_tokens", 0) or 0
    total = (
        (usage.get("input_tokens", 0) or 0) * inp
        + (usage.get("cache_read_input_tokens", 0) or 0) * read
        + (usage.get("output_tokens", 0) or 0) * out
        + write5 * inp * 1.25
        + write1 * inp * 2
    )
    return total / 1e6


if __name__ == "__main__":
    import sys

    sys.stderr.write("claude_api_price__common: a library module; import price_turn from it\n")
    sys.exit(2)
