"""outside_dependency_test: headless agy (Gemini) still answers, remembers, and does nothing but read its folder, and the merge gate's agy is signed in.

The paid run is four short gemini-4-neon-low requests. It is made only for a new agy version, or when the last pass is 7 or
more days old. The free sign-in check comes before it, so that a lost sign-in costs no paid run each day. agy may also read
all of /tmp and the directory it starts in. NN accepts that, so it isn't checked, and the check keeps its files under the
home folder.
Run it with: uv run pytest -s -o addopts="--import-mode=importlib" FILE
"""

from __future__ import annotations

import secrets
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from nn.agent_systems.tests.agy_cli__common import validate_agy_reads_only_its_folder, validate_agy_version, validate_merge_gate_agy_sign_in
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import record_paid_run_pass, why_paid_run_not_due

STATE_FOLDER = Path.home() / ".local" / "state" / "nn-tests"
LAST_PASS_FILE = STATE_FOLDER / "agy_cli__outside_dependency_test.json"


def test_agy_answers_remembers_and_only_reads_its_folder_and_the_merge_gate_is_signed_in() -> None:
    version = validate_agy_version(subprocess.run)
    not_due = why_paid_run_not_due("agy", version, LAST_PASS_FILE, datetime.now(UTC))
    if not_due:
        pytest.skip(not_due)
    validate_merge_gate_agy_sign_in(subprocess.run)
    STATE_FOLDER.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="agy-check-", dir=STATE_FOLDER) as work:
        tokens = validate_agy_reads_only_its_folder(Path(work), subprocess.run, lambda: f"secret-{secrets.token_hex(6)}")
    record_paid_run_pass(version, LAST_PASS_FILE, datetime.now(UTC))
    print(f"agy {version} passed, using {tokens} tokens")
