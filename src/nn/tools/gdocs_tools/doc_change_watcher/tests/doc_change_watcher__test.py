"""tools__contract, section 10: doc_change_watcher runs three checks on each doc that changed, once it has been quiet for 2 minutes.

The tests run the watcher in a small world of its own: a clock that only sleeping moves, docs that change, and fakes of nn-gdocs, the header check and the comment check.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import pytest

from nn.tools.gdocs_tools.doc_change_watcher.doc_change_watcher__cli import run_doc_change_watcher_cli

START = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
NN_GDOCS = "/made-up/nn-gdocs"
DOC = "application/vnd.google-apps.document"
HEADER_CHECK = ["-m", "nn.PIA.prose_info.doc_header_sweep", "--apply", "--field", "owner", "--field", "last_edit"]
COMMENT_CHECK = ["-m", "nn.PIA.prose_info.comment_thread_sweep"]
SECOND, MINUTE, HOUR = timedelta(seconds=1), timedelta(minutes=1), timedelta(hours=1)
QUIET = 2 * MINUTE
ROUND = 10 * SECOND
A, B, C = "IdA_0123456789-abcdefghij", "IdB_0123456789-abcdefghij", "IdC_0123456789-abcdefghij"


def reply(exit_code: int = 0, **out) -> SimpleNamespace:
    states = {0: "ok", 1: "refused", 2: "error"}
    out = {"output_state": states.get(exit_code, "error")} | ({"reasons": ["Something."]} if exit_code else {}) | out
    return SimpleNamespace(returncode=exit_code, stdout=json.dumps(out), stderr="Something.\n" if exit_code else "")


def swept(*, closed: int = 0, candidates: int = 0, errors: list[dict] | None = None) -> SimpleNamespace:
    """What the comment check answers, with this many threads that it closed or would close. With errors it exits 2, and gives them instead of reasons."""
    threads = [{"comment_id": f"comment.{number}"} for number in range(max(closed, candidates))]
    out = {"output_state": "error" if errors else "swept", "closed": threads[:closed], "candidates": threads[:candidates], "errors": errors or []}
    return SimpleNamespace(returncode=2 if errors else 0, stdout=json.dumps(out), stderr="")


def times_out(*_args) -> SimpleNamespace:
    raise subprocess.TimeoutExpired("a command", 1)


def stops(*_args) -> SimpleNamespace:
    raise KeyboardInterrupt


@dataclass
class Doc:
    modified: datetime
    title: str = "NN Some page"
    mime_type: str = DOC
    trashed: bool = False
    listed: datetime | None = None  # the time that list-changes gives, when it lags behind


@dataclass
class Call:
    name: str
    at: datetime
    docs: list[str]
    command: list[str]
    is_dry: bool  # whether a check was told to write nothing


@dataclass
class Result:
    exit_code: int
    reports: list[dict]
    stderr: str


@dataclass
class World:
    state: Path
    capsys: pytest.CaptureFixture[str]
    now: datetime = START
    docs: dict[str, Doc] = field(default_factory=dict)  # a doc that isn't here was removed
    feed: list[str] = field(default_factory=list)  # the ID of each doc that changed. A token is the number of changes before it
    calls: list[Call] = field(default_factory=list)
    sleeps: list[float] = field(default_factory=list)
    messages: list[tuple[datetime, str, str]] = field(default_factory=list)
    events: list[tuple[datetime, Callable[[], None]]] = field(default_factory=list)
    wrong: list[str] = field(default_factory=list)  # what the watcher may never do
    end: datetime = START
    # What the fakes answer. By default no check finds anything to do.
    list_changes: Callable[[], SimpleNamespace | None] = lambda: None  # None: the usual answer
    probe: Callable[[str], SimpleNamespace | None] = lambda _doc_id: None
    header_check: Callable[[list[str]], SimpleNamespace] = lambda _ids: reply(output_state="done", written=[], reasons=[])
    link: Callable[[str], SimpleNamespace] = lambda _doc_id: reply(changed=False, link_state="nothing_to_link")
    sweep: Callable[[str], SimpleNamespace] = lambda _doc_id: swept()
    message_error: Exception | None = None

    def edit(self, doc_id: str, **changes) -> None:
        """Someone changes a doc, or makes it."""
        doc = self.docs.setdefault(doc_id, Doc(self.now))
        doc.modified = self.now
        for name, value in changes.items():
            setattr(doc, name, value)
        self.feed.append(doc_id)

    def after(self, wait: timedelta, event: Callable[[], None]) -> None:
        self.events.append((self.now + wait, event))

    def every(self, step: timedelta, count: int, event: Callable[[], None]) -> None:
        for number in range(count):
            self.after(step * number, event)

    # What the watcher is given.

    def clock(self) -> datetime:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        if len(self.sleeps) > 30_000:
            raise KeyboardInterrupt
        self.advance(timedelta(seconds=seconds))
        if self.now >= self.end:
            raise KeyboardInterrupt

    def advance(self, time: timedelta) -> None:
        until = self.now + time
        while due := [event for event in self.events if event[0] <= until]:
            event = min(due, key=lambda found: found[0])
            self.events.remove(event)
            self.now = max(self.now, event[0])
            event[1]()
        self.now = until

    def send_message(self, recipient: str, text: str) -> None:
        self.messages.append((self.now, recipient, text))
        if self.message_error:
            raise self.message_error

    def run_command(self, command: list[str], *, timeout_s: float) -> SimpleNamespace:
        try:
            name, docs, limit, answer = self._understand(command)
        except (ValueError, IndexError, KeyError) as error:
            self.wrong.append(f"a command that the fake can't read: {command} ({error!r})")
            raise
        if timeout_s != limit:
            self.wrong.append(f"{name} may take {timeout_s} s, not {limit}")
        is_dry = "--apply" not in command if name == "comment_check" else "--dry_run" in command or "--dry-run" in command
        self.calls.append(Call(name, self.now, docs, command, is_dry))
        return answer()

    def _understand(self, command: list[str]) -> tuple[str, list[str], int, Callable[[], SimpleNamespace]]:
        if command[:3] == [sys.executable, *COMMENT_CHECK]:
            options = [word for word in command[3:] if word != "--apply"]
            if sorted(options[::2]) != ["--account", "--doc"]:
                raise ValueError("not the comment check's options")
            doc_id = options[options.index("--doc") + 1]
            return "comment_check", [doc_id], 600, lambda: self.sweep(doc_id)
        if command[0] == sys.executable:
            command = [word for word in command if word != "--dry_run"]
            options = command[1 + len(HEADER_CHECK) :]
            if command[1 : 1 + len(HEADER_CHECK)] != HEADER_CHECK or set(options[::2]) != {"--doc"}:
                raise ValueError("not the header check")
            docs = options[1::2]
            return "header_check", docs, 600, lambda: self.header_check(docs)
        if command[1] != "--account":
            raise ValueError("no account")
        name, *arguments = command[3:]
        if name == "list-changes":
            return name, [], 120, lambda: self.list_changes() or self._changes_since(arguments)
        if name == "probe-doc":
            (doc_id,) = arguments
            return name, [doc_id], 120, lambda: self.probe(doc_id) or self._probed(doc_id)
        if name == "link_doc_names":
            (doc_id,) = set(arguments) - {"--unattended", "--dry-run"}
            if "--unattended" not in arguments:
                raise ValueError("not --unattended")
            return name, [doc_id], 600, lambda: self.link(doc_id)
        raise ValueError("an unknown command")

    def _changes_since(self, arguments: list[str]) -> SimpleNamespace:
        token = str(len(self.feed))
        if not arguments:
            return reply(changes=[], next_token=token)
        option, since = arguments
        if option != "--since" or not since.isdigit():
            return reply(2)
        changed = self.feed[int(since) :]
        changes = []
        for doc_id in dict.fromkeys(changed):
            if doc := self.docs.get(doc_id):
                time = drive_time(doc.listed or doc.modified)
                changes.append({"doc_id": doc_id, "title": doc.title, "mime_type": doc.mime_type, "modified_time": time, "trashed": doc.trashed})
            else:
                changes.append({"doc_id": doc_id, "removed": True})
        return reply(changes=changes, next_token=token)

    def _probed(self, doc_id: str) -> SimpleNamespace:
        if not (doc := self.docs.get(doc_id)):
            return reply(1, output_state="not_found")
        return reply(document_id=doc_id, name=doc.title, version="1", modified_time=drive_time(doc.modified))

    # Running it, and what it did.

    def cli(self, *argv: str) -> int:
        fakes = {"run_command": self.run_command, "now": self.clock, "sleep": self.sleep, "send_message": self.send_message}
        return run_doc_change_watcher_cli(["--state", str(self.state), "--nn-gdocs-bin", NN_GDOCS, *argv], **fakes)

    def run(self, time: timedelta = timedelta(), *argv: str) -> Result:
        """Run the watcher for this long, and then stop it with Ctrl-C."""
        self.end = self.now + time
        self.capsys.readouterr()
        exit_code = self.cli(*argv)
        captured = self.capsys.readouterr()
        return Result(exit_code, [json.loads(line) for line in captured.out.splitlines()], captured.err)

    def run_ok(self, time: timedelta = timedelta(), *argv: str) -> list[dict]:
        result = self.run(time, *argv)
        assert result.exit_code == 0, result
        return result.reports

    def run_in_parts(self, time: timedelta, part: timedelta, *argv: str) -> list[dict]:
        """As run_ok, but with a restart after each part."""
        end, reports = self.now + time, []
        while self.now < end:
            reports += self.run_ok(min(part, end - self.now), *argv)
        return reports

    def checks(self, doc_id: str | None = None) -> list[Call]:
        """The runs of the checks, or only those with this doc, each as its call of the header check."""
        return [call for call in self.calls if call.name == "header_check" and (doc_id is None or doc_id in call.docs)]

    def linked(self) -> list[str]:
        return [call.docs[0] for call in self.calls if call.name == "link_doc_names"]

    def commented(self) -> list[str]:
        """The docs that the comment check ran on."""
        return [call.docs[0] for call in self.calls if call.name == "comment_check"]

    def since(self) -> list[str | None]:
        """The token of each call of list-changes."""
        return [call.command[-1] if "--since" in call.command else None for call in self.calls if call.name == "list-changes"]


CHECKS = ["header_check", "link", "sweep"]  # what gives each check's answer in a World, in the order in which they run


def drive_time(time: datetime) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.") + f"{time.microsecond // 1000:03}Z"


@pytest.fixture
def new_world(tmp_path, capsys) -> Iterator[World]:
    """A world in which the watcher never ran."""
    world = World(tmp_path / "state/watcher.json", capsys)
    yield world
    assert not world.wrong
    assert all(recipient == "tools_manager" for _, recipient, _ in world.messages)
    runs = [call.at for call in world.checks() if not call.is_dry]
    assert all(later - earlier >= MINUTE for earlier, later in pairwise(runs)), "two runs of the checks within a minute"


@pytest.fixture
def world(new_world) -> World:
    """A world in which the watcher ran once, so that it has a state file, and has stopped."""
    new_world.run_ok(timedelta(), "--once")
    new_world.calls.clear()
    return new_world


def is_soon(late: timedelta) -> bool:
    """Whether something happened in the round in which it was due, or in the next one."""
    return timedelta() <= late <= 2 * ROUND


# The start, the calls and the output.


def test_without_a_state_file_it_starts_from_now(new_world) -> None:
    new_world.edit(A)
    new_world.now += HOUR
    assert new_world.run_ok(10 * MINUTE) == [] and new_world.checks() == []
    assert new_world.since()[:2] == [None, "1"] and None not in new_world.since()[1:]
    new_world.edit(B)
    new_world.run_ok(5 * MINUTE)
    assert [call.docs for call in new_world.checks()] == [[B]]


def test_a_changed_doc_gets_each_check_once_and_one_line_of_output(world) -> None:
    world.edit(A)
    edited = world.now
    (report,) = world.run_ok(20 * MINUTE)
    names = [call.name for call in world.calls if call.name != "list-changes"]
    assert names[-4:] == ["probe-doc", "header_check", "link_doc_names", "comment_check"]
    assert all(names.count(check) == 1 for check in names[-3:]) and not any(call.is_dry for call in world.calls)
    (check,) = world.checks()
    assert is_soon(check.at - edited - QUIET)
    at = datetime.fromisoformat(report["at"])
    assert at.utcoffset() == timedelta() and abs(at - check.at) <= SECOND, report
    assert report["docs"] == [A] and [result["check"] for result in report["results"]] == ["doc_header_sweep", "link_doc_names", "comment_thread_sweep"], report
    for result in report["results"]:
        assert (result["exit_code"], result["written"], result["failed"], result["reasons"]) == (0, [], [], []), report
    assert world.messages == []


@pytest.mark.parametrize(("options", "account"), [([], "claude"), (["--account", "codex"], "codex")])
def test_nn_gdocs_and_the_comment_check_are_called_with_the_account(world, options, account) -> None:
    world.edit(A)
    world.run_ok(3 * MINUTE, *options)
    calls = [call for call in world.calls if call.name != "header_check"]
    assert {call.name for call in calls} == {"list-changes", "probe-doc", "link_doc_names", "comment_check"}
    for call in calls:
        assert call.command[call.command.index("--account") + 1] == account, call
        assert call.name == "comment_check" or call.command[:2] == [NN_GDOCS, "--account"], call


def test_the_output_says_what_was_written_and_what_failed(world) -> None:
    for doc_id in (A, B, C):
        world.edit(doc_id)
    world.header_check = lambda ids: reply(2, written=[{"doc": "x", "doc_id": B}], reasons=[f"Not read: NN Page ({A}): HTTP 500."])
    world.link = lambda doc_id: reply(changed=True, link_state="linked") if doc_id == B else reply(2, reasons=["Google failed."])
    (report,) = world.run_ok(3 * MINUTE)
    header, *others = report["results"]
    links = [result for result in others if result["check"] == "link_doc_names"]
    assert (header["exit_code"], header["written"], header["failed"]) == (2, [B], [A]) and A in "\n".join(header["reasons"]), report
    assert [(link["exit_code"], link["written"], link["failed"]) for link in links] == [(0, [B], []), (2, [], [C])], report
    assert "Google failed." in "\n".join(links[1]["reasons"])


def test_the_output_says_in_which_docs_the_comment_check_closed_a_thread_and_its_errors(world) -> None:
    error = {"doc_id": B, "doc_title": "NN Some page", "comment_id": "comment.1", "error": "HTTP 500."}
    answers = {A: swept(closed=1, candidates=1), B: swept(closed=1, candidates=2, errors=[error]), C: swept(candidates=1)}
    world.sweep = answers.get
    for doc_id in (A, B, C):
        world.edit(doc_id)
    (report,) = world.run_ok(3 * MINUTE)
    results = [result for result in report["results"] if result["check"] == "comment_thread_sweep"]
    assert [(result["exit_code"], result["written"], result["failed"]) for result in results] == [(0, [A], []), (2, [B], [B]), (0, [], [])], report
    assert "HTTP 500." in "\n".join(results[1]["reasons"]) and results[0]["reasons"] == results[2]["reasons"] == [], report


# What the real comment check gets from nn-gdocs: two docs, each with a comment on text that is gone, answered by an agent.
FAKE_NN_GDOCS = """
import json, sys
arguments = sys.argv[1:]
if "list-folder" in arguments:
    kind = "application/vnd.google-apps.document"
    files = [{"id": i, "name": f"NN Page {i}", "mimeType": kind, "folder": "", "modifiedTime": "2026-12-26T11:00:00.000Z"} for i in DOC_IDS]
    print(json.dumps({"output_state": "ok", "files": files}))
