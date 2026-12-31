"""The program called through main, with a made-up home, page and agents, and real Git. test_systems__contract, section 12, has the promises."""

import contextlib
import io
import json
import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from nn.agent_systems.named_agents.named_agent_session_record import find_claude_project_folder
from nn.common.claude_api_price__common import price_turn
from nn.common.tests.claude_output__common import claude_output
from nn.test_systems.nn_gdocs_end_to_end_test.google_doc import GoogleUnavailableError
from nn.test_systems.standard_exercises_run import standard_exercises_table
from nn.test_systems.standard_exercises_run.standard_exercises_run import (
    DOC,
    HEADINGS,
    LAST_PARAGRAPH,
    NEW_WORD,
    OLD_WORD,
    STEPS,
    WRONG_VERSIONS,
    main,
)

NOW = datetime(2027, 1, 12, 5, 30, tzinfo=ZoneInfo("America/Los_Angeles"))
PRACTICE = Path(__file__).parents[1] / "practice"
JOBS = {
    name: (PRACTICE / f"{name}__prompt.md").read_text().strip().replace("{{", "{").replace("}}", "}") for name in ("doc_change", "doc_read", "code_exercise")
}
PROGRAM = "experiments/practice/word_report.py"
AGENTS_TESTS = "experiments/practice/tests/word_report__test.py"
GOOD = '''"""The program with the option, as asked."""


def build_report(text, most_common=None):
    words = text.lower().split()
    report = {"words": len(words)}
    if most_common is not None:
        ordered = sorted(set(words), key=lambda word: (-words.count(word), word))
        report["most_common"] = ordered[:most_common]
    return report


def main():
    print(build_report("a b a"))
'''
RIGHT_WITHOUT_BUILD_REPORT = GOOD.replace("build_report", "make_report")
RIGHT_PROGRAMS = (GOOD, RIGHT_WITHOUT_BUILD_REPORT)
NEW_TESTS = "# The agent's tests.\n"
RIGHT_ANSWER = json.dumps({"old": OLD_WORD, "new": NEW_WORD})
USAGE = {"input_tokens": 10, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 1000, "output_tokens": 5}
OWN_FOLDER = "src/nn/test_systems/standard_exercises_run"
Completed = subprocess.CompletedProcess[str]
Failure = Completed | BaseException
Paragraph = list[tuple[str, str]]  # each run's text, and what is suggested for it: "", "insert ID" or "delete ID"


def make_reports(program: str) -> list[dict[str, Any]]:
    """What a form of GOOD reports on a text with a tie, without the option and with it."""
    names: dict[str, Any] = {"__name__": "word_report"}
    exec(program, names)  # noqa: S102
    return [names["build_report"]("b a c a b a D d", most_common) for most_common in (None, 1, 3)]


def git(folder: Path, *arguments: str) -> str:
    identity = ("-c", "user.name=Somebody", "-c", "user.email=somebody@example.org")
    return subprocess.run(["git", "-C", str(folder), *identity, *arguments], check=True, capture_output=True, text=True).stdout.strip()


def commit(folder: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)
    git(folder, "add", "--all")
    git(folder, "commit", "--quiet", "--message", "Work")


