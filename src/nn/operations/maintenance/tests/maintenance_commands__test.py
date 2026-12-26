from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SOURCE = Path(__file__).parents[4]  # the folder that holds nn
COMMANDS = [
    "agent_temp_files_delete",
    "disk_space_check",
    "failed_calls_digest",
    "github_workflow_push_audit",
    "instructions_export_drift_check",
    "leftover_processes_stop",
    "mac_files_push",
    "scratchpad_entries_archive",
    "transcript_sweep",
    "transcript_sweep_timer_run",
]


@pytest.fixture(scope="module")
def source_copy(tmp_path_factory: pytest.TempPathFactory) -> Path:
    copy = tmp_path_factory.mktemp("copy") / "src"
    shutil.copytree(SOURCE / "nn", copy / "nn", ignore=shutil.ignore_patterns("__pycache__", ".venv", "tests", "docs"))
    return copy


@pytest.mark.parametrize("broken_code", ["import nn.no_such_module", "raise RuntimeError('broken')", "def ("], ids=["import", "raise", "syntax"])
@pytest.mark.parametrize("command", COMMANDS)
def test_command_that_cannot_import_its_own_code(source_copy: Path, tmp_path: Path, command: str, broken_code: str) -> None:
    module = source_copy / "nn/operations/maintenance" / command / f"{command}.py"  # the module that the contract imports the command from
    original = module.read_text()
    module.write_text(broken_code + "\n")
    # With no PATH and an empty home folder, a command that runs all the same reaches no outside program.
    environment = {"HOME": str(tmp_path), "PATH": "", "PYTHONPATH": str(source_copy), "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        done = subprocess.run(
            [sys.executable, "-m", f"nn.operations.maintenance.{command}"],
            check=False,
            env=environment,
            cwd=tmp_path,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
    finally:
        module.write_text(original)
    assert done.returncode == 2
    output = json.loads(done.stdout)
    assert output["output_state"] == "error"
    assert output["reasons"] and all(isinstance(reason, str) for reason in output["reasons"])
    assert done.stderr.startswith(command) and "Traceback" not in done.stderr
