"""Running nn-gdocs from another program: which nn-gdocs is run, what comes back, and what an error says."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from nn.common.nn_gdocs_run__common import NnGdocsError, find_nn_gdocs, run_nn_gdocs

ANSWER = {"output_state": "ok", "text": "Grüße"}


class FakeRun:
    """Stands in for subprocess.run: a program that takes some seconds, prints this and exits with this code."""

    def __init__(self, stdout: str = "", stderr: str = "", code: int = 0, takes_s: float = 0) -> None:
        self.stdout, self.stderr, self.code, self.takes_s = stdout, stderr, code, takes_s
        self.commands: list[list[str]] = []

    def __call__(self, command: Any, **options: Any) -> subprocess.CompletedProcess[Any]:
        self.commands.append([str(part) for part in command])
        as_text = any(options.get(name) for name in ("text", "universal_newlines", "encoding", "errors"))
        stdout, stderr = (self.stdout, self.stderr) if as_text else (self.stdout.encode(), self.stderr.encode())
        limit = options.get("timeout")
        if limit is not None and self.takes_s > limit:
            raise subprocess.TimeoutExpired(command, limit, output=self.stdout.encode(), stderr=self.stderr.encode())
        if options.get("check") and self.code:
            raise subprocess.CalledProcessError(self.code, command, stdout, stderr)
        return subprocess.CompletedProcess(command, self.code, stdout, stderr)


def _error(run: FakeRun, arguments: list[str] | None = None, **options: Any) -> NnGdocsError:
    with pytest.raises(NnGdocsError) as raised:
        run_nn_gdocs(arguments or ["read", "DOC"], nn_gdocs="/x/nn-gdocs", run=run, **options)
    assert len(str(raised.value).splitlines()) == 1, str(raised.value)
    return raised.value


def _program(path: Path, script: str = "exit 0") -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/bash\n{script}\n")
    path.chmod(0o755)
    return str(path)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home directory without nn-gdocs, and a PATH without it."""
    home = tmp_path / "home"
    (tmp_path / "bin").mkdir()
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.delenv("NN_GDOCS_BIN", raising=False)
    return home


def test_the_program_is_the_first_of_the_four_places_that_has_one(home, tmp_path, monkeypatch) -> None:
    with pytest.raises(NnGdocsError):
        find_nn_gdocs()
    on_path = _program(tmp_path / "bin" / "nn-gdocs")
    assert find_nn_gdocs() == on_path
    in_usual_place = _program(home / ".local/share/nn-gdocs-venv/bin/nn-gdocs")
    assert find_nn_gdocs() == in_usual_place
    # Neither of the next two exists: the caller's choice counts all the same.
    monkeypatch.setenv("NN_GDOCS_BIN", "/missing/from-variable")
    assert find_nn_gdocs() == "/missing/from-variable"
    assert find_nn_gdocs("/missing/explicit") == "/missing/explicit"


def test_the_answer_is_the_json_object_that_the_program_printed() -> None:
    run = FakeRun(json.dumps(ANSWER, indent=2), stderr="a warning")
    assert run_nn_gdocs(["read", "DOC"], nn_gdocs="/x/nn-gdocs", run=run) == ANSWER
    assert run_nn_gdocs(["read", "DOC"], account="claude", nn_gdocs="/x/nn-gdocs", run=run) == ANSWER
    assert run.commands == [["/x/nn-gdocs", "read", "DOC"], ["/x/nn-gdocs", "--account", "claude", "read", "DOC"]]


def test_an_empty_account_is_passed_on_so_that_nn_gdocs_can_refuse_it() -> None:
    """Left out, it would run as the account in NN_GDOCS_ACCOUNT, which the caller didn't choose."""
    run = FakeRun(json.dumps(ANSWER))
    run_nn_gdocs(["read", "DOC"], account="", nn_gdocs="/x/nn-gdocs", run=run)
    assert run.commands == [["/x/nn-gdocs", "--account", "", "read", "DOC"]]