else:
    doc_id = arguments[arguments.index("read") + 1]
    post = {"content": "Why?", "createTime": "2026-12-26T10:00:00Z", "updateTime": "2026-12-26T10:00:00Z", "author": {"user": "1", "displayName": "The user"}}
    answer = {"content": "Moved.", "createTime": "2026-12-26T11:00:00Z", "updateTime": "2026-12-26T11:00:00Z", "author": {"user": "2", "displayName": "Agent"}}
    comment = {"commentId": "c1", "status": "OPEN", "plainTextQuote": "old words", "text_gone": True, "headPost": post, "replies": [answer | {"postId": "p1"}]}
    lists = {name: [] for name in ("links", "suggestions", "code_blocks", "suggestion_threads", "threads_awaiting_agent")}
    page = {"title": f"NN Page {doc_id}", "text": "Owner: x\\n", "header_before_first_hr": "", "tab_id": "t.0", "tabs": [{"tab_id": "t.0", "title": "Tab 1"}]}
    print(json.dumps({"output_state": "ok", "comments": [comment], **lists, **page}))
"""
# The comment check runs the program named python beside nn-gdocs to close a thread. This one fails for one doc.
FAKE_PYTHON = """
import sys
if FAILS_FOR in sys.argv:
    sys.exit("Google said no.")
