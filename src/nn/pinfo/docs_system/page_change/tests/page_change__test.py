"""Tests of page_change against section 14 of docs_system__contract. Git is real, in temporary folders."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from nn.pinfo.docs_system.page_change import page_change
from nn.pinfo.docs_system.pages_folder_update.page_text import build_home_notice

BODY = "# Rules\n\nFirst rule.\nSecond rule.\n\nMiddle.\n\nFourth rule.\nLast rule.\n"
PLAN = "tools__test_plan"
NOTICE = build_home_notice("a__contract") + "\n\n"
TEXT = NOTICE + BODY
Change = dict[str, Any]


class Killed(BaseException):
    """The program is killed at this point."""


def git(folder: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=pages_folder_update", "-c", "user.email=t@example.com", *arguments], cwd=folder, capture_output=True, text=True, check=True
    ).stdout


def replace(find: str, text: str) -> Change:
    return {"op": "replace", "find": find, "text": text}


class Home:
    """The two folders as pages_folder_update makes them, the list of pages, and the program."""

    def __init__(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.capsys = capsys
        self.folder, self.closed, self.list = tmp_path / "pages", tmp_path / "closed", tmp_path / "home.json"
        self.changes, self.moved = tmp_path / "changes.json", tmp_path / "moved.json"  # the second is the list of pages on the page server
        self.page, self.other = self.folder / "a__contract.md", self.folder / "b__contract.md"
        self.plan = self.closed / f"test_plans/{PLAN}.md"
        self.list.parent.mkdir(exist_ok=True)
        self.list.write_text(json.dumps({"a__contract": "A", "b__contract": "B", PLAN: "P"}))
        for folder, files in ((self.folder, (self.page, self.other)), (self.closed, (self.plan,))):
            folder.mkdir()
            git(folder, "init", "-q", "-b", "master")
            git(folder, "commit", "-q", "--allow-empty", "-m", "Empty")
            for path in files:
                self.put(path, f"{build_home_notice(path.stem)}\n\n{BODY}")
            self.commit(folder)
        self.messages: list[tuple[str, str]] = []
        self.delivered = True
        self.git_calls = 0

    def put(self, path: Path, text: str) -> None:
        """Writes a file by hand."""
        path.parent.mkdir(exist_ok=True)
        path.unlink(missing_ok=True)
        path.write_bytes(text.encode())
        path.chmod(0o444)

    def commit(self, folder: Path) -> str:
        """A commit of pages_folder_update."""
        git(folder, "add", "-A")
        git(folder, "commit", "-q", "-m", "From Google")
        return git(folder, "rev-parse", "HEAD").strip()

    def send(self, recipient: str, text: str, _can_wait: bool) -> None:
        if not self.delivered:
            raise RuntimeError("not delivered")
        self.messages.append((recipient, text))

    def run_git(self, stop_at: int, stop: Callable[[], None], after: bool) -> Callable[..., str]:
        """Real Git, with stop called before or after the call with this number."""

        def run(arguments: list[str], folder: Path) -> str:
            self.git_calls += 1
            if self.git_calls == stop_at and not after:
                stop()
            done = git(folder, *arguments)
            if self.git_calls == stop_at and after:
                stop()
            return done

        return run

    def call(self, arguments: list[str], agent: str = "a_manager", **more: Any) -> tuple[int, dict[str, Any]]:
        environment = {**os.environ, "NN_AGENT_NAME": agent}
        given: dict[str, Any] = {"environment": environment, "machine": "ned-box", "lock_wait_s": 0, "send_message": self.send} | more
        code = page_change.main(
            arguments, pages_folder=self.folder, closed_folder=self.closed, pages_with_file_as_home=self.list, moved_pages_list=self.moved, **given
        )
        self.shown = self.capsys.readouterr()
        output = json.loads(self.shown.out)
        dry_run = "--dry_run" in arguments
        assert {"output_state", "changed", "title", "path", "commit", "reasons", "warnings", "dry_run"} <= output.keys()
        assert (code, output["output_state"]) in ((0, "changed"), (1, "blocked"), (2, "error"))
        assert output["dry_run"] == dry_run and bool(output["commit"]) == (output["changed"] and not dry_run)
        assert not output["changed"] or (code == 0 and (not dry_run or output["planned_actions"]))
        assert bool(output["reasons"]) == (code != 0) and (code != 2 or self.shown.err)
        return code, output

    def change(self, changes: object, title: str = "a__contract", *options: str, **more: Any) -> tuple[int, dict[str, Any]]:
        self.changes.write_text(changes if isinstance(changes, str) else json.dumps(changes))
        return self.call([title, "--changes", str(self.changes), *options], **more)

    def undo(self, commit: str, *options: str, **more: Any) -> tuple[int, dict[str, Any]]:
        return self.call(["a__contract", "--undo", commit, *options], **more)

    def changed(self, changes: list[Change], **more: Any) -> str:
        code, output = self.change(changes, **more)
        assert code == 0 and output["changed"], output
        return str(output["commit"])

    def move_to_server(self, title: str = "a__contract", state: str = "moved") -> None:
        """What page_home_move does with the list."""
        entry = {"doc_id": "A", "server_page": "a_page", "state": state, "google_doc": "kept_up_to_date"}
        self.moved.write_text(json.dumps({"server": "http://127.0.0.1:1", "change_command": "change_it TITLE --now", "pages": {title: entry}}))

    def snapshot(self) -> dict[str, object]:
        """All that a run which changes nothing leaves as it was."""
        found: dict[str, object] = {str(path): path.read_bytes() for path in (self.page, self.other, self.plan)}
        return found | {str(folder): git(folder, "for-each-ref") + git(folder, "status", "--porcelain") for folder in (self.folder, self.closed)}

    def kept(self) -> list[str]:
        """The page's text on each branch undone/COMMIT."""
        commits = git(self.folder, "for-each-ref", "--format=%(objectname)", "refs/heads/undone").split()
        return [git(self.folder, "show", f"{commit}:a__contract.md") for commit in commits]

    @contextmanager
    def locked(self) -> Iterator[None]:
        with (self.folder / ".git/nn_pages_lock").open("a") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            yield


