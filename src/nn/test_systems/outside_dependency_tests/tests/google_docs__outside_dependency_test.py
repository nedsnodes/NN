"""outside_dependency_test: nn-gdocs still logs in and changes real docs as it should, and its MCP server still answers.

It writes only to the scratch docs of nn_gdocs_end_to_end_test, and takes turns with that command.
"""

from __future__ import annotations

import subprocess
import time
from dataclasses import asdict
from functools import partial
from pathlib import Path

from nn.common.file_lock__common import hold_lock
from nn.common.json_file__common import append_json_line
from nn.test_systems.nn_gdocs_end_to_end_test.nn_gdocs_end_to_end_test import LANES, lock_file
from nn.test_systems.nn_gdocs_end_to_end_test.random_edits__common import run_random_edits
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import (
    OUTSIDE_DEPENDENCY_DOCS_OUTAGE_PATTERN,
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
        run = partial(run_random_edits, [str(NN_GDOCS_BIN / "nn-gdocs")], LANES, time.strftime("%Y-%m-%d"), limit_s=120)
        report = run(range(9))
        if report.failures:  # one that comes only once can be a moment's trouble at Google
            report = run([failure["episode"] for failure in report.failures])
    is_outage = OUTSIDE_DEPENDENCY_DOCS_OUTAGE_PATTERN.search
    if wrong := [failure for failure in report.failures if not failure["no_answer"] and not is_outage(failure["reason"])]:
        log = Path.home() / ".local/state/NN_logs/test_systems/nn_gdocs_end_to_end_test.jsonl"  # the message is cut after 400 characters
        append_json_line(log, {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "weekly_check": True, **asdict(report)})
        raise OutsideDependencyFailed(f"the steps are in the last line of {log}; seed {report.seed}: {wrong[0]['reason']}")
    if report.failures:
        raise OutsideDependencyStepMalfunctioned(report.failures[0]["reason"])


def test_nn_gdocs_mcp_server_whoami() -> None:
    for account in validate_nn_gdocs_accounts(NN_GDOCS_BIN / "nn-gdocs", subprocess.run):
        validate_mcp_whoami([str(NN_GDOCS_BIN / "nn-gdocs-mcp")], account)
