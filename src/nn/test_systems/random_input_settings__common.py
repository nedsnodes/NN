"""How much random input a test tries: little, and always the same, beside the other tests, or much new input at night (test_systems__contract, section 5).

nn_gdocs' tests import this file through a symlink in their folder, because nn_gdocs is a uv project of its own.
"""

from __future__ import annotations

import os

from hypothesis import HealthCheck, settings


def random_input_settings(short_examples: int = 50, long_examples: int = 500) -> settings:
    """The decorator for a test with Hypothesis. Its file is named random_input_WHAT__test.py, so that all_tests_timer_run finds it."""
    is_long = os.environ.get("PYTEST_RANDOM_INPUT") == "long"
    return settings(
        max_examples=long_examples if is_long else short_examples,
        derandomize=not is_long,  # else a merge could fail by chance
        database=None,
        deadline=None,  # ned-box is often busy
        suppress_health_check=[HealthCheck.too_slow],
    )