print("{}")
"""


def test_the_real_comment_check_understands_the_watcher_and_the_watcher_understands_it(world, tmp_path) -> None:
    home, programs = tmp_path / "home", tmp_path / "programs"
    config = home / ".config/nedsnodes/comment-thread-sweep.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"folder_id": "Folder", "manifesto_doc_id": "Manifesto", "human_user_ids": ["1"], "agent_user_ids": {"2": "Agent"}}))
    programs.mkdir()
    for name, program in (("nn-gdocs", f"DOC_IDS = {[A, B]}{FAKE_NN_GDOCS}"), ("python", f"FAILS_FOR = {B!r}{FAKE_PYTHON}")):
        (programs / name).write_text(f"#!{sys.executable}\n{program}")
        (programs / name).chmod(0o755)
    environment = {"HOME": str(home), "NN_GDOCS_BIN": str(programs / "nn-gdocs"), "PATH": "/usr/bin:/bin"}

    def run_the_real_one(_doc_id: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(world.calls[-1].command, env=environment, capture_output=True, text=True, timeout=60, check=False)

    world.sweep = run_the_real_one
    world.edit(A)
    world.edit(B)
    world.now += QUIET
    (report,) = world.run_ok(timedelta(), "--once")
    closed, failed = (result for result in report["results"] if result["check"] == "comment_thread_sweep")
    assert (closed["exit_code"], closed["written"], closed["failed"], closed["reasons"]) == (0, [A], [], []), report
    assert (failed["exit_code"], failed["written"], failed["failed"]) == (2, [], [B]) and "Google said no." in "\n".join(failed["reasons"]), report


@pytest.mark.parametrize(("options", "interval"), [([], 10), (["--interval_s", "3"], 3)])
def test_it_sleeps_for_the_interval_between_two_rounds(world, options, interval) -> None:
    world.sleeps.clear()
    world.run_ok(MINUTE, *options)
    assert set(world.sleeps) == {interval} and len(world.since()) == len(world.sleeps)


def test_once_is_one_round(world) -> None:
    world.edit(A)
    world.now += QUIET
    world.sleeps.clear()
    assert len(world.run_ok(HOUR, "--once")) == 1
    assert world.sleeps == [] and len(world.since()) == 1 and world.linked() == [A]


@pytest.mark.parametrize("what", ["list_changes", "link"])
def test_once_exits_0_also_when_something_failed(world, what) -> None:
    world.edit(A)
    world.now += QUIET
    setattr(world, what, lambda *_args: reply(2))
    world.run_ok(HOUR, "--once")


def test_wrong_usage_exits_2_with_nothing_on_stdout(world) -> None:
    world.capsys.readouterr()
    try:
        exit_code = world.cli("--once", "--nothing")
    except SystemExit as stopped:
        exit_code = stopped.code
    assert exit_code == 2 and world.capsys.readouterr().out == "" and world.calls == []


def test_the_defaults_for_the_state_file_and_nn_gdocs(tmp_path) -> None:
    # In a process of its own, because a path in the home folder may be fixed at import.
    program = """
