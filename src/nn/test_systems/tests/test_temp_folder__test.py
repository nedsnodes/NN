"""Normal test runs keep their temporary files in memory: the last paragraph of section 5 of test_systems__contract.

This very run may already have its temporary folder in memory. So each run that is started here gets another one, and has to change it.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import nn.conftest
from nn.test_systems.test_temp_folder__common import find_test_memory_folder

MEMORY = Path("/dev/shm")
GB = 1024**3
MEMORY_IS_USABLE = MEMORY.is_dir() and os.access(MEMORY, os.W_OK) and shutil.disk_usage(MEMORY).free >= GB
needs_memory = pytest.mark.skipif(not MEMORY_IS_USABLE, reason="/dev/shm is missing or too full, so the usual folder stays")

REPORT = """
import json, os, subprocess, sys, tempfile
from pathlib import Path
AT_IMPORT = tempfile.gettempdir()
def test_report(tmp_path):
    child = [sys.executable, "-c", "import tempfile; print(tempfile.gettempdir())"]
    seen = {"variable": os.environ["TMPDIR"], "at_import": AT_IMPORT, "tempfile": tempfile.gettempdir(), "home": str(Path.home()),
            "child": subprocess.run(child, check=True, capture_output=True, text=True).stdout.strip(),
            "tmp_path": str(tmp_path), "worker": os.environ.get("PYTEST_XDIST_WORKER")}
    Path(__file__).with_suffix(".json").write_text(json.dumps(seen))
"""
NORMAL, OUTSIDE = "a__test.py", "b__outside_dependency_test.py"
PLACES = ("variable", "at_import", "tempfile", "child", "tmp_path", "home")

# Python runs a sitecustomize.py on PYTHONPATH at its start. All its ways to ask for the free space use os.statvfs.
FULL_DISK = """
import os
from types import SimpleNamespace
os.statvfs = lambda path: SimpleNamespace(f_frsize=4096, f_bsize=4096, f_blocks=10**9, f_bfree=10, f_bavail=10)
"""


def _pytest_run(tmp_path: Path, *arguments: str, **variables: str) -> tuple[dict[str, str], Path]:
    """Run pytest at the top of a small repository with both conftest.py files. Return what the test saw, and the usual folder."""
    top, usual = tmp_path / "repo", tmp_path / "usual"
    folder = top / "src" / "nn"
    folder.mkdir(parents=True)
    usual.mkdir()
    own = Path(nn.conftest.__file__)
    shutil.copy(own, folder / "conftest.py")
    shutil.copy(own.parents[1] / "conftest.py", top / "src" / "conftest.py")
    (top / "pytest.ini").write_text("[pytest]\npython_files = *__test.py *__outside_dependency_test.py\n", encoding="utf-8")
    name = OUTSIDE if any(OUTSIDE in argument for argument in arguments) else NORMAL
    (folder / name).write_text(REPORT, encoding="utf-8")
    environment = {**{key: value for key, value in os.environ.items() if not key.startswith("PYTEST_")}, "TMPDIR": str(usual), **variables}
    command = [sys.executable, "-m", "pytest", "-q", "--import-mode=importlib", *arguments]
    done = subprocess.run(command, cwd=top, env=environment, check=False, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout[-500:]
    return json.loads((folder / name).with_suffix(".json").read_text(encoding="utf-8")), usual


def _outside(seen: dict[str, str], folder: Path, places=PLACES) -> dict[str, str]:
    return {place: seen[place] for place in places if not Path(seen[place]).is_relative_to(folder)}


@needs_memory
@pytest.mark.parametrize(
    ("arguments", "worker"),
    [(["-n", "2", "src"], "gw"), (["src"], None), ([f"src/nn/{NORMAL}"], None), ([], None)],
    ids=["-n 2 on src", "src", "a file", "no path"],
)
def test_a_normal_run_keeps_everything_in_memory(tmp_path, arguments, worker) -> None:
    seen, usual = _pytest_run(tmp_path, *arguments)
    assert (seen["worker"] or "").startswith(worker or "") and bool(seen["worker"]) == bool(worker)
    assert _outside(seen, MEMORY) == {}
    assert list(usual.iterdir()) == [], "nothing may be left in the usual folder"


@needs_memory
@pytest.mark.parametrize("options", [[], ["-n", "2"]], ids=["one process", "-n 2"])
def test_pytest_debug_temproot_still_says_where_tmp_path_is(tmp_path, options) -> None:
    root = tmp_path / "root"
    root.mkdir()
    seen, _ = _pytest_run(tmp_path, *options, "src", PYTEST_DEBUG_TEMPROOT=str(root))
    assert Path(seen["tmp_path"]).is_relative_to(root)
    assert _outside(seen, MEMORY, ("variable", "at_import", "tempfile", "child")) == {}


@pytest.mark.parametrize("options", [[], ["-n", "2"]], ids=["one process", "-n 2"])
def test_with_too_little_space_the_usual_folder_stays(tmp_path, options) -> None:
    (tmp_path / "start").mkdir()
    (tmp_path / "start" / "sitecustomize.py").write_text(FULL_DISK, encoding="utf-8")
    seen, usual = _pytest_run(tmp_path, *options, "src", PYTHONPATH=str(tmp_path / "start"))
    assert _outside(seen, usual) == {}


@pytest.mark.parametrize("options", [[], ["-n", "2"]], ids=["one process", "-n 2"])
def test_a_run_of_outside_dependency_tests_only_keeps_the_usual_folder(tmp_path, options) -> None:
    seen, usual = _pytest_run(tmp_path, *options, f"src/nn/{OUTSIDE}")
    assert _outside(seen, usual, ("variable", "at_import", "tempfile", "child", "tmp_path")) == {}


# --- find_test_memory_folder


def _set_free_space(monkeypatch, free: int) -> None:
    space = SimpleNamespace(f_frsize=1, f_bsize=1, f_blocks=100 * GB, f_bfree=free, f_bavail=free)
    monkeypatch.setattr(os, "statvfs", lambda path: space)


@pytest.mark.parametrize(("free", "chosen"), [(GB, True), (GB * 9 // 10, False)], ids=["1 GB free", "less"])
def test_a_folder_is_chosen_only_with_enough_space(tmp_path, monkeypatch, free, chosen) -> None:
    _set_free_space(monkeypatch, free)
    assert find_test_memory_folder(tmp_path) == (str(tmp_path) if chosen else None)


@pytest.mark.parametrize("problem", ["missing", "read-only"])
def test_a_folder_that_cannot_be_written_to_is_not_chosen(tmp_path, monkeypatch, problem) -> None:
    folder = tmp_path / "memory"
    if problem == "read-only":
        folder.mkdir(mode=0o500)
    _set_free_space(monkeypatch, 9 * GB)
    assert find_test_memory_folder(folder) is None
