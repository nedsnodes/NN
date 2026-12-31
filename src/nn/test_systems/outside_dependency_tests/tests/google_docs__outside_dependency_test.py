"""outside_dependency_test: nn-gdocs still logs in and changes real docs as it should, and its MCP server still answers.

It writes only to the scratch docs of nn_gdocs_end_to_end_test, and takes turns with that command.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from nn.common.file_lock__common import hold_lock
from nn.test_systems.nn_gdocs_end_to_end_test.nn_gdocs_end_to_end_test import LANES, lock_file
from nn.test_systems.nn_gdocs_end_to_end_test.random_edits import run_random_edits
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import (
    OutsideDependencyFailed,
    OutsideDependencyStepMalfunctioned,
    validate_mcp_whoami,
    validate_nn_gdocs_accounts,
)

LOCK_WAIT_S = 5 * 60  # all outside_dependency_tests together get 20 minutes
NN_GDOCS_BIN = Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin"


def test_nn_gdocs_logins() -> None:
    validate_nn_gdocs_accounts(NN_GDOCS_BIN / "nn-gdocs", subprocess.run)


def test_nn_gdocs_random_edits() -> None:
    with hold_lock(lock_file(Path.home()), LOCK_WAIT_S) as is_mine:
        if not is_mine:
            raise OutsideDependencyStepMalfunctioned("another run has held the scratch docs all the time")
        report = run_random_edits([str(NN_GDOCS_BIN / "nn-gdocs")], LANES, time.strftime("%Y-%m-%d"), range(9), limit_s=120)
    if report.failures:  # first, because a run that was cut short can have found some before
        raise OutsideDependencyFailed(f"seed {report.seed}: {report.failures}")
    if report.unavailable:
        raise OutsideDependencyStepMalfunctioned(report.unavailable)


def test_nn_gdocs_mcp_server_whoami() -> None:
    for account in validate_nn_gdocs_accounts(NN_GDOCS_BIN / "nn-gdocs", subprocess.run):
        validate_mcp_whoami([str(NN_GDOCS_BIN / "nn-gdocs-mcp")], account)
