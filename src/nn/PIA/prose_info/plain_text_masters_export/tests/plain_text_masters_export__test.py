"""Tests of plain_text_masters_export against section 2 of prose_info__contract. nn-gdocs is a fake, passed in the ways the contract names."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from nn.design_to_main.merge.pull_request_merge.pull_request_merge import GATE_FILE_PREFIXES
from nn.PIA.prose_info.plain_text_masters_export.plain_text_masters_export import (
    OLD_MASTER_TITLES,
    PLAIN_TEXT_MASTERS,
    MastersPaths,
    run_plain_text_masters_export_cli,
)

HEADER = "Parent: [NN__AA](https://docs.google.com/document/d/AA/edit) · #edit\n\n\n"
HEADER_LINK = {"text": "NN__AA", "url": "https://docs.google.com/document/d/AA/edit"}
FILES = sorted(PLAIN_TEXT_MASTERS.values())
TITLES = {path: title for title, path in PLAIN_TEXT_MASTERS.items()}
OLD_TITLES = {path: OLD_MASTER_TITLES[title] for path, title in TITLES.items()}
SKILL = next(path for path in FILES if TITLES[path] not in OLD_TITLES[path])  # its old title doesn't hold the new one
GATE_FILES = [path for path in FILES if path.startswith(tuple(GATE_FILE_PREFIXES))]
OTHER_FILES = [path for path in FILES if path not in GATE_FILES]
ONE, TWO = OTHER_FILES[0], OTHER_FILES[-1]
IDS = {path: f"ID_{number}" for number, path in enumerate(FILES)}  # like real IDs, these say nothing about the doc
OLD = "# Old text\n"


def doc(body: str, **changes: Any) -> dict[str, Any]:
    return {"title": "T", "header_before_first_hr": HEADER, "text": HEADER + body, "suggestions": [], "links": [HEADER_LINK], "new_field": 1, **changes}


class Setup:
    """A repo with every master's file, a home, and a fake nn-gdocs. Each master holds its file's text until a test changes it."""

    def __init__(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.capsys = capsys
        self.home, self.repo = tmp_path / "home", tmp_path / "repo"
        self.config = self.home / ".config/nn-agents/nn-agents.json"
        self.config.parent.mkdir(parents=True)
        self.config.write_text('{"folder_id": "FOLDER"}')
        for path in FILES:
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / path).write_text(OLD)
        self.docs = {path: doc(OLD.rstrip("\n")) for path in FILES}  # nn-gdocs drops a doc's last newline
        self.folder = [{"id": IDS[path], "name": TITLES[path], "folder": "x"} for path in FILES]
        self.calls: list[list[str]] = []
        self.instead: dict[str, Callable[[list[str]], subprocess.CompletedProcess[str]]] = {}

    def rename(self, path: str, title: str) -> None:
        next(entry for entry in self.folder if entry["id"] == IDS[path])["name"] = title

    def nn_gdocs(self, argv: list[str], **_options: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append([str(part) for part in argv])
        command, argument = self.calls[-1][3:5]
        if command in self.instead:
            return self.instead[command](argv)
        output = {"files": self.folder} if command == "list-folder" else self.docs[next((path for path in FILES if IDS[path] == argument), argument)]
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(output), stderr="")

    def snapshot(self) -> dict[str, bytes]:
        return {path.relative_to(self.repo).as_posix(): path.read_bytes() for path in self.repo.rglob("*") if path.is_file()}

    def run(self, *arguments: str, run: Any = None) -> tuple[int, dict[str, Any]]:
        code = run_plain_text_masters_export_cli(["--repo-root", str(self.repo), *arguments], paths=MastersPaths(home=self.home), run=run or self.nn_gdocs)
        captured = self.capsys.readouterr()
        output = json.loads(captured.out)
        if code == 2:
            assert output["output_state"] == "error"
            assert output["reasons"]
            assert "changed" not in output
            assert captured.err.strip()
        return code, output

    def error_with_nothing_written(self, *arguments: str, run: Any = None) -> str:
        """The error's reasons, after checking that it is an error and that no file changed."""
        before = self.snapshot()
        code, output = self.run(*arguments, run=run)
        assert code == 2
        assert self.snapshot() == before
        return "\n".join(output["reasons"])