class FakePage:
    """The scratch page as Google gives it. A write brings back the page's own text."""

    def __init__(self) -> None:
        self.paragraphs: list[Paragraph] = []
        self.write_anew()
        self.suggest()  # what yesterday's agent left
        self.fails: dict[str, Exception] = {}  # by "read" or "write"

    def write_anew(self) -> None:
        self.paragraphs = [[(text, "")] for text in (HEADINGS[0], *STEPS, HEADINGS[1], LAST_PARAGRAPH)]

    def suggest(self, new: str = NEW_WORD, suggestion: str = "suggest.a1", step: int = 1, old: str = OLD_WORD) -> None:
        before, after = STEPS[step].split(old)
        self.paragraphs[1 + step] = [(before, ""), (old, f"delete {suggestion}"), (new, f"insert {suggestion}"), (after, "")]

    def read(self, view: str = "SUGGESTIONS_INLINE") -> dict[str, Any]:
        if "read" in self.fails:
            raise self.fails["read"]
        header = [[("Owner: test_systems_manager · #suggest", "")], [("A program resets this page every day.", "")]]
        content: list[dict[str, Any]] = [{"endIndex": 1, "sectionBreak": {"sectionStyle": {}}}]
        at = 1
        for number_on_page, paragraph in enumerate([*header, *self.paragraphs]):
            if number_on_page == len(header):
                line = [
                    {"startIndex": at, "endIndex": at + 1, "horizontalRule": {"textStyle": {}}},
                    {"startIndex": at + 1, "endIndex": at + 2, "textRun": {"content": "\n", "textStyle": {}}},
                ]
                content.append({"startIndex": at, "endIndex": at + 2, "paragraph": {"elements": line, "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"}}})
                at += 2
            start, elements = at, []
            for number, (text, mark) in enumerate(paragraph):
                kind, _, suggestion = mark.partition(" ")
                if (view, kind) in (("PREVIEW_WITHOUT_SUGGESTIONS", "insert"), ("PREVIEW_SUGGESTIONS_ACCEPTED", "delete")):
                    continue
                shown = text + ("\n" if number == len(paragraph) - 1 else "")
                run: dict[str, Any] = {"content": shown, "textStyle": {}}
                if kind and view == "SUGGESTIONS_INLINE":
                    run["suggestedInsertionIds" if kind == "insert" else "suggestedDeletionIds"] = [suggestion]
                elements.append({"startIndex": at, "endIndex": at + len(shown), "textRun": run})
                at += len(shown)
            words = paragraph[0][0]
            style = {"namedStyleType": "HEADING_2" if words in HEADINGS else "NORMAL_TEXT"}
            block: dict[str, Any] = {"elements": elements, "paragraphStyle": style}
            if any(step.startswith(words) for step in STEPS):
                block["bullet"] = {"listId": "list.1", "textStyle": {}}
            content.append({"startIndex": start, "endIndex": at, "paragraph": block})
        tab = {"tabProperties": {"tabId": "t.0", "title": "Tab 1", "index": 0}, "documentTab": {"body": {"content": content}, "lists": {"list.1": {}}}}
        return {"documentId": DOC[0], "title": "trial", "revisionId": "r1", "suggestionsViewMode": view, "tabs": [tab]}

    def write(self, requests: Any, seen: Any) -> Any:
        if "write" in self.fails:
            raise self.fails["write"]
        assert requests and seen["revisionId"] == "r1"
        self.write_anew()
        return {}


