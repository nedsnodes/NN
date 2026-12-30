"""How an NN program runs an outside command that must succeed, such as git or gh."""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence
from typing import Any

Runner = Callable[..., subprocess.CompletedProcess]


def run_command(command: Sequence[str], run: Runner, *, timeout: float, error: type[Exception], **options: Any) -> subprocess.CompletedProcess:
    """Run the command and return it with its stdout and stderr as text. If it can't start, runs out of time or exits with anything but 0, raise error.

    The error's text holds the whole command, so don't use this for a command that is given a secret. It also holds the last 1,000 characters of
    stderr: git names the cause first and then gives advice, about 400 characters in all.
    run is subprocess.run or a test's fake of it, and gets the options too, such as cwd.
    """
    name = " ".join(command)
    try:
        done = run(list(command), capture_output=True, text=True, timeout=timeout, **options)
    except (OSError, subprocess.TimeoutExpired) as problem:
        raise error(f"{name}: {type(problem).__name__}: {problem}") from problem
    if done.returncode != 0:
        raise error(f"{name} exited {done.returncode}: {(done.stderr or done.stdout or '').strip()[-1000:]}")
    return done