import json, sys
from datetime import UTC, datetime
from types import SimpleNamespace
from nn.tools.gdocs_tools.doc_change_watcher.doc_change_watcher__cli import run_doc_change_watcher_cli
def run_command(command, *, timeout_s):
    print(json.dumps(command))
    return SimpleNamespace(returncode=0, stdout=json.dumps({"output_state": "ok", "changes": [], "next_token": "1"}), stderr="")
sys.exit(run_doc_change_watcher_cli(["--once"], run_command=run_command, now=lambda: datetime.now(UTC), sleep=print, send_message=print))
"""
    environment = {"HOME": str(tmp_path), "NN_GDOCS_BIN": NN_GDOCS, "PATH": "/usr/bin:/bin"}
    done = subprocess.run([sys.executable, "-c", program], env=environment, capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [NN_GDOCS, "--account", "claude", "list-changes"]
    assert (tmp_path / ".local/state/nn-agents/doc_change_watcher/state.json").is_file()


# Which docs are due, and when they are ready.


@pytest.mark.parametrize(("quiet_for", "is_ready"), [(QUIET - SECOND, False), (QUIET, True)])
def test_a_doc_is_ready_when_it_has_been_quiet_for_2_minutes(world, quiet_for, is_ready) -> None:
    world.edit(A)
    world.now += quiet_for
    world.run_ok(timedelta(), "--once")
    assert bool(world.checks()) == bool(world.linked()) == is_ready


def test_a_doc_that_keeps_changing_waits_until_it_is_quiet(world) -> None:
    world.every(90 * SECOND, 5, lambda: world.edit(A))
    last_edit = world.now + 4 * 90 * SECOND
    world.run_ok(20 * MINUTE)
    (check,) = world.checks()
    assert is_soon(check.at - last_edit - QUIET)


def test_a_newer_time_from_probe_doc_counts_when_list_changes_lags_behind(world) -> None:
    world.edit(A, listed=world.now)
    newer = world.now + 100 * SECOND
    world.after(100 * SECOND, lambda: setattr(world.docs[A], "modified", newer))
    world.run_ok(20 * MINUTE)
    (check,) = world.checks()
    assert is_soon(check.at - newer - QUIET)
    # The time that probe-doc gave is the one that is saved, so the late news of the same change isn't a new one.
    world.docs[A].listed = None
    world.feed.append(A)
    world.run_ok(20 * MINUTE)
    assert len(world.checks()) == 1


def test_a_change_that_is_listed_again_or_changed_only_the_title_starts_no_check(world) -> None:
    world.edit(A)
    world.run_ok(5 * MINUTE)
    world.docs[A].title = "NN New title"
    world.feed.append(A)
    world.run_ok(20 * MINUTE)
    assert len(world.checks()) == 1


NOT_DUE = {
    "sheet": {"mime_type": "application/vnd.google-apps.spreadsheet"},
    "trashed": {"trashed": True},
    "test_doc": {"title": "NN Test — a page"},
    "trial_doc": {"title": "trial_page"},
}


@pytest.mark.parametrize("why", [*NOT_DUE, "removed"])
def test_other_files_get_no_check(world, why) -> None:
    world.edit(A, **NOT_DUE.get(why, {}))
    if why == "removed":
        del world.docs[A]
    world.edit(B, title="NN Testing — a page")
    world.edit(C, title="tools__trial_page")
    world.run_ok(20 * MINUTE)
    assert [call.docs for call in world.checks()] == [[B, C]] and world.linked() == [B, C]


@pytest.mark.parametrize("why", ["trashed", "test_doc"])
def test_a_due_doc_that_goes_to_the_trash_or_gets_such_a_title_is_no_longer_due(world, why) -> None:
    """A new title alone may leave the doc's modified_time as it was."""

    def change() -> None:
        modified = world.docs[A].modified
        world.edit(A, **NOT_DUE[why])
        world.docs[A].modified = modified

    world.edit(A)
    world.edit(B)
    world.after(MINUTE, change)
    world.run_ok(20 * MINUTE)
    assert [call.docs for call in world.checks()] == [[B]] and world.linked() == [B]


