"""outside_dependency_test: every end_to_end_test suite has run within the last 8 days, so a stopped timer can't fail silently."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from nn.test_systems.end_to_end_test_timer_run.end_to_end_test_timer_run import END_TO_END_TEST_SUITES
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import validate_end_to_end_test_stamp_age
from nn.test_systems.test_run_record__common import recorded_last_run_stamp

RESULTS_FOLDER = Path.home() / ".local" / "state" / "nn-tests"


@pytest.mark.parametrize("suite", [suite.name for suite in END_TO_END_TEST_SUITES])
def test_end_to_end_test_ran_recently(suite: str) -> None:
    validate_end_to_end_test_stamp_age(suite, recorded_last_run_stamp(RESULTS_FOLDER, suite), datetime.now(UTC))