def test_a_real_program_gets_the_arguments_unchanged(home, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("NN_GDOCS_BIN", _program(tmp_path / "from variable", """printf '{"count": %s, "last": "%s"}' "$#" "${@: -1}" """))
    assert run_nn_gdocs(["edit", "two words; $HOME *"], account="claude") == {"count": 4, "last": "two words; $HOME *"}
    explicit = _program(tmp_path / "explicit", """echo '{"output_state": "refused", "reasons": ["No."]}'; exit 1""")
    with pytest.raises(NnGdocsError) as raised:
        run_nn_gdocs(["trash", "DOC"], nn_gdocs=explicit)
    assert raised.value.exit_code == 1 and raised.value.output == {"output_state": "refused", "reasons": ["No."]}


@pytest.mark.parametrize(
    ("stdout", "stderr", "output", "cause", "not_cause"),
    [
        pytest.param('{"reasons": ["First.", "Second."]}', "on stderr", {"reasons": ["First.", "Second."]}, ["First.", "Second."], "on stderr", id="reasons"),
        pytest.param('{"output_state": "error"}', "on stderr", {"output_state": "error"}, ["on stderr"], None, id="json_without_reasons"),
        pytest.param("on stdout", "x" * 9000 + "\nthe end of stderr\n", None, ["the end of stderr"], "on stdout", id="stderr"),
        pytest.param("x" * 9000 + "\nthe end of stdout\n", "", None, ["the end of stdout"], None, id="stdout"),
        pytest.param('["a list"]', "on stderr", None, ["on stderr"], None, id="json_but_no_object"),
        pytest.param('{"reasons": ["Two\\nlines."]}', "", {"reasons": ["Two\nlines."]}, ["Two", "lines."], None, id="reason_of_two_lines"),
        pytest.param("", "", None, [], None, id="nothing_printed"),
    ],
)
def test_a_failed_exit_gives_the_code_the_arguments_the_cause_and_the_answer(stdout, stderr, output, cause, not_cause) -> None:
    error = _error(FakeRun(stdout, stderr, code=2), ["read", "DOC"])
    start = "nn-gdocs exited 2 for "
    assert str(error).startswith(start) and (error.exit_code, error.output) == (2, output)
    arguments, _, given_cause = str(error).removeprefix(start).partition(": ")
    assert "read" in arguments and "DOC" in arguments
    assert all(words in given_cause for words in cause) and (not_cause is None or not_cause not in given_cause), str(error)


def test_an_error_names_the_arguments_only_up_to_the_first_option() -> None:
    """So the same failure gives the same text on every run, whatever temporary file an option names."""
    paths = ["/tmp/run-1/export.md", "/tmp/run-2/export.md"]
    errors = [_error(FakeRun(stderr="No.", code=2), ["export", "ID", "-o", path, "Tab"], account="claude") for path in paths]
    assert [str(error) for error in errors] == ["nn-gdocs exited 2 for export ID: No."] * 2


def test_an_argument_with_a_line_break_leaves_the_error_on_one_line() -> None:
    assert _error(FakeRun(stderr="No.", code=1), ["edit-append", "DOC\nID", "--text", "one\ntwo"]).exit_code == 1


@pytest.mark.parametrize("stdout", ["", "Done.", '["a list"]', '{"cut": '])
def test_exit_0_without_a_json_object_is_an_error(stdout) -> None:
    error = _error(FakeRun(stdout))
    assert (error.exit_code, error.output) == (0, None)


def test_a_run_past_the_limit_is_an_error_that_names_googles_quota() -> None:
    for run, options in ((FakeRun(json.dumps(ANSWER), takes_s=121), {}), (FakeRun(json.dumps(ANSWER), takes_s=6), {"timeout_s": 5})):
        error = _error(run, **options)
        assert (error.exit_code, error.output) == (None, None)
        assert "google" in str(error).lower() and "quota" in str(error).lower(), str(error)
    assert run_nn_gdocs(["read"], nn_gdocs="/x/nn-gdocs", run=FakeRun(json.dumps(ANSWER), takes_s=119)) == ANSWER
    assert run_nn_gdocs(["read"], nn_gdocs="/x/nn-gdocs", timeout_s=300, run=FakeRun(json.dumps(ANSWER), takes_s=299)) == ANSWER


def test_a_program_that_can_not_be_started_is_an_error_that_names_it(tmp_path) -> None:
    not_executable = tmp_path / "not-executable"
    not_executable.write_text("text")
    for program in (str(tmp_path / "missing"), str(not_executable)):
        with pytest.raises(NnGdocsError) as raised:
            run_nn_gdocs(["read", "DOC"], nn_gdocs=program)
        assert (raised.value.exit_code, raised.value.output) == (None, None)
        assert program in str(raised.value) and len(str(raised.value).splitlines()) == 1