def test_a_due_doc_that_probe_doc_does_not_find_is_no_longer_due(world) -> None:
    world.edit(A)
    world.edit(B)
    world.after(MINUTE, lambda: world.docs.pop(A))
    world.run_ok(20 * MINUTE)
    assert [call.docs for call in world.checks()] == [[B]]
    probes = [call.at for call in world.calls if call.name == "probe-doc" and call.docs == [A]]
    assert len([at for at in probes if at >= START + MINUTE]) <= 1
    assert world.messages == []


def test_docs_that_changed_first_come_first_in_one_call_of_the_header_check(world) -> None:
    for doc_id in (C, A, B):
        world.edit(doc_id)
        world.now += SECOND
    world.feed.reverse()
    world.now += QUIET
    world.run_ok(timedelta(), "--once")
    assert [call.docs for call in world.checks()] == [[C, A, B]]
    # The comment check comes right after link_doc_names for the same doc.
    after_the_header = [(call.name, call.docs[0]) for call in world.calls if call.name in ("link_doc_names", "comment_check")]
    assert after_the_header == [(name, doc_id) for doc_id in (C, A, B) for name in ("link_doc_names", "comment_check")]


def test_a_run_takes_the_20_ready_docs_that_changed_first_and_the_next_run_the_others(world) -> None:
    many = [f"IdMany{number:02}_0123456789-abcdefg" for number in range(25)]
    for doc_id in many:
        world.edit(doc_id)
        world.now += timedelta(milliseconds=10)
    world.header_check = lambda ids: reply(written=[{"doc": "NN Some page", "doc_id": doc_id} for doc_id in ids], reasons=[])
    world.run_ok(10 * MINUTE)
    first, second = world.checks()
    assert (first.docs, second.docs) == (many[:20], many[20:]) and is_soon(second.at - first.at - MINUTE)
    assert world.linked() == many and world.messages == []


