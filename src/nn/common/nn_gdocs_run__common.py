"""How every NN tool runs nn-gdocs: find the program, run it, and read the JSON object it prints.

nn-gdocs is a uv project of its own, so NN's code can't import it and runs its command instead. A hook that must be
stdlib only can't import this module either, and runs the command itself.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable, Sequence
from itertools import takewhile
from pathlib import Path
from typing import Any

NN_GDOCS_TIMEOUT_S = 120.0
NN_GDOCS_SHOWN_ARGUMENTS_MAX_CHARS = 200
NN_GDOCS_CAUSE_MAX_CHARS = 400

Runner = Callable[..., subprocess.CompletedProcess]


class NnGdocsError(RuntimeError):
    """nn-gdocs wasn't found or gave no JSON object with exit 0; the message is one line."""

    def __init__(self, message: str, *, exit_code: int | None = None, output: dict[str, Any] | None = None) -> None:
        super().__init__(" ".join(message.split()))
        self.exit_code = exit_code  # None if it didn't start or didn't finish
        self.output = output  # the JSON object it printed, if any: with exit 1 that is often the answer


def find_nn_gdocs(explicit: str | None = None) -> str:
    """The path of nn-gdocs: explicit, else NN_GDOCS_BIN, else the one in its usual virtual environment, else the one on PATH."""
    usual = Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"
    found = explicit or os.environ.get("NN_GDOCS_BIN") or (str(usual) if usual.is_file() else shutil.which("nn-gdocs"))
    if not found:
        raise NnGdocsError("Could not find nn-gdocs executable; pass --nn-gdocs-bin PATH or set NN_GDOCS_BIN.")
    return found


def run_nn_gdocs(
    arguments: Sequence[str],
    *,
    account: str | None = None,
    nn_gdocs: str | Path | None = None,
    timeout_s: float = NN_GDOCS_TIMEOUT_S,
    run: Runner = subprocess.run,
) -> dict[str, Any]:
    """Run nn-gdocs with these arguments and return the JSON object it printed; raise NnGdocsError if it fails.

    account: None leaves the choice to nn-gdocs, which then needs NN_GDOCS_ACCOUNT.
    nn_gdocs: the program's path; None finds it with find_nn_gdocs.
    timeout_s: when Google's quota runs out, nn-gdocs waits 5, 15 and 25 seconds, each up to 2 longer, for each request
    before it gives up. So with a limit under 60 seconds, the error can be this limit instead of the quota.
    An error names the arguments only up to the first option: an option can hold a temporary path, and a caller that
    reports each problem once needs the same text when the same call fails again.
    """
    command = [str(nn_gdocs or find_nn_gdocs()), *([] if account is None else ["--account", account]), *arguments]
    shown = " ".join(takewhile(lambda argument: not argument.startswith("-"), arguments))[:NN_GDOCS_SHOWN_ARGUMENTS_MAX_CHARS]
    try:
        done = run(command, capture_output=True, text=True, timeout=timeout_s, check=False)
    except subprocess.TimeoutExpired as error:
        raise NnGdocsError(
            f"nn-gdocs {shown} ran past {timeout_s:g} seconds and was stopped. Google's quota may have run out: nn-gdocs then waits up to 51 seconds for each request. "
            "Wait a few minutes before you try again, once; if that fails too, stop and report it. If the call was changing a doc, read the doc first: a part of the change may be in it already"
        ) from error
    except OSError as error:
        raise NnGdocsError(f"can't run {command[0]}: {type(error).__name__}: {error}") from error
    try:
        output = json.loads(done.stdout)
    except json.JSONDecodeError:
        output = None
    if not isinstance(output, dict):
        output = None
    if done.returncode != 0:
        # The reasons come first: stderr may also hold warnings, and stdout can be a long JSON object that ends in them.
        reasons = "; ".join((output or {}).get("reasons") or [])[:NN_GDOCS_CAUSE_MAX_CHARS]
        cause = reasons or (done.stderr or done.stdout or "").strip()[-NN_GDOCS_CAUSE_MAX_CHARS:] or "it gave no reason"
        raise NnGdocsError(f"nn-gdocs exited {done.returncode} for {shown}: {cause}", exit_code=done.returncode, output=output)
    if output is None:
        raise NnGdocsError(f"nn-gdocs {shown} printed no JSON object: {done.stdout.strip()[:NN_GDOCS_CAUSE_MAX_CHARS]!r}", exit_code=0)
    return output
