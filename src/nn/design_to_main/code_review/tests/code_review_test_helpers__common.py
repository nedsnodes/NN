"""Helpers shared by the tests of the five code review commands."""

from __future__ import annotations

import json
from collections.abc import Callable

import pytest

HEAD = "a" * 40
OTHER_SHA = "b" * 40


def run_command(cli: Callable[..., int], argv: list[str], capsys: pytest.CaptureFixture[str], **fakes) -> tuple[int, dict]:
    """Run a command's function and return its exit code and the one JSON object on its stdout.

    Checks what the contract promises of every result: an int exit code, output_state, and for an error its reasons and no traceback.
    """
    capsys.readouterr()
    code = cli(argv, **fakes)
    out, err = capsys.readouterr()
    result = json.loads(out)
    assert type(code) is int and isinstance(result, dict) and isinstance(result["output_state"], str)
    assert "Traceback" not in err
    if code == 2:
        assert result["output_state"] == "error" and err.strip()
        assert result["reasons"] and all(isinstance(reason, str) and reason for reason in result["reasons"])
    else:
        assert result["output_state"] != "error"
    return code, result


def assert_bad_argument(cli: Callable[..., int], argv: list[str], capsys: pytest.CaptureFixture[str], **fakes) -> None:
    """A bad argument exits 2, with usage on stderr and nothing on stdout."""
    capsys.readouterr()
    with pytest.raises(SystemExit) as exited:
        cli(argv, **fakes)
    out, err = capsys.readouterr()
    assert exited.value.code == 2 and out == "" and "usage" in err.lower()