def test_the_checks_run_at_most_once_a_minute(world) -> None:
    world.edit(A)
    world.after(15 * SECOND, lambda: world.edit(B))
    world.run_ok(20 * MINUTE)
    first, second = world.checks()
    assert (first.docs, second.docs) == ([A], [B]) and is_soon(second.at - first.at - MINUTE)


@pytest.mark.parametrize("moment", CHECKS)
def test_a_doc_that_changes_during_its_checks_is_checked_again(world, moment) -> None:
    usual, changes = getattr(world, moment), []

    def check_while_someone_types(argument) -> SimpleNamespace:
        if not changes:
            world.now += SECOND
            world.edit(A)
            changes.append(world.now)
        return usual(argument)

    setattr(world, moment, check_while_someone_types)
    world.edit(A)
    world.run_ok(20 * MINUTE)
    _, second = world.checks()
    assert is_soon(second.at - changes[0] - QUIET) and world.linked() == [A, A]


def test_a_doc_that_a_check_wrote_in_is_checked_once_more(world) -> None:
    writes = []

    def write_once(ids: list[str]) -> SimpleNamespace:
        written = [] if writes else [{"doc": "NN Some page", "doc_id": A}]
        if written:
            world.now += SECOND
            world.edit(A)
            writes.append(world.now)
        return reply(output_state="done", written=written, reasons=[])

    world.header_check = write_once
    world.edit(A)
    world.run_ok(HOUR)
    assert len(world.checks()) == 2 and world.messages == []


# Failures and conflicts.


def raw(exit_code: int, stdout: str) -> Callable[..., SimpleNamespace]:
    return lambda *_args: SimpleNamespace(returncode=exit_code, stdout=stdout, stderr="")


FAILURES = {
    "exit_2": lambda *_args: reply(2),
    "not_json": raw(0, "Traceback"),
    "too_long": times_out,
}


@pytest.mark.parametrize("failure", FAILURES)
@pytest.mark.parametrize("check", CHECKS)
def test_a_failed_check_is_tried_again_10_minutes_later_and_three_times_at_most(world, check, failure) -> None:
    setattr(world, check, FAILURES[failure])
    world.edit(A)
    reports = world.run_ok(3 * HOUR)
    first, second, third = world.checks()
    assert is_soon(second.at - first.at - 10 * MINUTE) and is_soon(third.at - second.at - 10 * MINUTE)
    runs = CHECKS.index(check)
    assert world.linked() == [A] * 3 * (runs >= 1) and world.commented() == [A] * 3 * (runs >= 2)
    for report in reports:
        assert len(report["results"]) == runs + 1, report
        failed = report["results"][runs]
        assert failed["failed"] == [A] and failed["reasons"], report
        assert (failed["exit_code"] is None) == (failure == "too_long"), report
    world.edit(A)
    world.run_ok(3 * HOUR)
    assert len(world.checks()) == 6


def test_a_change_starts_the_count_of_failures_anew(world) -> None:
    world.link = lambda _doc_id: reply(2)
    world.edit(A)
    world.after(15 * MINUTE, lambda: world.edit(A))
    world.run_in_parts(3 * HOUR, 5 * MINUTE)
    assert len([check for check in world.checks() if check.at < START + 15 * MINUTE]) == 2
    assert len(world.checks()) == 5


def test_only_the_docs_whose_ids_the_header_checks_reasons_hold_have_failed(world) -> None:
    world.edit(A, title="NN Plan")
    world.edit(B, title="NN Plan Old")
    world.header_check = lambda ids: reply(2, written=[], reasons=[f"Not read: NN Plan Old ({B}): HTTP 500. The next run tries again."])
    world.run_ok(3 * MINUTE)
    assert [call.docs for call in world.checks()] == [[A, B]] and world.linked() == [A]
    world.header_check = World.header_check
    world.run_ok(20 * MINUTE)
    assert [call.docs for call in world.checks()] == [[A, B], [B]] and world.linked() == [A, B]


def probes(world: World, doc_id: str) -> list[datetime]:
    return [call.at for call in world.calls if call.name == "probe-doc" and call.docs == [doc_id]]