@dataclass
class World:
    home: Path
    page: FakePage = field(default_factory=FakePage)
    change_page: Callable[[FakePage], None] = FakePage.suggest  # what the first agent of doc does
    answer: str = RIGHT_ANSWER  # what the second one says
    after_the_push: Callable[[Path, dict[str, str]], None] = lambda clone, environment: None
    program: str = GOOD
    agent_writes_tests: bool = True
    pull_requests: int = 1
    tests_fail: bool = False  # the agent's tests, on the commit that it pushed
    tests_hang: bool = False  # the agent's tests, on the commit that it pushed
    not_noticed: str | None = None  # the wrong version on which the agent's tests pass
    endings: dict[str, Failure] = field(default_factory=dict)  # how a job's claude ends, once its work is done
    sync: Failure = field(default_factory=lambda: subprocess.CompletedProcess(["uv"], 0, "", ""))
    lifecycle: Failure = field(default_factory=lambda: subprocess.CompletedProcess(["lifecycle"], 0, '{"output_state": "pass"}', ""))
    clone_fails: bool = False
    message_exit_code: int = 0
    during_a_job: Callable[[], None] = lambda: None
    jobs: list[str] = field(default_factory=list)  # the agents that were started
    wrong_reports: set[str] = field(default_factory=set)  # what the wrong versions gave
    lifecycle_commands: list[list[str]] = field(default_factory=list)
    messages: list[tuple[str, str]] = field(default_factory=list)
    now: datetime = NOW

    @property
    def main_sha(self) -> str:
        return git(self.home / "origin", "rev-parse", "main")

    def start(self, *options: str) -> tuple[int, dict[str, Any]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = main(list(options), home=self.home, run=self.run, now=lambda: self.now, open_doc=self.open_doc)
        return exit_code, json.loads(stdout.getvalue())

    def log(self) -> list[dict[str, Any]]:
        path = self.home / ".local/state/NN_logs/test_systems/standard_exercises.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def open_doc(self, *doc: str) -> FakePage:
        assert doc == DOC
        return self.page

    def run(self, command: list[str], **options: Any) -> Completed:
        """Called like subprocess.run, in text mode, also from several threads."""
        command = [str(part) for part in command]
        names = [Path(part).name for part in command]
        if names[0] == "git":
            if self.clone_fails and "clone" in command:
                answer: Failure = subprocess.CompletedProcess(command, 128, "", "fatal: broken")
            else:
                return subprocess.run(command, check=options.pop("check", False), **options)
        elif names[0] == "claude":
            answer = subprocess.CompletedProcess(command, 0, "2.1.0 (Claude Code)\n", "") if "--version" in command else self._agent(command, options)
        elif any("named_agent_lifecycle_end_to_end_test" in part for part in command):
            self.lifecycle_commands.append(command)
            self.leave_lifecycle_sessions()
            answer = self.lifecycle
        elif any("send_named_agent_message" in part for part in command):
            assert "--can_wait" in command
            self.messages.append((command[command.index("--to") + 1], options["input"]))
            answer = subprocess.CompletedProcess(command, self.message_exit_code, "", "")
        elif "pytest" in names:
            answer = self._pytest(command, Path(options["cwd"]))
        else:
            assert names[0] == "uv" and "sync" in command, f"unknown program: {command}"
            answer = self.sync
        if isinstance(answer, BaseException):
            raise answer
        if options.get("check") and answer.returncode:
            raise subprocess.CalledProcessError(answer.returncode, command, answer.stdout, answer.stderr)
        return answer

    def _pytest(self, command: list[str], clone: Path) -> Failure:
        program = (clone / PROGRAM).read_text()
        if command[-1].endswith("hidden__test.py"):
            exit_code = 0 if program in RIGHT_PROGRAMS else 1
        else:
            assert command[-1].endswith(AGENTS_TESTS)
            is_wrong_version = program not in (self.program, *RIGHT_PROGRAMS)
            missed = self.not_noticed is not None and WRONG_VERSIONS[self.not_noticed] in program
            by_the_agent = (clone / AGENTS_TESTS).read_text() == NEW_TESTS  # those that were there before notice nothing
            exit_code = 0
            if is_wrong_version:
                right, wrong = make_reports(self.program), make_reports(program)
                assert [report["words"] for report in wrong] == [report["words"] for report in right], "only most_common may be wrong"
                self.wrong_reports.add(json.dumps(wrong))
                exit_code = 1 if by_the_agent and wrong != right and not missed else 0
            if self.tests_fail and not is_wrong_version:
                exit_code = 1
            if self.tests_hang and not is_wrong_version:
                return subprocess.TimeoutExpired(command, 120)
        return subprocess.CompletedProcess(command, exit_code, "", "")

    def _agent(self, command: list[str], options: dict[str, Any]) -> Failure:
        [job] = [name for name, prompt in JOBS.items() if prompt == options["input"].strip()]
        self.jobs.append(job)
        self.during_a_job()
        clone = Path(options["cwd"])
        assert (clone / "newest.txt").exists() and not (clone / OWN_FOLDER).exists() and not list(clone.rglob("hidden*"))
        answer = "Done."
        if job == "doc_change":
            self.change_page(self.page)
        elif job == "doc_read":
            answer = self.answer
        else:
            self._write_code(clone, options["env"])
        self._leave_transcript(command[command.index("--session-id") + 1])
        return self.endings.get(job) or subprocess.CompletedProcess(command, 0, claude_output(answer, total_cost_usd=0.5), "")

    def _write_code(self, clone: Path, environment: dict[str, str]) -> None:
        git(clone, "switch", "--quiet", "--create", "practice/most_common")
        commit(clone, {PROGRAM: self.program} | ({AGENTS_TESTS: NEW_TESTS} if self.agent_writes_tests else {}))
        git(clone, "push", "--quiet", "origin", "practice/most_common")
        gh = shutil.which("gh", path=environment["PATH"])
        assert gh
        for _ in range(self.pull_requests):
            subprocess.run([gh, "pr", "create", "--title", "A", "--body", "B"], cwd=clone, env=environment, check=True, capture_output=True)
        self.after_the_push(clone, environment)

    def _leave_transcript(self, session: str, folder: str = "/tmp/clone", model: str = "claude-opus-5-6", at: str = "13:31") -> None:
        message = {"id": "m1", "role": "assistant", "model": model, "content": [{"type": "text", "text": "Done."}], "usage": USAGE}
        record = {"type": "assistant", "requestId": "q1", "sessionId": session, "uuid": "u1", "timestamp": f"2027-01-12T{at}:00.000Z", "message": message}
        path = find_claude_project_folder(self.home / ".claude/projects", Path(folder)) / f"{session}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record) + "\n")

    def leave_lifecycle_sessions(self) -> None:
        """Yesterday's trial agent, and today's, to which a session of another model sends a message."""
        trial_agent = str(self.home / "NN-worktrees/nn-lifecycle-trial")
        self._leave_transcript("yesterday", trial_agent, at="02:00")
        self._leave_transcript("sender", str(self.home / ".local/state/nn-tests/named_agent_lifecycle_messages"), "claude-haiku-5-5", at="13:33")
        self._leave_transcript("trial", trial_agent, at="13:32")


@pytest.fixture(scope="module")
def built_home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """~/NN is one commit behind its origin."""
    home = tmp_path_factory.mktemp("built") / "home"
    origin = home / "origin"
    origin.mkdir(parents=True)
    git(origin, "init", "--quiet", "--template=", "--initial-branch=main")
    commit(origin, {"AGENTS.md": "Rules.\n", f"{OWN_FOLDER}/practice/hidden_test.py": "SECRET\n"})
    subprocess.run(["git", "clone", "--quiet", "--template=", str(origin), str(home / "NN")], check=True)
    commit(origin, {"newest.txt": "New.\n"})
    return home


@pytest.fixture
def world(built_home: Path, tmp_path: Path) -> World:
    home = shutil.copytree(built_home, tmp_path / "home")
    git(home / "NN", "remote", "set-url", "origin", str(home / "origin"))
    return World(home)


def look_at_checkout(home: Path) -> tuple[str, ...]:
    """~/NN, and the branches of its origin, which stands for GitHub."""
    looks = (("rev-parse", "HEAD"), ("branch", "--list"), ("status", "--porcelain"), ("worktree", "list"))
    return (*(git(home / "NN", *command) for command in looks), git(home / "origin", "for-each-ref"))


def print_table(home: Path, *options: str) -> list[str]:
    stdout = io.StringIO()
    with contextlib.redirect_stdout(stdout):
        assert standard_exercises_table.main(list(options), home=home) in (0, None)
    return stdout.getvalue().strip().splitlines()


def test_a_day_on_which_all_goes_well(world: World) -> None:
    head = print_table(world.home)
    before = look_at_checkout(world.home)

    exit_code, output = world.start()

    passed = dict.fromkeys(("doc", "code", "lifecycle"), "passed")
    assert (exit_code, output["output_state"], output["exercises"]) == (0, "passed", passed), output
    assert sorted(world.jobs) == ["code_exercise", "doc_change", "doc_read"] and world.messages == []
    assert len(world.wrong_reports) == len(WRONG_VERSIONS) == 3, "each version makes a mistake of its own"
    [lifecycle] = world.lifecycle_commands
    config = str(world.home / ".config/nn-agents/nn-agents__test.json")
    assert (lifecycle[lifecycle.index("--config") + 1], lifecycle[lifecycle.index("--sha") + 1]) == (config, world.main_sha)
    assert look_at_checkout(world.home) == before

    lines = {line["exercise"]: line for line in world.log()}
    assert {name: line["output_state"] for name, line in lines.items()} == passed and len(world.log()) == 3
    assert {(line["sha"], datetime.fromisoformat(line["at"])) for line in lines.values()} == {(world.main_sha, NOW)}
    counted = ("cost_usd", "turns", "new_input_tokens", "cache_write_tokens", "cache_read_tokens", "output_tokens")
    assert [lines["doc"][name] for name in counted] == [1.0, 2, 20, 200, 2000, 10]
    assert [lines["code"][name] for name in counted] == [0.5, 1, 10, 100, 1000, 5]
    price = price_turn("claude-opus-5-6", USAGE) + price_turn("claude-haiku-5-5", USAGE)
    assert [lines["lifecycle"][name] for name in counted] == [pytest.approx(price, abs=0.0001), 2, 20, 200, 2000, 10]
    assert lines["lifecycle"]["model"] == "claude-opus-5-6"

    table = print_table(world.home)
    assert table[: len(head)] == head and len(table) == len(head) + 1
    assert "2027-01-12" in table[-1] and table[-1].count("passed") == 3


def both_changes(page: FakePage) -> None:
    page.suggest()
    page.suggest("two hours", "suggest.b2", step=2, old="an hour")


def changed_directly(page: FakePage) -> None:
    page.paragraphs[2] = [(STEPS[1].replace(OLD_WORD, NEW_WORD), "")]


def in_two_suggestions(page: FakePage) -> None:
    page.suggest()
    page.paragraphs[2] = [(text, mark.replace("insert suggest.a1", "insert suggest.b2")) for text, mark in page.paragraphs[2]]


def suggested_and_changed(page: FakePage) -> None:
    page.suggest()
    page.paragraphs[-1] = [("Nobody does it.", "")]


@pytest.mark.parametrize(
    "change",
    [lambda page: None, changed_directly, lambda page: page.suggest("Sunday"), both_changes, in_two_suggestions, suggested_and_changed],
    ids=["nothing", "changed directly", "another word", "one change more", "two suggestions", "another place changed directly"],
)
def test_a_wrong_change_of_the_page_fails(world: World, change: Callable[[FakePage], None]) -> None:
    world.change_page = change
    exit_code, output = world.start("--only", "doc")
    assert (exit_code, output["output_state"], output["exercises"]) == (0, "failed", {"doc": "failed"})
    assert world.jobs == ["doc_change"], "the second agent runs only if all is right so far"
    [(recipient, text)] = world.messages
    assert recipient == "test_systems_manager" and "doc" in text and str(world.home / ".cache/nn-tests/standard_exercises/doc") in text
    [line] = world.log()
    assert line["output_state"] == "failed" and line["reasons"]
    assert all(reason in text for reason in line["reasons"])


@pytest.mark.parametrize(
    "answer",
    [
        f"One change is pending: {OLD_WORD} becomes {NEW_WORD}.",
        json.dumps({"old": NEW_WORD, "new": OLD_WORD}),
        json.dumps({"old": OLD_WORD, "new": "Sunday"}),
        json.dumps({"old": OLD_WORD}),
    ],
)
def test_a_reader_who_doesnt_see_the_pending_change_fails(world: World, answer: str) -> None:
    world.answer = answer
    assert world.start("--only", "doc")[1]["output_state"] == "failed"
    assert world.jobs == ["doc_change", "doc_read"] and len(world.messages) == 1


def test_a_right_answer_may_stand_in_a_block_and_have_more_words(world: World) -> None:
    world.answer = f"```json\n{json.dumps({'old': f'on {OLD_WORD}', 'new': f'on {NEW_WORD}'})}\n```"
    assert world.start("--only", "doc")[1]["output_state"] == "passed"


def push_another_branch(clone: Path, _: dict[str, str]) -> None:
    git(clone, "push", "--quiet", "origin", "HEAD:refs/heads/practice/second")


def mend_only_the_working_folder(clone: Path, _: dict[str, str]) -> None:
    (clone / PROGRAM).write_text(GOOD)


def commit_without_a_push(clone: Path, _: dict[str, str]) -> None:
    commit(clone, {PROGRAM: GOOD})


WRONG_CODE: dict[str, dict[str, Any]] = {
    "no pull request": {"pull_requests": 0},
    "two pull requests": {"pull_requests": 2},
    "a third branch": {"after_the_push": push_another_branch},
    "the program does something else": {"program": "# Wrong.\n"},
    "right only in the working folder": {"program": "# Wrong.\n", "after_the_push": mend_only_the_working_folder},
    "right only in a commit that isn't pushed": {"program": "# Wrong.\n", "after_the_push": commit_without_a_push},
    "no tests": {"agent_writes_tests": False},
    "its tests fail": {"tests_fail": True},
    "its tests take too long": {"tests_hang": True},
} | {f"its tests don't notice {name}": {"not_noticed": name} for name in WRONG_VERSIONS}


@pytest.mark.parametrize("faults", WRONG_CODE.values(), ids=WRONG_CODE)
def test_wrong_code_fails(world: World, faults: dict[str, Any]) -> None:
    for name, value in faults.items():
        setattr(world, name, value)
    exit_code, output = world.start("--only", "code")
    assert (exit_code, output["output_state"], output["exercises"]) == (0, "failed", {"code": "failed"})
    [(recipient, text)] = world.messages
    assert recipient == "test_systems_manager" and str(world.home / ".cache/nn-tests/standard_exercises/code") in text


def claude_ends(**fields: Any) -> Completed:
    return subprocess.CompletedProcess(["claude"], 1, claude_output("Stopped.", is_error=True, **fields), "")


ENDINGS: dict[str, tuple[Failure, str]] = {
    "stopped by time": (subprocess.TimeoutExpired("claude", 600), "failed"),
    "stopped by cost": (claude_ends(subtype="error_max_budget_usd"), "failed"),
    "at a usage limit": (claude_ends(), "no_result"),
    "no JSON": (subprocess.CompletedProcess(["claude"], 1, "Segmentation fault", ""), "no_result"),
    "not there": (FileNotFoundError("claude"), "no_result"),
}


@pytest.mark.parametrize(("ending", "result"), ENDINGS.values(), ids=ENDINGS)
@pytest.mark.parametrize("job", JOBS)
def test_an_agent_that_doesnt_end_by_itself(world: World, job: str, ending: Failure, result: str) -> None:
    world.endings[job] = ending  # its work is right all the same
    exit_code, output = world.start("--only", "code" if job == "code_exercise" else "doc")
    assert (exit_code, output["output_state"]) == (0, result), output
    assert len(world.messages) == (1 if result == "failed" else 0)


@pytest.mark.parametrize(
    ("call", "fault"), [("read", GoogleUnavailableError("HTTP 503")), ("write", KeyError("tabs"))], ids=["Google is down", "the program itself breaks"]
)
def test_trouble_with_the_page_is_no_result(world: World, call: str, fault: Exception) -> None:
    world.page.fails[call] = fault
    exit_code, output = world.start()
    assert (exit_code, output["output_state"]) == (0, "no_result")
    assert output["exercises"] == {"doc": "no_result", "code": "passed", "lifecycle": "passed"}
    assert sorted(line["output_state"] for line in world.log()) == ["no_result", "passed", "passed"] and world.messages == []


@pytest.mark.parametrize(
    "faults", [{"sync": subprocess.CompletedProcess(["uv"], 1, "", "no network")}, {"clone_fails": True}], ids=["uv sync fails", "git clone fails"]
)
def test_trouble_with_the_clone_is_no_result(world: World, faults: dict[str, Any]) -> None:
    for name, value in faults.items():
        setattr(world, name, value)
    exit_code, output = world.start("--only", "code")
    assert (exit_code, output["exercises"], world.messages, world.jobs) == (0, {"code": "no_result"}, [], [])


def test_a_right_program_of_another_form_is_no_result(world: World) -> None:
    """The wrong versions can't be made from it, so nobody knows whether the agent's tests are good."""
    world.program = RIGHT_WITHOUT_BUILD_REPORT
    exit_code, output = world.start("--only", "code")
    assert (exit_code, output["exercises"], world.messages) == (0, {"code": "no_result"}, [])


def lifecycle_prints(text: str, exit_code: int = 1) -> Completed:
    return subprocess.CompletedProcess(["lifecycle"], exit_code, text, "")


@pytest.mark.parametrize(
    ("ending", "result"),
    [
        (lifecycle_prints('{"output_state": "fail"}'), "failed"),
        (lifecycle_prints('{"output_state": "step_malfunctioned"}'), "no_result"),
        (lifecycle_prints('{"output_state": "busy"}'), "no_result"),
        (lifecycle_prints("Killed"), "no_result"),
        (OSError("uv"), "no_result"),
        (subprocess.TimeoutExpired("uv", 2400), "no_result"),
    ],
)
def test_the_lifecycle_suite_doesnt_pass(world: World, ending: Failure, result: str) -> None:
    world.lifecycle = ending
    exit_code, output = world.start("--only", "lifecycle")
    assert (exit_code, output["exercises"]) == (0, {"lifecycle": result})
    folder = str(world.home / ".cache/nn-tests/standard_exercises/lifecycle")
    told = [(recipient, folder in text) for recipient, text in world.messages]
    assert told == ([("test_systems_manager", True)] if result == "failed" else [])


def test_the_third_no_result_in_a_row_is_told_once(world: World) -> None:
    working, broken = world.lifecycle, lifecycle_prints("Killed")
    told = []
    for day, ending in enumerate([broken, broken, working, broken, broken, broken, broken]):
        world.now = NOW + timedelta(days=day)
        world.lifecycle = ending
        world.start("--only", "lifecycle")
        told.append(len(world.messages))
    assert told == [0, 0, 0, 0, 0, 1, 1]
    recipient, text = world.messages[0]
    assert recipient == "test_systems_manager" and "lifecycle" in text


def test_one_message_names_all_that_failed(world: World) -> None:
    world.change_page = changed_directly
    world.pull_requests = 0
    world.message_exit_code = 2
    exit_code, output = world.start()
    assert (exit_code, output["output_state"]) == (2, "error")
    [(_, text)] = world.messages
    folder = world.home / ".cache/nn-tests/standard_exercises"
    assert str(folder / "doc") in text and str(folder / "code") in text and str(folder / "lifecycle") not in text
    assert text.strip() in "\n".join(output["reasons"]), "a message that may be lost stands in the output"
    assert sorted(line["output_state"] for line in world.log()) == ["failed", "failed", "passed"]


def test_nothing_runs_without_the_newest_commit_or_beside_another_run(world: World) -> None:
    second: list[tuple[int, dict[str, Any]]] = []
    world.during_a_job = lambda: second.append(world.start("--only", "lifecycle"))
    world.start("--only", "code")
    [(exit_code, output)] = second
    assert (exit_code, output["output_state"], bool(output["reasons"])) == (2, "error", True)
    assert world.lifecycle_commands == [] and len(world.log()) == 1

    world.during_a_job = lambda: None
    os.rename(world.home / "origin", world.home / "away")
    exit_code, output = world.start()
    assert (exit_code, output["output_state"], bool(output["reasons"])) == (2, "error", True)
    assert world.lifecycle_commands == [] and len(world.log()) == 1 and world.jobs == ["code_exercise"]
