"""Runs of a Python module as a program, each like python -m MODULE, without importing everything again for each one.

A helper process imports the module once, with --help, and then forks itself for each run. So each run is a process of its own,
with its own environment, folder and exit code, and what one run changes in memory never reaches another.
The helper starts with a HOME and a PATH that don't exist: what a module remembers from its import can't lead to real files or programs.
"""

from __future__ import annotations

import contextlib
import gc
import io
import json
import os
import runpy
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, NoReturn

LIMIT_S = 60


class WarmModule:
    def __init__(self, module: str) -> None:
        self.module = module
        environment = {"HOME": "/nonexistent/home", "PATH": "/nonexistent/programs", "PYTEST_VERSION": "trial"}
        self.helper = subprocess.Popen([sys.executable, "-m", __name__, module], env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def run(self, arguments: list[str], *, folder: Path, environment: dict[str, str], stdin: str = "") -> subprocess.CompletedProcess[str]:
        """Run the module. A run that takes longer than LIMIT_S ends with the exit code of SIGALRM, -14."""
        assert self.helper.stdin and self.helper.stdout
        with tempfile.TemporaryDirectory() as files:
            paths = [Path(files) / name for name in ("stdin", "stdout", "stderr")]
            paths[0].write_text(stdin)
            run = {"arguments": arguments, "folder": str(folder), "environment": environment, "files": [str(path) for path in paths]}
            self.helper.stdin.write(json.dumps(run) + "\n")
            self.helper.stdin.flush()
            answer = self.helper.stdout.readline()
            assert answer, f"the helper that runs {self.module} has ended"
            return subprocess.CompletedProcess([self.module, *arguments], int(answer), paths[1].read_text(), paths[2].read_text())

    def close(self) -> None:
        """End the helper, which stops when its stdin closes."""
        self.helper.communicate(timeout=LIMIT_S)


def _run_module(module: str, arguments: list[str]) -> NoReturn:
    sys.argv = [module, *arguments]
    runpy.run_module(module, run_name="__main__", alter_sys=True)
    raise SystemExit(0)


def _become_the_run(module: str, run: dict[str, Any]) -> NoReturn:
    """Turn this process, a fork, into one run. It ends as Python ends: with the module's exit code, or with 1 and a traceback."""
    signal.alarm(LIMIT_S)
    for number, path in enumerate(run["files"]):
        os.dup2(os.open(path, os.O_RDONLY if number == 0 else os.O_WRONLY | os.O_CREAT), number)
    sys.stdin = os.fdopen(0, closefd=False)  # the old one may hold a part of the helper's own input
    os.environ.clear()
    os.environ.update(run["environment"])
    os.chdir(run["folder"])
    _run_module(module, run["arguments"])


def main() -> None:
    module = sys.argv[1]
    with contextlib.redirect_stdout(io.StringIO()), contextlib.suppress(SystemExit):
        _run_module(module, ["--help"])
    gc.freeze()  # the forks then share this memory instead of copying it
    for line in sys.stdin:
        fork = os.fork()
        if fork == 0:
            _become_the_run(module, json.loads(line))
        print(os.waitstatus_to_exitcode(os.waitpid(fork, 0)[1]), flush=True)


if __name__ == "__main__":
    main()