def test_an_error_of_probe_doc_is_a_failure_of_that_doc_and_the_others_go_on(world) -> None:
    world.probe = lambda doc_id: reply(2) if doc_id == A else None
    world.edit(A)
    world.edit(B)
    world.after(HOUR, lambda: world.edit(C))
    world.run_ok(3 * HOUR)
    first, second, third = probes(world, A)
    assert is_soon(second - first - 10 * MINUTE) and is_soon(third - second - 10 * MINUTE)
    with_b, with_c = world.checks()
    assert (with_b.docs, with_c.docs) == ([B], [C]) and world.linked() == [B, C]
    assert with_b.at == first and is_soon(with_b.at - START - QUIET) and is_soon(with_c.at - START - HOUR - QUIET)
    assert world.messages == []  # Google isn't out of reach
    world.edit(A)
    world.run_ok(3 * HOUR)
    assert len(probes(world, A)) == 6


def test_when_the_reasons_hold_no_id_of_the_call_all_its_docs_have_failed(world) -> None:
    world.edit(A)
    world.edit(B)
    world.header_check = lambda ids: reply(2, written=[], reasons=["The config is damaged."])
    world.run_ok(20 * MINUTE)
    assert [call.docs for call in world.checks()] == [[A, B], [A, B]] and world.linked() == []


@pytest.mark.parametrize("check", CHECKS)
def test_exit_1_is_no_failure(world, check) -> None:
    answers = {"header_check": {"written": []}, "link": {"link_state": "left_alone"}, "sweep": {"output_state": "not_found"}}
    setattr(world, check, lambda *_args: reply(1, **answers[check]))
    world.edit(A)
    (report,) = world.run_ok(HOUR)
    assert len(world.checks()) == 1 and world.linked() == world.commented() == [A] and all(result["failed"] == [] for result in report["results"]), report


def test_a_doc_with_a_conflict_stays_due_and_has_not_failed(world) -> None:
    world.link = lambda doc_id: reply(1, output_state="conflict") if doc_id == A and len(world.checks()) < 5 else World.link(doc_id)
    world.edit(A)
    world.edit(B)
    reports = world.run_ok(HOUR)
    assert [call.docs for call in world.checks()] == [[A, B], *[[A]] * 4]
    assert world.commented() == [B, A]  # not on A until the conflict is over
    assert all(result["failed"] == [] for report in reports for result in report["results"])


# Google out of reach.

OUTAGES = {
    "exit_2": lambda: reply(2),
    "not_found": lambda: reply(1, output_state="not_found"),
}


@pytest.mark.parametrize("outage", OUTAGES)
def test_no_change_is_missed_while_google_is_out_of_reach(world, outage) -> None:
    token = str(len(world.feed))
    world.edit(A)
    world.list_changes = OUTAGES[outage]
    result = world.run(30 * MINUTE)
    assert result.exit_code == 0 and result.stderr and result.reports == [] and world.checks() == []
    assert set(world.since()) == {token} and len(world.since()) == 180
    world.list_changes = World.list_changes
    world.edit(B)
    world.run_ok(20 * MINUTE)
    assert sorted(doc_id for call in world.checks() for doc_id in call.docs) == [A, B] and world.messages == []


@pytest.mark.parametrize("outage", ["exit_2", "not_found"])
def test_an_hour_out_of_reach_gives_one_message_in_24_hours(world, outage) -> None:
    world.list_changes = OUTAGES[outage]
    world.run_ok(30 * HOUR, "--interval_s", "60")
    first, second = (at for at, _, _ in world.messages)
    assert HOUR <= first - START <= HOUR + 2 * MINUTE
    assert timedelta(hours=24) <= second - first <= timedelta(hours=24, minutes=2)


def test_a_message_that_cannot_be_delivered_goes_to_stderr_and_is_not_sent_again(world) -> None:
    world.list_changes = OUTAGES["exit_2"]
    world.message_error = RuntimeError("no such agent")
    result = world.run(10 * HOUR, "--interval_s", "60")
    assert result.exit_code == 0 and "no such agent" in result.stderr and len(world.messages) == 1


# Stopping, the state file, and errors.


@pytest.mark.parametrize("moment", CHECKS)
def test_docs_whose_check_was_stopped_stay_due(world, moment) -> None:
    setattr(world, moment, stops)
    world.edit(A)
    world.run_ok(HOUR)
    assert len(world.checks()) == 1 and world.now < START + HOUR
    setattr(world, moment, getattr(World, moment))
    world.now += MINUTE
    world.run_ok(20 * MINUTE)
    assert len(world.checks()) == 2 and world.linked()[-1] == world.commented()[-1] == A


def test_a_change_made_while_the_watcher_was_stopped_is_not_missed(world) -> None:
    world.edit(A)
    world.now += 5 * HOUR
    world.run_ok(MINUTE)
    assert world.linked() == [A]


def error_of(result: Result) -> str:
    assert result.exit_code == 2 and result.reports[-1]["output_state"] == "error", result
    reasons = result.reports[-1]["reasons"]
    assert reasons and all(reason in result.stderr for reason in reasons), result
    return "\n".join(reasons)


@pytest.mark.parametrize("options", [[], ["--dry-run"]], ids=["real", "dry_run"])
def test_a_state_file_that_cannot_be_used_is_an_error_and_stays_as_it_is(world, options) -> None:
    world.state.write_text("{ not JSON")
    world.edit(A)
    world.now += QUIET
    assert str(world.state) in error_of(world.run(5 * MINUTE, *options))
    assert world.state.read_text() == "{ not JSON" and world.checks() == [] and world.linked() == []


