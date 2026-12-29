"""Each run of nn-gdocs is in the log of program runs (tools__contract, section 15). The log itself is tested in src/nn/common/tests/."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import nn_gdocs


def test_a_run_of_nn_gdocs_is_logged(tmp_path: Path) -> None:
    program = Path(sys.executable).with_name("nn-gdocs")
    done = subprocess.run([str(program), "read", "--help"], env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}, capture_output=True, text=True, check=True)
    assert "usage" in done.stdout
    logs = (tmp_path / ".local/state/NN_logs/tools/program_runs").glob("*.jsonl")
    first, last = [json.loads(line) for log in sorted(logs) for line in log.read_text().splitlines()]
    assert (first["program"], first["arguments"]) == ("nn-gdocs", ["read", "--help"])
    assert Path(first["checkout"]) in Path(str(nn_gdocs.__file__)).parents
    assert (last["run"], last["exit_code"]) == (first["run"], 0)


@pytest.mark.parametrize("broken", ["def (", "raise RuntimeError('broken')", ""], ids=["syntax", "exception", "no_function"])
def test_a_broken_program_run_log_does_not_stop_nn_gdocs(tmp_path: Path, broken: str) -> None:
    copy = tmp_path / "copy/nn_gdocs"
    shutil.copytree(Path(str(nn_gdocs.__file__)).parent, copy, ignore=shutil.ignore_patterns("__pycache__"))
    (copy / "program_run_log__common.py").unlink()
    (copy / "program_run_log__common.py").write_text(broken)
    script = tmp_path / "trial_script.py"
    call = f"from nn_gdocs import log_unusual_event\nassert log_unusual_event({'0a' * 16!r}, 'warning', 'The red car is late') is False"
    script.write_text(f"import nn_gdocs, sys\n{call}\nprint(nn_gdocs.__file__)\nsys.exit(3)\n")
    environment = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "PYTHONPATH": str(copy.parent)}
    done = subprocess.run([sys.executable, str(script)], env=environment, capture_output=True, text=True, check=False)
    assert (done.returncode, done.stdout, done.stderr) == (3, f"{copy / '__init__.py'}\n", "")
