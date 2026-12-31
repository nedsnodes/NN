"""Tests of plain_text_masters_export against section 2 of docs_system__contract. nn-gdocs is a fake, passed in the ways the contract names."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from nn.pinfo.docs_system.plain_text_masters_export.plain_text_masters_export import (
    PLAIN_TEXT_MASTERS,
    MastersPaths,
    run_plain_text_masters_export_cli,
)

HEADER = "Parent: [NN__AA](https://docs.google.com/document/d/AA/edit) · #edit\n\n\n"
HEADER_LINK = {"text": "NN__AA", "url": "https://docs.google.com/document/d/AA/edit"}
FILES = sorted(PLAIN_TEXT_MASTERS.values())
TITLES = {path: title for title, path in PLAIN_TEXT_MASTERS.items()}
ONE, TWO, MERGE = FILES[0], FILES[-1], PLAIN_TEXT_MASTERS["merge_skill__instructions"]
IDS = {path: f"ID_{number}" for number, path in enumerate(FILES)}  # like real IDs, these say nothing about the doc
OLD = "# Old text\n"
PENDING = [{"type": "insertion", "ids": ["suggest.1"], "text": "new"}]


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
        self.folder = [{"id": IDS[path], "name": TITLES[path], "folder": "x", "open_to_anyone": False} for path in FILES]
        self.accepted: dict[str, dict[str, Any]] = {}  # by path, a doc as if its pending suggestions were accepted
        self.cold_read_checks: dict[str, tuple[int, str, str]] = {}  # by path, the exit code, stdout and stderr of check_cold_read; without an entry, current
        self.calls: list[list[str]] = []
        self.instead: dict[str, Callable[[list[str]], subprocess.CompletedProcess[str]]] = {}

    def nn_gdocs(self, argv: list[str], **_options: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append([str(part) for part in argv])
        command, argument = self.calls[-1][3:5]
        if command in self.instead:
            return self.instead[command](argv)
        path = next((path for path in FILES if IDS[path] == argument), argument)
        if command == "check_cold_read":
            code, stdout, stderr = self.cold_read_checks.get(path, (0, '{"output_state": "current", "reasons": []}', ""))
            return subprocess.CompletedProcess(argv, code, stdout=stdout, stderr=stderr)
        output: dict[str, Any] = {"files": self.folder} if command == "list-folder" else self.docs[path]
        if command == "read" and argv[argv.index("--pending_suggestions") + 1] == "apply":
            ids = [i for suggestion in output["suggestions"] for i in suggestion["ids"]]
            output = {**self.accepted.get(path, output), "suggestions": [], "applied_suggestion_ids": ids}
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(output), stderr="")

    def set_open_to_anyone(self, path: str, value: bool | None) -> None:
        for entry in self.folder:
            if entry["id"] == IDS[path]:
                entry["open_to_anyone"] = value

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
    differing = sorted([ONE, TWO, MERGE])
    for path in differing:
        setup.docs[path] = doc("new\n")
    before = setup.snapshot()
    code, output = setup.run(*arguments)
    assert (code, output["output_state"], output["changed"]) == result
    assert output["files"] == differing
    assert output["dry_run"] is True
    assert len(output["reasons"]) == len(differing) and all(any(path in reason for reason in output["reasons"]) for path in differing)
    assert setup.run(*arguments) == (code, output)
    assert setup.snapshot() == before


def test_check_and_dry_run_together_are_a_bad_argument(setup: Setup) -> None:
    with pytest.raises(SystemExit) as raised:
        setup.run("--check", "--dry-run")
    assert raised.value.code == 2
    assert setup.capsys.readouterr().out == ""


# A file that was changed only in Git


def commit_all(repo: Path, message: str) -> None:
    settings = ["-c", "user.name=test", "-c", "user.email=test@example.com", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false"]
    for arguments in (["add", "--all"], ["commit", "--quiet", "--message", message]):
        subprocess.run(["git", *settings, *arguments], cwd=repo, check=True, capture_output=True)


@pytest.mark.parametrize(
    "arguments, result", [([], (1, "partly_exported", True)), (["--dry-run"], (1, "partly_exported", True)), (["--check"], (1, "differs", False))]
)
def test_a_file_changed_only_in_git_is_reported_and_never_rewritten(setup: Setup, arguments: list[str], result: tuple[int, str, bool]) -> None:
    subprocess.run(["git", "init", "--quiet"], cwd=setup.repo, check=True, capture_output=True)
    commit_all(setup.repo, "Old text")
    for text in ("second\n", "third\n"):  # ONE's master still holds the text from two commits ago
        for path in (ONE, MERGE):
            (setup.repo / path).write_text(text)
        commit_all(setup.repo, text)
    setup.docs[TWO] = doc("new\n")  # changed only in its master
    setup.docs[MERGE] = doc("new\n")  # changed in Git and in its master, so no commit has the master's text
    before = {path: (setup.repo / path).read_text() for path in FILES}
    code, output = setup.run(*arguments)
    assert (code, output["output_state"], output["changed"]) == result
    assert output["changed_only_in_git"] == [ONE]
    assert output["files"] == sorted([ONE, TWO, MERGE] if arguments == ["--check"] else [TWO, MERGE])
    (reason,) = [reason for reason in output["reasons"] if "changed only in Git" in reason]
    command = reason.partition("plain_text_masters_export ")[2]
    assert f"--repo-root {setup.repo}" in command and f"--master_is_right {ONE}" in command
    assert "--check" not in command and "--dry-run" not in command
    assert ("would leave the file as it is" in reason) is (arguments == ["--dry-run"])
    written = {} if arguments else {TWO: "new\n", MERGE: "new\n"}
    assert {path: (setup.repo / path).read_text() for path in FILES} == {**before, **written}
    if not arguments:  # now only ONE differs
        for options in ([], ["--master_is_right", TWO]):
            code, output = setup.run(*options)
            assert (code, output["output_state"], output["changed"], output["files"]) == (1, "partly_exported", False, [])
            assert (setup.repo / ONE).read_text() == "third\n"
        code, output = setup.run("--master_is_right", ONE)
        assert (code, output["output_state"], output["changed"], output["files"]) == (0, "exported", True, [ONE])
        assert output["changed_only_in_git"] == []
        assert (setup.repo / ONE).read_text() == OLD
        commit_all(setup.repo, "ONE as in its master")
        (setup.repo / ONE).write_text("not committed\n")
        assert setup.run()[1]["changed_only_in_git"] == [ONE]
        assert (setup.repo / ONE).read_text() == "not committed\n"


# A master with text that no cold read has covered


def cold_read_state(state: str, *reasons: str) -> tuple[int, str, str]:
    code = {"current": 0, "exempt": 0, "unknown": 2}.get(state, 1)
    return code, json.dumps({"output_state": state, "reasons": reasons}), ""


UNREAD = {"never": FILES[1], "changed": FILES[2], "changed_a_little": FILES[3]}
READ = {"current": FILES[4], "exempt": FILES[5]}
NO_ANSWER = {
    FILES[6]: cold_read_state("unknown", "no records here"),
    FILES[7]: cold_read_state("error", "no such doc"),
    FILES[8]: (2, "", "out of quota"),
    FILES[9]: (0, "oops", ""),
    FILES[10]: (0, "[]", ""),
    FILES[13]: cold_read_state("some_new_state"),
}
CAUSES_OF_NO_ANSWER = {FILES[6]: "no records here", FILES[7]: "no such doc", FILES[8]: "out of quota", FILES[13]: "some_new_state"}
RUN = "uv run --project ~/NN python -m nn.pinfo.prose_review."
FULL_READ = RUN + "cold_read.run_cold_read --doc {} --account claude --full --doc_change_list_file CHANGES.json"
READ_COMMANDS = {"never": FULL_READ, "changed": FULL_READ, "changed_a_little": RUN + "changed_paragraphs_cold_read --doc {}"}
TOO_SLOW, IN_GIT, FULLY_READ = FILES[11], FILES[12], FILES[14]


def full_review(text_changed: bool | None) -> dict[str, Any]:
    return {"time": "2026-12-28T15:52Z", "text_changed": text_changed, "from": "drive"}


# By path, last_full_review in the read of the master. Only text_changed false shows that Drive has a full read of this text.
FULL_REVIEWS = {UNREAD["never"]: None, UNREAD["changed"]: full_review(True), UNREAD["changed_a_little"]: full_review(None), FULLY_READ: full_review(False)}


@pytest.mark.parametrize("arguments", [[], ["--dry-run"], ["--check"]])
def test_a_file_whose_master_has_unread_text_is_held_back(setup: Setup, arguments: list[str]) -> None:
    subprocess.run(["git", "init", "--quiet"], cwd=setup.repo, check=True, capture_output=True)
    commit_all(setup.repo, "Old text")
    (setup.repo / IN_GIT).write_text("changed in Git\n")
    commit_all(setup.repo, "A change in Git")
    exported = [*READ.values(), *NO_ANSWER, TOO_SLOW, FULLY_READ]
    for path in [*UNREAD.values(), *exported]:
        setup.docs[path] = doc("new\n", **({"last_full_review": FULL_REVIEWS[path]} if path in FULL_REVIEWS else {}))
    states = {path: cold_read_state(state) for state, path in {**UNREAD, **READ}.items()}
    setup.cold_read_checks = {**states, IN_GIT: cold_read_state("never"), FULLY_READ: cold_read_state("changed"), **NO_ANSWER}
    before = setup.snapshot()

    def nn_gdocs(argv: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        assert setup.snapshot() == before  # every check comes before the first write
        if argv[3:5] == ["check_cold_read", IDS[TOO_SLOW]]:
            raise subprocess.TimeoutExpired(argv, 120)
        return setup.nn_gdocs(argv, **options)

    code, output = setup.run(*arguments, run=nn_gdocs)
    assert output["changed_only_in_git"] == [IN_GIT]
    if arguments == ["--check"]:
        assert (code, output["output_state"], output["needs_cold_read"], output["warnings"]) == (1, "differs", [], [])
        assert output["files"] == sorted([*UNREAD.values(), *exported, IN_GIT])
        assert setup.snapshot() == before
        return
    assert (code, output["output_state"], output["changed"]) == (1, "partly_exported", True)
    assert output["needs_cold_read"] == sorted(UNREAD.values())
    assert output["files"] == sorted(exported)
    for state, path in UNREAD.items():
        (reason,) = [reason for reason in output["reasons"] if "no cold read has covered" in reason and path in reason]
        assert TITLES[path] in reason
        assert ("changed_paragraphs_cold_read" in reason) is (state == "changed_a_little")
        assert re.search(re.escape(READ_COMMANDS[state].format(IDS[path])) + r"(?!\w)", reason)
        assert ("would leave the file as it is" in reason) is bool(arguments)
    assert len(output["warnings"]) == len(NO_ANSWER) + 1
    for path in [*NO_ANSWER, TOO_SLOW]:
        (warning,) = [warning for warning in output["warnings"] if path in warning]
        assert "check_cold_read" in warning and CAUSES_OF_NO_ANSWER.get(path, "") in warning
    written = {} if arguments else dict.fromkeys(exported, b"new\n")
    assert {path: text for path, text in setup.snapshot().items() if path in FILES} == {**{path: before[path] for path in FILES}, **written}
    if not arguments:  # with --master_is_right, only a text that some commit has needs no cold read
        never = UNREAD["never"]
        code, output = setup.run("--master_is_right", never, "--master_is_right", IN_GIT)
        assert (code, output["output_state"], output["changed"], output["files"]) == (1, "partly_exported", True, [IN_GIT])
        assert (output["needs_cold_read"], output["warnings"]) == (sorted(UNREAD.values()), [])
        assert (setup.repo / never).read_bytes() == before[never]
        assert (setup.repo / IN_GIT).read_text() == OLD


ME, OTHER = "11111111-aaaa", "22222222-bbbb"
PARAGRAPHS_BY, PARAGRAPHS_FIXED = "changed_paragraphs_cold_read_session_id", "changed_paragraphs_cold_read_fixes_included"
MY_FIXES_MISSING: list[dict[str, Any]] = [
    {"session_id": ME},
    {"session_id": ME, "fixes_included": False},
    {"session_id": OTHER, "fixes_included": True, PARAGRAPHS_BY: ME},
    {"session_id": None, PARAGRAPHS_BY: ME, PARAGRAPHS_FIXED: False},
]
NOT_MINE_OR_FIXES_INCLUDED: list[dict[str, Any] | None] = [
    {"session_id": ME, "fixes_included": True},
    {"session_id": OTHER},
    {"session_id": None, PARAGRAPHS_BY: None},
    {},
    {"session_id": OTHER, PARAGRAPHS_BY: ME, PARAGRAPHS_FIXED: True},
    {"session_id": ME, "fixes_included": True, PARAGRAPHS_BY: OTHER},  # one read's fixes, the other read's session
    None,  # no snapshot
]


@pytest.mark.parametrize("session", [ME, None])
def test_an_agent_can_read_fix_and_export_in_one_turn(setup: Setup, monkeypatch: pytest.MonkeyPatch, session: str | None) -> None:
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    if session:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", session)
    folder = setup.home / ".local/state/nn-agents/cold_reads"
    folder.mkdir(parents=True)
    snapshots = dict(zip(FILES, [*MY_FIXES_MISSING, *NOT_MINE_OR_FIXES_INCLUDED], strict=False))
    for path, content in snapshots.items():
        setup.docs[path], setup.cold_read_checks[path] = doc("new\n"), cold_read_state("changed")
        if content is not None:
            (folder / f"{IDS[path]}.json").write_text(json.dumps(content))
    before = {file.name: file.read_bytes() for file in folder.iterdir()}
    code, output = setup.run()
    exported = FILES[: len(MY_FIXES_MISSING)] if session else []
    assert code == 1, "; ".join(output["reasons"])
    assert (output["output_state"], output["files"]) == ("partly_exported", exported)
    assert output["needs_cold_read"] == [path for path in snapshots if path not in exported]
    assert [path for path in snapshots if (setup.repo / path).read_text() == "new\n"] == exported
    assert {file.name: file.read_bytes() for file in folder.iterdir()} == before


# Titles


@pytest.mark.parametrize(
    "title",
    [
        "NN merge SKILL.md__instructions",
        "NN merge_skill__instructions",
        "merge skill__instructions",
        "Merge_skill__instructions",
        "merge_skill__instructions (copy)",
    ],
)
def test_a_title_that_is_only_like_a_masters_is_not_the_master(setup: Setup, title: str) -> None:
    master = "merge_skill__instructions"
    setup.folder.append({"id": "ID_OTHER", "name": title, "folder": "x", "open_to_anyone": False})
    assert setup.run()[0] == 0
    setup.folder = [entry for entry in setup.folder if entry["name"] != master]
    reason = setup.error_with_nothing_written()
    assert "no doc titled" in reason and (master in reason or PLAIN_TEXT_MASTERS[master] in reason)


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


def test_a_pending_suggestion_is_written_into_the_file_as_if_it_were_accepted(setup: Setup) -> None:
    setup.docs[ONE], setup.accepted[ONE] = doc("[+SUGGESTED_INS:new]\n", suggestions=PENDING), doc("new\n")
    for path, value in ((TWO, True), (MERGE, None)):  # these can be written, because they have no suggestion
        setup.docs[path] = doc("no suggestion\n")
        setup.set_open_to_anyone(path, value)
    expected = {**setup.snapshot(), ONE: b"new\n", TWO: b"no suggestion\n", MERGE: b"no suggestion\n"}
    assert setup.run()[0] == 0
    assert setup.snapshot() == expected
    assert setup.run("--check")[0] == 0


@pytest.mark.parametrize("mode", [0o755, 0o640])
def test_permissions_are_kept(setup: Setup, mode: int) -> None:
    (setup.repo / ONE).chmod(mode)
    setup.docs[ONE] = doc("new\n")
    assert setup.run()[0] == 0
    assert (setup.repo / ONE).stat().st_mode & 0o777 == mode


# Errors that must leave every file as it was


def pending_suggestion_in_a_doc_open_to_anyone(setup: Setup, path: str) -> None:
    setup.docs[path], setup.accepted[path] = doc("[+SUGGESTED_INS:new]\n", suggestions=PENDING), doc("new\n")
    setup.set_open_to_anyone(path, True)


def pending_suggestion_in_a_doc_that_may_be_open(setup: Setup, path: str) -> None:
    pending_suggestion_in_a_doc_open_to_anyone(setup, path)
    setup.set_open_to_anyone(path, None)


def missing_doc(setup: Setup, path: str) -> None:
    setup.folder = [entry for entry in setup.folder if entry["name"] != TITLES[path]]


def second_doc_with_the_title(setup: Setup, path: str) -> None:
    setup.docs["ID_SECOND"] = setup.docs[path]  # the same text, so only the title is wrong
    setup.folder.append({"id": "ID_SECOND", "name": TITLES[path], "folder": "elsewhere", "open_to_anyone": False})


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
    pending_suggestion_in_a_doc_open_to_anyone: "pending suggestions",
    pending_suggestion_in_a_doc_that_may_be_open: "pending suggestions",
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


STDERR_END = "no access\n" * 39 + "no access!"  # 400 characters
REASONS = ["the doc is locked", "y" * 500]


def exit_1(argv: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(argv, 1, stdout="{}", stderr="start " + "x" * 300 + STDERR_END)


def exit_1_with_reasons(argv: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(argv, 1, stdout=json.dumps({"output_state": "refused", "reasons": REASONS}), stderr="a warning")


CAUSES = {exit_1: STDERR_END.replace("\n", " "), exit_1_with_reasons: "; ".join(REASONS)[:400]}


def not_json(argv: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(argv, 0, stdout="oops", stderr="")


def too_slow(argv: list[str]) -> subprocess.CompletedProcess[str]:
    raise subprocess.TimeoutExpired(argv, 120)


@pytest.mark.parametrize("failure", [exit_1, exit_1_with_reasons, not_json, too_slow])
@pytest.mark.parametrize("command", ["list-folder", "read"])
def test_a_failed_nn_gdocs_call_is_an_error(setup: Setup, command: str, failure: Callable[..., subprocess.CompletedProcess[str]]) -> None:
    setup.instead[command] = failure
    reason = setup.error_with_nothing_written()
    assert "nn-gdocs" in reason and command in reason
    if failure in CAUSES:
        call = " ".join(setup.calls[-1][3:5])  # the command and what it reads, without the options
        assert f"nn-gdocs exited 1 for {call}: {CAUSES[failure]}" in reason
        assert "y" * 400 not in reason and "a warning" not in reason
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
@pytest.mark.parametrize("blocked", [ONE, TWO, MERGE])
def test_a_failed_write_says_which_files_were_rewritten_and_a_second_run_finishes(setup: Setup, blocked: str) -> None:
    differing = [ONE, TWO, MERGE]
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


# Outside programs


@pytest.mark.parametrize("arguments, account", [([], "claude"), (["--docs-account", "agy"], "agy")])
def test_it_only_lists_the_folder_reads_the_masters_and_checks_their_cold_reads(setup: Setup, arguments: list[str], account: str) -> None:
    setup.docs[ONE] = doc("new\n")
    setup.set_open_to_anyone(ONE, True)
    setup.set_open_to_anyone(TWO, None)
    setup.run(*arguments)
    start = [str(setup.home / ".local/share/nn-gdocs-venv/bin/nn-gdocs"), "--account", account]
    assert setup.calls[0] == [*start, "list-folder", "FOLDER", "--open_to_anyone"]
    checks = [call for call in setup.calls if call[3] == "check_cold_read"]
    assert checks == [[*start, "check_cold_read", IDS[ONE]]]  # only for the file that is about to be rewritten
    reads = [call for call in setup.calls[1:] if call not in checks]
    assert all(call[:4] == [*start, "read"] for call in reads)
    options = {path: ["--pending_suggestions", "mark" if path in (ONE, TWO) else "apply"] for path in FILES}
    # The contract gives no order for the options
    assert sorted((call[4], sorted(call[5:])) for call in reads) == sorted((IDS[path], sorted(["--link_addresses", *options[path]])) for path in FILES)


FAKE_NN_GDOCS = """#!{python}
import json, sys
command = sys.argv[3]
print(json.dumps({{"files": {files!r}}} if command == "list-folder" else {{"output_state": "current"}} if command == "check_cold_read" else {doc!r}))
"""


@pytest.mark.parametrize("broken", [False, True])
def test_the_command_run_as_a_real_process_from_the_repo(setup: Setup, broken: bool) -> None:
    program = setup.home / ".local/share/nn-gdocs-venv/bin/nn-gdocs"
    program.parent.mkdir(parents=True)
    program.write_text(FAKE_NN_GDOCS.format(python=sys.executable, files=[] if broken else setup.folder, doc=doc("new\n")))
    program.chmod(0o755)
    command = [sys.executable, "-m", "nn.pinfo.docs_system.plain_text_masters_export"]
    done = subprocess.run(command, check=False, cwd=setup.repo, env={**os.environ, "HOME": str(setup.home)}, capture_output=True, text=True, timeout=60)
    has_traceback = "Traceback" in done.stderr
    assert (done.returncode, has_traceback) == (2 if broken else 0, False)
    assert json.loads(done.stdout)["output_state"] == ("error" if broken else "exported")
    assert bool(done.stderr.strip()) or not broken
    assert set(setup.snapshot().values()) == {OLD.encode() if broken else b"new\n"}


def test_every_master_has_its_file_in_this_repo() -> None:
    root = Path(__file__).resolve().parents[6]
    assert all((root / path).is_file() for path in FILES)