@pytest.fixture
def setup(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Setup:
    return Setup(tmp_path, capsys)


# The cases of the table


@pytest.mark.parametrize("arguments, state", [([], "exported"), (["--dry-run"], "exported"), (["--check"], "clean")])
def test_nothing_differs(setup: Setup, arguments: list[str], state: str) -> None:
    before = setup.snapshot()
    code, output = setup.run(*arguments)
    assert (code, output["output_state"], output["changed"], output["files"]) == (0, state, False, [])
    assert output["dry_run"] is bool(arguments)
    assert output["gate_approval_required"] is False
    assert setup.snapshot() == before


def test_export_rewrites_only_the_differing_files(setup: Setup) -> None:
    setup.docs[ONE], setup.docs[TWO] = doc("one\n"), doc("two\n")
    setup.folder.reverse()  # Drive lists docs in no promised order
    expected = {**setup.snapshot(), ONE: b"one\n", TWO: b"two\n"}
    code, output = setup.run()
    assert (code, output["output_state"], output["changed"], output["dry_run"]) == (0, "exported", True, False)
    assert output["files"] == sorted([ONE, TWO])
    assert setup.snapshot() == expected
    assert setup.run()[1]["changed"] is False


@pytest.mark.parametrize("arguments, result", [(["--check"], (1, "differs", False)), (["--dry-run"], (0, "exported", True))])
def test_check_and_dry_run_report_the_differing_files_and_write_nothing(setup: Setup, arguments: list[str], result: tuple[int, str, bool]) -> None:
    setup.docs[ONE], setup.docs[TWO] = doc("one\n"), doc("two\n")
    before = setup.snapshot()
    code, output = setup.run(*arguments)
    assert (code, output["output_state"], output["changed"]) == result
    assert output["files"] == sorted([ONE, TWO])
    assert output["dry_run"] is True
    assert all(any(path in reason for reason in output["reasons"]) for path in (ONE, TWO))
    assert setup.run(*arguments) == (code, output)
    assert setup.snapshot() == before


def test_check_and_dry_run_together_are_a_bad_argument(setup: Setup) -> None:
    with pytest.raises(SystemExit) as raised:
        setup.run("--check", "--dry-run")
    assert raised.value.code == 2
    assert setup.capsys.readouterr().out == ""


# Old and new titles


def test_each_master_has_an_old_and_a_new_title_that_no_other_master_has() -> None:
    assert set(OLD_MASTER_TITLES) == set(PLAIN_TEXT_MASTERS)
    assert not [title for title in PLAIN_TEXT_MASTERS if " " in title]
    assert len({*OLD_MASTER_TITLES, *OLD_MASTER_TITLES.values()}) == 2 * len(FILES)


@pytest.mark.parametrize("renamed", [[], FILES[::2]])
def test_a_master_is_found_under_its_old_title_too(setup: Setup, renamed: list[str]) -> None:
    for path in FILES:
        setup.docs[path] = doc(f"text of {path}\n")
        if path not in renamed:
            setup.rename(path, OLD_TITLES[path])
    assert setup.run()[1]["files"] == FILES
    assert setup.snapshot() == {path: f"text of {path}\n".encode() for path in FILES}
    assert setup.run("--check")[0] == 0


@pytest.mark.parametrize("title", [f"NN {TITLES[SKILL]}", OLD_TITLES[SKILL].removeprefix("NN "), f"{OLD_TITLES[SKILL]} (copy)"])
def test_a_title_that_is_only_like_a_masters_is_not_the_master(setup: Setup, title: str) -> None:
    setup.folder.append({"id": "ID_OTHER", "name": title, "folder": "x"})
    assert setup.run()[0] == 0
    setup.folder = [entry for entry in setup.folder if entry["id"] != IDS[SKILL]]
    reason = setup.error_with_nothing_written()
    assert "no doc titled" in reason and (TITLES[SKILL] in reason or SKILL in reason)


@pytest.mark.parametrize("first, second", [(OLD_TITLES, TITLES), (TITLES, OLD_TITLES), (OLD_TITLES, OLD_TITLES)])
@pytest.mark.parametrize("path", [SKILL, FILES[-1]])
def test_two_docs_under_a_masters_two_titles_are_an_error(setup: Setup, path: str, first: dict[str, str], second: dict[str, str]) -> None:
    setup.rename(path, first[path])
    setup.docs["ID_SECOND"] = setup.docs[path]  # the same text, so only the titles are wrong
    setup.folder.append({"id": "ID_SECOND", "name": second[path], "folder": "elsewhere"})
    reason = setup.error_with_nothing_written()
    assert "docs titled" in reason and (TITLES[path] in reason or path in reason)


# The text it writes


@pytest.mark.parametrize(
    "body",
    [
        "one line\n",
        "\n\nblank lines first\n",
        "blank lines last\n\n\n",
        "---\nname: x\n---\n\n# Title\n\n- a\n* b\n",
        "spaces at the end  \n\ttab\n    indented\n",
        "[a link](https://example.com) typed as text, `code`, <tag>, \\* and {placeholder}\n",
        "caf\u00e9 \u2028 \u201cquotes\u201d \U0001f600\n",
        "Parent: x \u00b7 #edit\n\n\n---\n\nlooks like a header\n",
    ],
)
def test_the_file_is_the_text_below_the_line_byte_for_byte(setup: Setup, body: str) -> None:
    setup.docs[ONE] = doc(body)
    assert setup.run()[0] == 0
    assert (setup.repo / ONE).read_bytes() == body.encode()
    assert setup.run("--check")[0] == 0


@pytest.mark.parametrize("body", ["no newline", "\n\n    indented\n\n---\n# caf\u00e9\n- last"])
def test_a_newline_is_added_to_text_that_does_not_end_in_one(setup: Setup, body: str) -> None:
    setup.docs[ONE] = doc(body)
    assert setup.run()[0] == 0
    assert (setup.repo / ONE).read_bytes() == f"{body}\n".encode()
    assert setup.run("--check")[0] == 0


@pytest.mark.parametrize("mode", [0o755, 0o640])
def test_permissions_are_kept(setup: Setup, mode: int) -> None:
    (setup.repo / ONE).chmod(mode)
    setup.docs[ONE] = doc("new\n")
    assert setup.run()[0] == 0
    assert (setup.repo / ONE).stat().st_mode & 0o777 == mode


# Errors that must leave every file as it was


def pending_suggestion(setup: Setup, path: str) -> None:
    setup.docs[path] = doc("new\n", suggestions=[{"type": "insertion", "ids": ["suggest.1"], "text": "x"}])


def missing_doc(setup: Setup, path: str) -> None:
    setup.folder = [entry for entry in setup.folder if entry["name"] != TITLES[path]]


def second_doc_with_the_title(setup: Setup, path: str) -> None:
    setup.docs["ID_SECOND"] = doc("another text\n")
    setup.folder.append({"id": "ID_SECOND", "name": TITLES[path], "folder": "elsewhere"})


def no_line(setup: Setup, path: str) -> None:
    setup.docs[path] = doc("new\n", header_before_first_hr="")


def link_below_the_line(setup: Setup, path: str) -> None:
    link = {"text": "Goals", "url": "https://example.com/goals"}
    setup.docs[path] = doc("see [Goals](https://example.com/goals)\n", links=[HEADER_LINK, link])


def empty_below_the_line(setup: Setup, path: str) -> None:
    setup.docs[path] = doc("")


def blank_below_the_line(setup: Setup, path: str) -> None:
    setup.docs[path] = doc(" \n\n")


def file_not_in_the_repo(setup: Setup, path: str) -> None:
    (setup.repo / path).unlink()


PROBLEMS = {
    pending_suggestion: "pending suggestions",
    missing_doc: "no doc titled",
    second_doc_with_the_title: "docs titled",
    no_line: "no horizontal rule",
    link_below_the_line: "hyperlink",
    empty_below_the_line: "empty body",
    blank_below_the_line: "empty body",
    file_not_in_the_repo: "isn't in",
}


@pytest.mark.parametrize("path", [FILES[0], FILES[len(FILES) // 2], FILES[-1]])
@pytest.mark.parametrize("problem, words", PROBLEMS.items())
@pytest.mark.parametrize("arguments", [[], ["--check"]])
def test_one_bad_master_is_named_with_its_problem_and_no_file_changes(
    setup: Setup, problem: Callable[[Setup, str], None], words: str, path: str, arguments: list[str]
) -> None:
    for other in FILES:
        setup.docs[other] = doc("new\n")
    problem(setup, path)
    reason = setup.error_with_nothing_written(*arguments)
    assert words in reason
    assert path in reason or TITLES[path] in reason


@pytest.mark.parametrize("problem", [problem for problem in PROBLEMS if problem not in (missing_doc, second_doc_with_the_title)])
def test_an_error_about_a_master_with_its_old_title_names_the_new_one_or_the_file(setup: Setup, problem: Callable[[Setup, str], None]) -> None:
    setup.rename(SKILL, OLD_TITLES[SKILL])
    problem(setup, SKILL)
    reason = setup.error_with_nothing_written()
    assert PROBLEMS[problem] in reason
    assert TITLES[SKILL] in reason or SKILL in reason


STDERR_END = "no access " * 30  # 300 characters


def exit_1(argv: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(argv, 1, stdout="{}", stderr="start " + "x" * 300 + STDERR_END)


def not_json(argv: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(argv, 0, stdout="oops", stderr="")


def too_slow(argv: list[str]) -> subprocess.CompletedProcess[str]:
    raise subprocess.TimeoutExpired(argv, 120)


@pytest.mark.parametrize("failure", [exit_1, not_json, too_slow])
@pytest.mark.parametrize("command", ["list-folder", "read"])
def test_a_failed_nn_gdocs_call_is_an_error(setup: Setup, command: str, failure: Callable[..., subprocess.CompletedProcess[str]]) -> None:
    setup.instead[command] = failure
    reason = setup.error_with_nothing_written()
    assert f"nn-gdocs {command}" in reason
    assert failure is not exit_1 or STDERR_END.strip() in reason
    if command == "read":
        (path,) = [path for path in FILES if IDS[path] == setup.calls[-1][4]]
        assert path in reason or TITLES[path] in reason


@pytest.mark.parametrize("config", [None, b"{", b"[]", b"{}", b'{"folder_id": "caf\xe9"}'])
def test_a_missing_or_bad_config_is_an_error(setup: Setup, config: bytes | None) -> None:
    setup.config.unlink()
    if config is not None:
        setup.config.write_bytes(config)
    setup.error_with_nothing_written()


def test_a_missing_nn_gdocs_is_an_error(setup: Setup) -> None:
    setup.error_with_nothing_written(run=subprocess.run)


# A write that fails partway


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
@pytest.mark.parametrize("blocked", [ONE, TWO, GATE_FILES[0]])
def test_a_failed_write_says_which_files_were_rewritten_and_a_second_run_finishes(setup: Setup, blocked: str) -> None:
    differing = [ONE, TWO, GATE_FILES[0]]
    for path in differing:
        setup.docs[path] = doc("new\n")
    (setup.repo / blocked).chmod(0o444)
    (setup.repo / blocked).parent.chmod(0o555)
    try:
        code, output = setup.run()
    finally:
        (setup.repo / blocked).parent.chmod(0o755)
        (setup.repo / blocked).chmod(0o644)
    assert code == 2
    files = setup.snapshot()
    reason = "\n".join(output["reasons"])
    done, left = reason.split("already rewritten: ")[1].split("not rewritten: ")
    for path in differing:
        assert (path in done, path in left) == (files[path] == b"new\n", files[path] == OLD.encode())
    assert files[blocked] == OLD.encode()
    assert all(files[path] in (OLD.encode(), b"new\n") for path in differing)
    assert setup.run()[0] == 0
    assert all(text == (b"new\n" if path in differing else OLD.encode()) for path, text in setup.snapshot().items())


# Other output


def test_a_digest_changes_when_and_only_when_the_text_does(setup: Setup) -> None:
    def digests(one: str, two: str) -> dict[str, str]:
        setup.docs[ONE], setup.docs[TWO] = doc(one), doc(two)
        return setup.run("--check")[1]["master_digests"]

    first, second = digests("one\n", "two\n"), digests("one\n", "two changed\n")
    assert set(first) == {ONE, TWO}
    assert first[ONE] == second[ONE]
    assert first[TWO] != second[TWO]


@pytest.mark.parametrize("paths, required", [([ONE], False), ([GATE_FILES[0]], True), ([ONE, GATE_FILES[-1]], True), (FILES, True)])
def test_gate_approval_is_required_and_explained_only_when_a_gate_file_differs(setup: Setup, paths: list[str], required: bool) -> None:
    for path in paths:
        setup.docs[path] = doc("new\n")
    for arguments in (["--check"], ["--dry-run"], []):
        output = setup.run(*arguments)[1]
        assert output["gate_approval_required"] is required
        explained = [reason for reason in output["reasons"] if "another model family" in reason]
        assert bool(explained) is required
        assert all(any(path in reason for reason in explained) for path in paths if path in GATE_FILES)


# Outside programs


@pytest.mark.parametrize("arguments, account", [([], "claude"), (["--docs-account", "agy"], "agy")])
def test_it_only_lists_the_folder_and_reads_the_masters(setup: Setup, arguments: list[str], account: str) -> None:
    setup.docs[ONE] = doc("new\n")
    setup.run(*arguments)
    program = str(setup.home / ".local/share/nn-gdocs-venv/bin/nn-gdocs")
    assert setup.calls[0] == [program, "--account", account, "list-folder", "FOLDER"]
    assert sorted(setup.calls[1:]) == sorted([program, "--account", account, "read", IDS[path], "--link_addresses"] for path in FILES)


FAKE_NN_GDOCS = """#!{python}
import json, sys
command = sys.argv[3]
print(json.dumps({{"files": {files!r}}} if command == "list-folder" else {doc!r}))
"""


@pytest.mark.parametrize("broken", [False, True])
def test_the_command_run_as_a_real_process_from_the_repo(setup: Setup, broken: bool) -> None:
    program = setup.home / ".local/share/nn-gdocs-venv/bin/nn-gdocs"
    program.parent.mkdir(parents=True)
    program.write_text(FAKE_NN_GDOCS.format(python=sys.executable, files=[] if broken else setup.folder, doc=doc("new\n")))
    program.chmod(0o755)
    command = [sys.executable, "-m", "nn.PIA.prose_info.plain_text_masters_export"]
    done = subprocess.run(command, check=False, cwd=setup.repo, env={**os.environ, "HOME": str(setup.home)}, capture_output=True, text=True, timeout=60)
    has_traceback = "Traceback" in done.stderr
    assert (done.returncode, has_traceback) == (2 if broken else 0, False)
    assert json.loads(done.stdout)["output_state"] == ("error" if broken else "exported")
    assert bool(done.stderr.strip()) or not broken
    assert set(setup.snapshot().values()) == {OLD.encode() if broken else b"new\n"}


def test_every_master_has_its_file_in_this_repo() -> None:
    root = Path(__file__).resolve().parents[6]
    assert all((root / path).is_file() for path in FILES)