@pytest.fixture
def home(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Home:
    return Home(tmp_path, capsys)


def test_a_list_of_changes_is_one_commit_of_the_agent_with_only_this_page(home: Home) -> None:
    changes = [
        replace("First rule.\nSecond rule.", "Rule \\1: C:\\new, für 5 €."),
        {"op": "insert_after", "find": "für 5 €.", "text": "\n- \\g<0>"},
        {"op": "insert_before", "find": "Middle.", "text": "Before the "},
        {"op": "append", "text": "The end."},
    ]
    code, output = home.call(["a__contract", "--changes", "-"], stdin=lambda: json.dumps(changes))
    expected = NOTICE + "# Rules\n\nRule \\1: C:\\new, für 5 €.\n- \\g<0>\n\nBefore the Middle.\n\nFourth rule.\nLast rule.\nThe end."
    assert code == 0 and home.page.read_text(encoding="utf-8").removesuffix("\n") == expected
    assert (output["title"], output["path"], output["warnings"]) == ("a__contract", str(home.page), [])
    assert stat.S_IMODE(home.page.stat().st_mode) == 0o444
    assert git(home.folder, "log", "-1", "--format=%an|%s").strip() == "a_manager|a_manager: a__contract"
    assert git(home.folder, "rev-parse", output["commit"]) == git(home.folder, "rev-parse", "HEAD")
    assert git(home.folder, "show", "--format=", "--name-only", "HEAD").split() == ["a__contract.md"]
    assert git(home.folder, "status", "--porcelain") == "" and home.messages == []


def test_a_test_plan_is_changed_in_the_closed_folder(home: Home) -> None:
    code, output = home.change([replace("Middle.", "Center.")], PLAN)
    assert code == 0 and "Center." in home.plan.read_text() and output["path"] == str(home.plan)
    assert "Center." in git(home.closed, "show", f"HEAD:test_plans/{PLAN}.md")


def test_append_begins_on_a_new_line(home: Home) -> None:
    home.put(home.page, NOTICE + "No line break at the end")
    home.commit(home.folder)
    home.changed([{"op": "append", "text": "New line.\n"}])
    assert home.page.read_text() == NOTICE + "No line break at the end\nNew line.\n"


GOOD = replace("Middle.", "Center.")


@pytest.mark.parametrize(
    "changes, number",
    [
        ([GOOD, replace("Middle.", "Gone by now.")], "2"),
        ([GOOD, replace("rule.", "Four times.")], "2"),
        ([replace("Middle.", "aaa"), replace("aa", "b")], "2"),
        ([replace("middle.", "Another case.")], "1"),
    ],
    ids=["not there", "several", "overlapping", "capitals"],
)
def test_a_list_that_cannot_be_made_whole_changes_nothing(home: Home, changes: list[Change], number: str) -> None:
    before = home.snapshot()
    code, output = home.change(changes)
    assert code == 1 and number in output["reasons"][0]
    assert home.snapshot() == before


@pytest.mark.parametrize("options", [[], ["--dry_run"]], ids=["real run", "dry run"])
def test_what_would_leave_the_page_as_it_is_succeeds_without_a_commit(home: Home, options: list[str]) -> None:
    undone_already = home.changed([replace("First rule.", "Rule one.")])
    assert home.undo(undone_already)[1]["changed"]
    before = home.snapshot()
    results = [
        home.change([replace("Middle.", "Middle.")], "a__contract", *options),
        home.change([GOOD, replace("Center.", "Middle.")], "a__contract", *options),
        home.undo(undone_already, *options),
    ]
    assert [(code, output["changed"]) for code, output in results] == [(0, False)] * 3
    assert home.snapshot() == before


@pytest.mark.parametrize("options", [[], ["--dry_run"]], ids=["real run", "dry run"])
def test_a_page_that_has_not_moved_to_its_file_yet_is_refused(home: Home, options: list[str]) -> None:
    copy = "(A copy of the Google Doc a__contract. Never edit this file: change the doc, for example with nn-gdocs doc_change_list_apply a__contract --changes FILE.)"
    home.put(home.page, f"{copy}\n\n{BODY}")
    home.commit(home.folder)
    before = home.snapshot()
    assert home.change([GOOD], "a__contract", *options)[0] == 1
    assert home.snapshot() == before and home.messages == []


def test_another_page_is_refused_and_the_reason_names_nn_gdocs(home: Home) -> None:
    home.list.write_text(json.dumps({"a__contract": "A"}))
    before = home.snapshot()
    code, output = home.change([GOOD], "b__contract")
    assert code == 1 and "nn-gdocs doc_change_list_apply" in " ".join(output["reasons"])
    assert home.snapshot() == before


@pytest.mark.parametrize(
    "changes",
    [
        "[{",
        {"op": "append", "text": "x"},
        [],
        [GOOD, {"op": "comment", "find": "Last", "text": "x"}],
        [GOOD, {"op": "replace", "find": "rule.", "text": "x", "occurrence": 2}],
        [GOOD, {"op": "replace", "text": "x"}],
        [GOOD, {"op": "insert_after", "find": "", "text": "x"}],
    ],
    ids=["no JSON", "no list", "empty", "operation", "field", "no find", "empty find"],
)
def test_bad_input_changes_nothing(home: Home, changes: object) -> None:
    before = home.snapshot()
    assert home.change(changes)[0] == 2
    assert home.snapshot() == before


@pytest.mark.parametrize(
    "agent, folder, expected",
    [
        ("a_manager", "NN-worktrees/b_manager", "a_manager"),
        ("", "NN-worktrees/b_manager/src", "b_manager"),
        ("", "NN-worktrees/nn-leader-TASK", "nn-leader"),
        ("", "NN", None),
    ],
)
def test_the_commit_has_the_name_of_the_agent_or_there_is_none(
    home: Home, monkeypatch: pytest.MonkeyPatch, agent: str, folder: str, expected: str | None
) -> None:
    before = home.snapshot()
    for variable in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(variable, "somebody_else")  # as named agents' sessions set them for Git
    code, _ = home.change([GOOD], agent=agent, current_folder=Path.home() / folder)
    if expected is None:
        assert code == 2 and home.snapshot() == before
    else:
        assert code == 0 and git(home.folder, "log", "-1", "--format=%an|%cn|%s").strip() == f"{expected}|{expected}|{expected}: a__contract"
        assert "somebody_else" not in git(home.folder, "log", "-1", "--format=%ae|%ce")


def test_on_another_machine_nothing_changes(home: Home) -> None:
    before = home.snapshot()
    code, output = home.change([GOOD], machine="Neds-Mac")
    assert code == 2 and "ssh" in " ".join(output["reasons"]) and home.snapshot() == before


def test_a_dry_run_goes_by_the_newest_commit_and_touches_nothing(home: Home) -> None:
    commit = home.changed([GOOD])
    home.put(home.page, "Changed by hand.\n")
    before = home.snapshot()
    with home.locked():
        code, output = home.change([replace("Center.", "New.")], "a__contract", "--dry_run")
        assert code == 0 and output["changed"]
        assert home.change([replace("Changed by hand.", "New.")], "a__contract", "--dry_run")[0] == 1
        code, output = home.undo(commit, "--dry_run")
        assert code == 0 and output["changed"]
    assert home.snapshot() == before and home.messages == []


def test_a_taken_lock_is_an_error_and_nothing_changes(home: Home) -> None:
    before = home.snapshot()
    with home.locked():
        assert home.change([GOOD], lock_wait_s=0.2)[0] == 2
    assert home.snapshot() == before
    assert home.change([GOOD])[0] == 0


def test_an_undo_takes_back_one_commit_and_leaves_later_changes(home: Home) -> None:
    first = home.changed([replace("First rule.", "Rule one.")])
    home.changed([replace("Last rule.", "The very last.")], agent="b_manager")
    code, output = home.undo(first)
    assert code == 0 and home.page.read_text() == TEXT.replace("Last rule.", "The very last.")
    assert git(home.folder, "log", "-1", "--format=%an|%s").strip() == "a_manager|a_manager: a__contract"
    assert home.undo(output["commit"])[0] == 0
    assert home.page.read_text() == TEXT.replace("Last rule.", "The very last.").replace("First rule.", "Rule one.")
    assert stat.S_IMODE(home.page.stat().st_mode) == 0o444


def test_an_undo_of_a_commit_with_two_pages_takes_back_only_this_page(home: Home) -> None:
    for path in (home.page, home.other):
        home.put(path, TEXT.replace("Middle.", "Center."))
    assert home.undo(home.commit(home.folder))[0] == 0
    assert home.page.read_text() == TEXT and "Center." in home.other.read_text()
    assert git(home.folder, "show", "--format=", "--name-only", "HEAD").split() == ["a__contract.md"]


@pytest.mark.parametrize("case", ["same line", "next line", "no such commit", "another page", "made the page"])
def test_an_undo_that_cannot_be_made_is_refused(home: Home, case: str) -> None:
    made = git(home.folder, "rev-parse", "HEAD").strip()
    commit = home.changed([replace("First rule.", "Rule one.")])
    if case == "same line":
        home.changed([replace("Rule one.", "Rule number one.")])
    elif case == "next line":
        home.changed([replace("Second rule.", "Rule two.")])
    else:
        other = home.changed([GOOD], title="b__contract")
        commit = {"no such commit": "0123456789" * 4, "another page": other, "made the page": made}[case]
    before = home.snapshot()
    assert home.undo(commit)[0] == 1
    assert home.snapshot() == before


AGENT_AT_WORK = """
import json, os, sys
from pathlib import Path
from nn.pinfo.docs_system.page_change import page_change
folder, closed, pages, changes, title, name = sys.argv[1:]
for number in range(4):
    Path(changes).write_text(json.dumps([{"op": "append", "text": f"{name} {number}.\\n"}]))
    code = page_change.main([title, "--changes", changes], pages_folder=Path(folder), closed_folder=Path(closed), pages_with_file_as_home=Path(pages),
        environment={**os.environ, "NN_AGENT_NAME": name}, machine="ned-box")
    assert code == 0
"""


def test_agents_that_write_at_the_same_time_lose_nothing(home: Home, tmp_path: Path) -> None:
    agents = {"a_manager": "a__contract", "b_manager": "a__contract", "c_manager": "a__contract", "d_manager": "b__contract"}
    running = [
        subprocess.Popen(
            [sys.executable, "-c", AGENT_AT_WORK, str(home.folder), str(home.closed), str(home.list), str(tmp_path / f"{name}.json"), title, name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for name, title in agents.items()
    ]
    assert [process.wait(timeout=100) for process in running] == [0] * 4
    for name, title in agents.items():
        text = (home.folder / f"{title}.md").read_text()
        assert all(text.count(f"{name} {number}.\n") == 1 for number in range(4))
        assert len(git(home.folder, "log", f"--author={name}", "--format=%h").split()) == 4
    assert git(home.folder, "status", "--porcelain") == ""


@pytest.mark.parametrize("how", ["killed before", "killed after", "failed"])
def test_a_run_that_stops_at_any_git_command_leaves_a_whole_page_and_the_next_one_works(tmp_path: Path, capsys: pytest.CaptureFixture[str], how: str) -> None:
    new = TEXT.replace("Middle.", "Center.")
    seen, stop_at = set(), 0

    def stop() -> None:
        if how == "failed":
            raise subprocess.CalledProcessError(128, ["git"], output="", stderr="fatal: no space left")
        raise Killed

    while True:
        stop_at += 1
        assert stop_at < 60, "the program calls Git without end"
        home = Home(tmp_path / str(stop_at), capsys)
        code = None
        try:
            code, _ = home.change([GOOD], run_git=home.run_git(stop_at, stop, how == "killed after"))
        except Killed:
            pass
        if home.git_calls < stop_at:
            break
        text, in_head = home.page.read_text(), git(home.folder, "show", "HEAD:a__contract.md")
        seen.add((text == new, in_head == new))
        assert {text, in_head} <= {TEXT, new}
        if code is not None:
            assert (text, in_head) == ((new, new) if code == 0 else (TEXT, TEXT))
        home.changed([replace("Last rule.", "The very last.")], agent="b_manager")
        assert home.page.read_text() == in_head.replace("Last rule.", "The very last.")
        assert "Center." not in git(home.folder, "show", "--format=", "--unified=0", "HEAD")
        assert git(home.folder, "status", "--porcelain") == ""
    assert (False, False) in seen


def test_a_lock_that_a_killed_git_left_stops_nobody(home: Home) -> None:
    (home.folder / ".git/index.lock").touch()
    home.changed([GOOD])
    assert "Center." in git(home.folder, "show", "HEAD:a__contract.md")


@pytest.mark.parametrize("delivered, staged", [(True, False), (False, True)])
def test_a_change_by_hand_is_kept_apart_and_docs_manager_hears_of_it(home: Home, delivered: bool, staged: bool) -> None:
    by_hand = TEXT + "By hand.\n"
    home.put(home.page, by_hand)
    home.put(home.other, by_hand)
    home.put(home.folder / "new.md", by_hand)
    if staged:
        git(home.folder, "add", "--all")  # as a pages_folder_update leaves the index that was stopped before its commit
    home.delivered = delivered
    code, output = home.change([GOOD])
    assert code == 0 and home.page.read_text() == TEXT.replace("Middle.", "Center.") == git(home.folder, "show", "HEAD:a__contract.md")
    assert home.kept() == [by_hand] and home.other.read_text() == by_hand
    (kept,) = git(home.folder, "for-each-ref", "--format=%(objectname)", "refs/heads/undone").split()
    for commit in ("HEAD", kept):
        assert git(home.folder, "show", "--format=", "--name-only", commit).split() == ["a__contract.md"]
    assert output["warnings"]
    assert [recipient for recipient, _ in home.messages] == ["docs_manager"] * delivered
    assert all("a__contract" in text and "b__contract" not in text for _, text in home.messages)


def test_a_deleted_file_is_put_back_before_the_change(home: Home) -> None:
    home.page.unlink()
    code, output = home.change([GOOD])
    assert code == 0 and output["warnings"] and [recipient for recipient, _ in home.messages] == ["docs_manager"]
    assert home.page.read_text() == TEXT.replace("Middle.", "Center.") == git(home.folder, "show", "HEAD:a__contract.md")


@pytest.mark.parametrize("options", [[], ["--dry_run"]], ids=["real run", "dry run"])
def test_in_a_folder_that_is_no_git_repository_nothing_is_made(home: Home, options: list[str]) -> None:
    shutil.rmtree(home.folder / ".git")
    assert home.change([GOOD], "a__contract", *options)[0] == 2
    assert not (home.folder / ".git").exists() and home.page.read_text() == TEXT


def test_after_each_commit_the_google_doc_is_brought_up_to_date_and_trouble_is_only_a_warning(home: Home) -> None:
    asked: list[tuple[str, bool]] = []
    trouble = ""

    def update_docs(title: str) -> str:
        with (home.folder / ".git/nn_pages_lock").open("a") as file:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)  # fails if page_change still has the lock
        asked.append((title, "Center." in git(home.folder, "show", "HEAD:a__contract.md")))
        return trouble

    code, output = home.change([GOOD], update_docs=update_docs)
    assert (code, output["changed"], output["warnings"], asked) == (0, True, [], [("a__contract", True)])

    trouble = "somebody typed in the doc"
    code, output = home.undo(output["commit"], update_docs=update_docs)
    assert (code, output["changed"], asked[1:]) == (0, True, [("a__contract", False)])
    assert trouble in " ".join(output["warnings"]) and home.page.read_text() == TEXT

    asked.clear()
    results = [
        home.change([GOOD], "a__contract", "--dry_run", update_docs=update_docs),
        home.change([replace("Gone.", "New.")], update_docs=update_docs),
        home.change([replace("Middle.", "Middle.")], update_docs=update_docs),
    ]
    assert [code for code, _ in results] == [0, 1, 0] and asked == []


def program(tmp_path: Path, text: str) -> list[str]:
    """A command that stands for google_docs_from_files_update."""
    path = tmp_path / "program.py"
    with path.open("x") as file:  # fails if the test has made one already, which this one would replace
        file.write(text)
    return [sys.executable, str(path)]


@pytest.mark.parametrize(
    "exit_code, updated, not_up_to_date, reasons, warned",
    [
        (0, ["a__contract"], [], [], False),
        (0, [], [], [], False),  # the timer's own run was faster
        (1, ["a__contract"], ["b__contract"], ["b__contract: refused"], False),
        (1, [], ["b__contract"], ["b__contract: somebody typed"], False),
        (1, ["b__contract"], ["a__contract"], ["a__contract: somebody typed"], True),
        (1, ["a__contract"], ["b__contract", "a__contract"], ["a__contract: refused", "b__contract: refused"], True),
        (2, [], [], ["another run held the lock"], True),
    ],
)
def test_the_agent_hears_why_the_google_doc_may_lack_its_change(
    tmp_path: Path, exit_code: int, updated: list[str], not_up_to_date: list[str], reasons: list[str], warned: bool
) -> None:
    answer = json.dumps({"output_state": "any", "changed": bool(updated), "updated": updated, "not_up_to_date": not_up_to_date, "reasons": reasons})
    why = page_change.update_google_docs("a__contract", command=program(tmp_path, f"print({answer!r})\nraise SystemExit({exit_code})"), wait_s=30)
    assert bool(why) == warned and (not warned or reasons[0] in why)


@pytest.mark.parametrize("text", ["print('Traceback')", "raise SystemExit(1)", None], ids=["no JSON", "no output", "cannot start"])
def test_the_agent_hears_of_a_program_that_gives_no_answer_or_cannot_start(tmp_path: Path, text: str | None) -> None:
    command = program(tmp_path, text) if text else [str(tmp_path / "missing")]
    assert page_change.update_google_docs("a__contract", command=command, wait_s=30)


REPORT_ENVIRONMENT = """
import json, os
from pathlib import Path
(Path(__file__).parent / "environment.json").write_text(json.dumps(dict(os.environ)))
print('{"updated": [], "not_up_to_date": [], "reasons": []}')
"""


def test_the_program_sees_nothing_of_the_agents_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CLAUDE_CODE_SESSION_ID", "NN_AGENT_NAME", "NN_GDOCS_ACCOUNT", "SOME_OTHER_VARIABLE"):
        monkeypatch.setenv(name, "of_the_agent")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.setenv("USER", "somebody")
    monkeypatch.delenv("LOGNAME", raising=False)
    passed_on = ("HOME", "PATH", "LANG", "USER", "LOGNAME", "SHELL", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
    assert not page_change.update_google_docs("a__contract", command=program(tmp_path, REPORT_ENVIRONMENT), wait_s=30)
    seen = json.loads((tmp_path / "environment.json").read_text())
    assert seen == {name: os.environ[name] for name in passed_on if name in os.environ}


def test_a_full_disk_during_the_update_is_only_a_warning_because_the_change_is_made(home: Home, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    command = program(tmp_path, 'print(\'{"updated": [], "not_up_to_date": [], "reasons": []}\')')

    def update_docs(title: str) -> str:
        # Making any temporary file fails from here on, as with a full /tmp.
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "missing"))
        return page_change.update_google_docs(title, command=command, wait_s=30)

    code, output = home.change([GOOD], update_docs=update_docs)
    assert (code, output["output_state"], output["changed"]) == (0, "changed", True) and output["warnings"]
    assert output["commit"] and git(home.folder, "rev-parse", "HEAD").startswith(output["commit"])
    assert home.page.read_text() == TEXT.replace("Middle.", "Center.") == git(home.folder, "show", "HEAD:a__contract.md")


SLOW_PROGRAM = """
import sys, time
from pathlib import Path
here = Path(__file__).parent
deadline = time.monotonic() + 60  # so that it ends too if the test was killed
while not (here / "go_on").exists():
    if time.monotonic() > deadline:
        sys.exit("the test never let this program go on")
    time.sleep(0.02)
print('{"updated": ["a__contract"], "not_up_to_date": [], "reasons": []}', flush=True)
print("done", file=sys.stderr, flush=True)
(here / "at_its_end").touch()
"""
AGENT_THAT_WAITS = """
import json, sys
from nn.pinfo.docs_system.page_change import page_change
print(page_change.update_google_docs("a__contract", command=json.loads(sys.argv[1]), wait_s=0.3))
"""


def test_a_slow_program_is_waited_for_no_longer_and_goes_on_to_its_end_after_page_change_has_ended(tmp_path: Path) -> None:
    command = json.dumps(program(tmp_path, SLOW_PROGRAM))
    try:
        # The timeout is reached too if the program keeps the agent's stdout or stderr open.
        waited = subprocess.run([sys.executable, "-c", AGENT_THAT_WAITS, command], capture_output=True, text=True, timeout=30, check=True)
        assert waited.stdout.strip() and not (tmp_path / "at_its_end").exists()
    finally:
        (tmp_path / "go_on").touch()
    end = time.monotonic() + 30
    while not (tmp_path / "at_its_end").exists():
        assert time.monotonic() < end, "the program was stopped"
        time.sleep(0.02)


@pytest.mark.parametrize("state", ["moving", "moved"])
def test_a_page_on_the_page_server_is_refused_with_the_command_that_changes_it(home: Home, state: str) -> None:
    commit = home.changed([GOOD])
    home.move_to_server(state=state)
    before = home.snapshot()
    for code, output in (home.change([replace("First rule.", "Rule one.")]), home.undo(commit, "--dry_run")):
        assert code == 1 and ("change_it a__contract --now" in " ".join(output["reasons"])) == (state == "moved")
    assert home.snapshot() == before
    assert home.change([GOOD], "b__contract")[0] == 0
    home.move_to_server("An old page", state)
    code, output = home.change([GOOD], "An old page")
    assert code == 1 and ("change_it 'An old page' --now" in " ".join(output["reasons"])) == (state == "moved")


def test_a_page_that_moves_to_the_page_server_while_page_change_waits_for_the_lock_is_refused(home: Home) -> None:
    before, locked = home.snapshot(), threading.Event()

    def move() -> None:
        with home.locked():
            locked.set()
            time.sleep(0.5)
            home.move_to_server(state="moving")

    other = threading.Thread(target=move)
    other.start()
    locked.wait()
    assert home.change([GOOD], lock_wait_s=30)[0] == 1
    other.join()
    assert home.snapshot() == before


@pytest.mark.parametrize("damaged", ["{", "[]"])
def test_a_damaged_list_of_pages_on_the_page_server_is_an_error(home: Home, damaged: str) -> None:
    home.moved.write_text(damaged)
    before = home.snapshot()
    assert home.change([GOOD])[0] == 2 and home.snapshot() == before
