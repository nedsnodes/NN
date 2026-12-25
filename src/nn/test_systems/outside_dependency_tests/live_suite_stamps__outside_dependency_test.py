"""outside_dependency_test: every live-test suite has run within the last 8 days, so a stopped timer can't fail silently."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from nn.test_systems.live_test_result__common import live_test_last_run_stamp
from nn.test_systems.live_test_timer_run.live_test_timer_run import LIVE_TEST_SUITES
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import validate_live_suite_stamp_age

RESULTS_FOLDER = Path.home() / ".local" / "state" / "nn-tests"


@pytest.mark.parametrize("suite", [suite.name for suite in LIVE_TEST_SUITES])
def test_live_suite_ran_recently(suite: str) -> None:
    validate_live_suite_stamp_age(suite, live_test_last_run_stamp(RESULTS_FOLDER, suite), datetime.now(UTC))