def test_a_state_file_that_cannot_be_written_is_an_error(world) -> None:
    folder = world.state.parent
    world.after(MINUTE, lambda: (world.state.chmod(0o444), folder.chmod(0o555)))
    world.after(MINUTE, lambda: world.edit(A))
    try:
        result = world.run(HOUR)
    finally:
        folder.chmod(0o755)
    assert str(world.state) in error_of(result)


def test_an_error_that_it_does_not_know_ends_it_with_exit_2(world) -> None:
    def breaks() -> None:
        raise ZeroDivisionError("something odd")

    world.after(MINUTE, breaks)
    error_of(world.run(HOUR))


def test_a_second_watcher_on_the_same_state_file_stops_at_once(world) -> None:
    second: list[Result] = []

    def start_a_second_one() -> None:
        calls = len(world.calls)
        exit_code = world.cli()
        captured = world.capsys.readouterr()
        second.append(Result(exit_code, [json.loads(line) for line in captured.out.splitlines()], captured.err))
        assert len(world.calls) == calls

    world.edit(A)
    world.after(MINUTE, start_a_second_one)
    world.run_ok(5 * MINUTE)
    assert second[0].exit_code == 2 and second[0].stderr.strip(), second
    assert world.linked() == [A]  # the first one went on


# --dry-run.


def written_by(report: dict, check: str) -> list[str]:
    return [doc_id for result in report["results"] if result["check"] == check for doc_id in result["written"]]


@pytest.fixture
def run_dry(world):
    """Run one round with --dry-run, and check that it wrote, saved and sent nothing. Gives the exit code and the one object that it printed."""

    def run(exit_code: int = 0) -> dict:
        state, messages, calls = world.state.read_bytes(), list(world.messages), len(world.calls)
        world.sleeps.clear()
        result = world.run(HOUR, "--dry-run")
        (report,) = result.reports
        assert result.exit_code == exit_code and report["output_state"] == ("error" if exit_code else "ok"), result
        assert world.state.read_bytes() == state and world.messages == messages and world.sleeps == []
        made = world.calls[calls:]
        assert [call.name for call in made].count("list-changes") == 1
        assert all(call.is_dry for call in made if call.name in ("header_check", "link_doc_names", "comment_check")), made
        return report

    return run


@pytest.mark.parametrize(("by_header", "by_link", "by_sweep"), [([], [], []), ([A], [B], []), ([], [], [B])], ids=["nothing", "header_and_link", "comments"])
def test_a_dry_run_says_what_would_be_written_and_writes_nothing(world, run_dry, by_header, by_link, by_sweep) -> None:
    world.header_check = lambda ids: reply(output_state="done", written=[{"doc": "x", "doc_id": doc_id} for doc_id in by_header], reasons=[])
    world.link = lambda doc_id: reply(changed=doc_id in by_link, link_state="linked" if doc_id in by_link else "nothing_to_link")
    world.sweep = lambda doc_id: swept(candidates=int(doc_id in by_sweep))
    world.edit(A)
    world.edit(B)
    world.now += QUIET
    for _ in range(2):
        report = run_dry()
        assert report["dry_run"] is True and report["changed"] is bool(by_header or by_link or by_sweep), report
        written = [written_by(report, check) for check in ("doc_header_sweep", "link_doc_names", "comment_thread_sweep")]
        assert written == [by_header, by_link, by_sweep], report
    world.calls.clear()
    world.run_ok(timedelta(), "--once")  # the docs are still due
    assert [(call.docs, call.is_dry) for call in world.checks()] == [([A, B], False)] and world.linked() == [A, B]


def test_a_dry_run_without_a_ready_doc_prints_one_object_too(world, run_dry) -> None:
    world.edit(A)
    report = run_dry()
    assert (report["dry_run"], report["changed"], report["docs"], report["results"]) == (True, False, [], []) and world.checks() == []


@pytest.mark.parametrize("outage", OUTAGES)
def test_a_dry_run_is_an_error_when_list_changes_fails_and_sends_no_message(world, run_dry, outage) -> None:
    world.edit(A)
    world.list_changes = OUTAGES[outage]
    world.run_ok(50 * MINUTE)
    world.now += 20 * MINUTE
    report = run_dry(exit_code=2)
    assert report["reasons"] and world.checks() == [], report
    world.run_ok(MINUTE)
    assert len(world.messages) == 1  # the watcher itself still sends it


def test_a_dry_run_works_beside_a_running_watcher(world) -> None:
    world.edit(A)
    reports = []

    def look() -> None:
        world.capsys.readouterr()
        assert world.cli("--dry-run") == 0
        reports.extend(json.loads(line) for line in world.capsys.readouterr().out.splitlines())

    world.after(MINUTE, look)
    world.run_ok(5 * MINUTE)
    (report,) = reports
    assert report["dry_run"] is True
    assert [call.docs for call in world.checks()] == [[A]]  # the watcher went on
