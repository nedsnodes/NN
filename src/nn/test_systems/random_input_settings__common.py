"""How much random input a test tries: little, and always the same, beside the other tests, or much new input at night (test_systems__contract, section 5).

nn_gdocs' tests import this file through a symlink in their folder, because nn_gdocs is a uv project of its own.
"""

from __future__ import annotations

import os

from hypothesis import HealthCheck, settings
from hypothesis.internal.conjecture import providers


def random_input_settings(short_examples: int = 50, long_examples: int = 500) -> settings:
    """The decorator for a test with Hypothesis. Its file is named random_input_WHAT__test.py, so that all_tests_timer_run finds it."""
    is_long = os.environ.get("PYTEST_RANDOM_INPUT") == "long"
    if not is_long:
        # Hypothesis also tries constants that it finds in the source of every loaded module of ours. So the input would depend on which other tests
        # run in the same process, and on any change of those modules. It has no setting for this, so its collector is replaced by an empty result.
        providers._get_local_constants = lambda: providers._local_constants
    return settings(
        max_examples=long_examples if is_long else short_examples,
        derandomize=not is_long,  # else, and without the lines above, a merge could fail by chance
        database=None,
        deadline=None,  # ned-box is often busy
        suppress_health_check=[HealthCheck.too_slow],
    )
