"""run_command: a finished command comes back with its output as text, and one that fails raises an error that says which and why."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from nn.common.command_run__common import run_command


class PageError(Exception):
    """The caller's own error."""


def test_a_command_that_succeeds_comes_back_with_its_output_as_text(tmp_path: Path) -> None:
    (tmp_path / "page.txt").write_text("Grüße\n")
    given: dict[str, Any] = {}

    def run(command: list[str], **options: Any) -> subprocess.CompletedProcess:
        given.update(options)
        return subprocess.run(command, **options)  # noqa: PLW1510

    done = run_command(["bash", "-c", "cat page.txt; echo a warning >&2"], run, timeout=60, error=PageError, cwd=tmp_path)
    assert (done.returncode, done.stdout, done.stderr) == (0, "Grüße\n", "a warning\n")
    assert (given["timeout"], given["cwd"]) == (60, tmp_path)


@pytest.mark.parametrize(
    ("command", "timeout", "why"),
    [
        (["/nowhere/page_sort", "--folder", "A"], 60, ["FileNotFoundError"]),
        (["sleep", "30"], 0.1, ["TimeoutExpired"]),
        (["bash", "-c", "echo printed; echo refused >&2; exit 3"], 60, ["3", "refused"]),
        (["bash", "-c", "echo printed; exit 4"], 60, ["4", "printed"]),
    ],
    ids=["cannot_start", "runs_out_of_time", "exits_with_stderr", "exits_with_stdout_only"],
)
def test_a_command_that_fails_raises_the_callers_error_with_the_whole_command_and_the_reason(command, timeout, why) -> None:
    with pytest.raises(PageError) as failed:
        run_command(command, subprocess.run, timeout=timeout, error=PageError)
    text = str(failed.value)
    assert all(word in text for word in command), text
    rest = text.replace(command[-1], "")  # the script itself holds the words that it prints
    assert all(word in rest for word in why), text


def test_only_the_last_300_characters_of_a_long_error_are_told() -> None:
    def run(command: list[str], **_options: Any) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(command, 1, "", "x" * 500 + "y" * 299 + "!")

    with pytest.raises(PageError) as failed:
        run_command(["git", "fetch"], run, timeout=60, error=PageError)
    assert "y" * 299 + "!" in str(failed.value) and "xy" not in str(failed.value)
