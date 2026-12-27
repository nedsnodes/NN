"""Tests of main_test_failure_alert, written from section 8 of test_systems__contract. GitHub and the sender are fakes."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from nn.test_systems.main_test_failure_alert.main_test_failure_alert import main

MANAGER, AUTHOR = "test_systems_manager", "zoo_coder"
GOING = None


class World:
    """GitHub's runs on main, by number, and the agents who can't get a message. Each start keeps its place in state_file."""

    def __init__(self, state_file: Path, capsys):
        self.state_file, self.capsys = state_file, capsys
        self.runs: dict[int, str | None] = {}
        self.branches: dict[int, str | None] = {}
        self.unreachable = False
        self.silent_commits: set[int] = set()
        self.lost: set[int] = set()
        self.deaf: set[str] = set()
        self.sender_fails: Exception | None = None
        self.messages: list[tuple[str, str]] = []

    def fetch(self, path: str):
        if self.unreachable:
            raise OSError("zoo: no answer")
        if path.startswith("/commits/"):
            number = int(path.split("/")[2], 16)
            if number in self.silent_commits:
                raise OSError("zoo: no answer")
            branch = self.branches.get(number, f"{AUTHOR}/task_{number}")
            pull = {"number": 900 + number, "title": f"Zoo change {number}", "head": {"ref": branch}, "merged_at": "2026-12-26T00:00:00Z"}
            return [{**pull, "merge_commit_sha": sha(number), "base": {"ref": "main"}, "state": "closed"}] if branch else []
        assert "ci.yml" in path, path
        return {"total_count": len(self.runs), "workflow_runs": [self._run(number) for number in sorted(self.runs, reverse=True)][:100]}

    def _run(self, number: int) -> dict:
        conclusion, title = self.runs[number], f"Zoo change {number}"
        return {
            "id": 70000 + number,
            "run_number": number,
            "run_attempt": 1,
            "event": "push",
            "head_branch": "main",
            "head_sha": sha(number),
            "display_title": title,
            "head_commit": {"id": sha(number), "message": f"{title}\n\nMore."},
            "status": "completed" if conclusion else "in_progress",
            "conclusion": conclusion,
            "html_url": url(number),
        }

    def send(self, command, **kwargs):
        """One command for all recipients, as send_named_agent_message takes it. Its stdout says who has the message."""
        assert "nn.agent_systems.named_agents.send_named_agent_message" in command
        names = command[command.index("--to") + 1].split(",")
        if self.sender_fails:
            raise self.sender_fails
        lost = any(url(number) in kwargs["input"] for number in self.lost)
        refused = {name: "zoo: not running" for name in names if lost or name in self.deaf}
        sent = [name for name in names if name not in refused]
        self.messages += [(name, kwargs["input"]) for name in sent]
        answer = {"output_state": "not_sent" if refused else "sent", "sent": sent, "refused": refused, "unknown": {}}
        return subprocess.CompletedProcess(command, 1 if refused else 0, json.dumps(answer), "")

    def start(self, *arguments: str) -> dict:
        exit_code = main(list(arguments), self.state_file, self.fetch, self.send)
        captured = self.capsys.readouterr()
        out = json.loads(captured.out)
        assert exit_code == (2 if out["output_state"] == "error" else 0), out
        assert "Traceback" not in captured.err
        return out

    def state(self) -> str:
        """What one more start would find and do, without doing it."""
        return self.start("--dry-run")["output_state"]

    def blamed(self) -> list[int]:
        """The runs that the messages were about, one for each message to test_systems_manager."""
        texts = [text for name, text in self.messages if name == MANAGER]
        return [next(number for number in self.runs if url(number) in text) for text in texts]


def sha(number: int) -> str:
    return f"{number:040x}"


def url(number: int) -> str:
    return f"https://github.com/nedsnodes/NN/actions/runs/{70000 + number}"


@pytest.fixture
def world(tmp_path, capsys) -> World:
    """main's tests have passed in run 10, and the first start has seen that."""
    world = World(tmp_path / "state.json", capsys)
    world.runs = {9: "success", 10: "success"}
    assert world.start()["output_state"] == "nothing_new"
    return world


# Which run is reported.


def test_the_first_start_reports_nothing_that_has_ended(tmp_path, capsys):
    world = World(tmp_path / "state.json", capsys)
    world.runs = {1: "success", 2: "failure", 3: "success", 4: "failure"}
    assert world.start()["output_state"] == "nothing_new"
    assert world.start()["output_state"] == "nothing_new"
    assert world.messages == []


def test_a_run_still_going_at_the_first_start_is_reported_when_it_fails(tmp_path, capsys):
    world = World(tmp_path / "state.json", capsys)
    world.runs = {1: "success", 2: GOING, 3: "success"}
    assert world.start()["output_state"] == "nothing_new"
    world.runs[2] = "failure"
    assert world.start()["output_state"] == "main_broken"
    assert world.blamed() == [2]


def test_when_main_already_fails_at_the_first_start_a_pass_must_come_before_a_report(tmp_path, capsys):
    world = World(tmp_path / "state.json", capsys)
    world.runs = {1: "success", 2: "failure", 3: "cancelled"}
    world.start()
    world.runs[4] = "failure"
    assert world.start()["output_state"] == "nothing_new"
    world.runs |= {5: "success", 6: "failure"}
    assert world.start()["run_url"] == url(6)
    assert world.blamed() == [6]


@pytest.mark.parametrize("conclusion", ["failure", "timed_out", "startup_failure"])
def test_a_break_is_reported_once_to_the_author_and_the_manager(world, conclusion):
    world.runs[11] = conclusion
    out = world.start()
    assert (out["output_state"], out["run_url"], out["branch"]) == ("main_broken", url(11), f"{AUTHOR}/task_11")
    assert sorted(out["sent_to"]) == sorted([MANAGER, AUTHOR]) == sorted(name for name, _ in world.messages)
    assert not out.get("warnings")
    assert all("Zoo change 11" in text and url(11) in text for _, text in world.messages)
    assert world.start()["output_state"] == "nothing_new"
    assert len(world.messages) == 2


def test_later_failures_are_reported_only_after_a_pass(world):
    for number, conclusion, blamed in [
        (11, "failure", [11]),
        (12, "failure", [11]),
        (13, "cancelled", [11]),
        (14, "timed_out", [11]),
        (15, "success", [11]),
        (16, "cancelled", [11]),
        (17, "failure", [11, 17]),
    ]:
        world.runs[number] = conclusion
        assert world.start()["output_state"] == ("main_broken" if number in blamed else "nothing_new"), number
        assert world.blamed() == blamed, number


def test_several_runs_that_ended_since_the_last_start_blame_the_oldest_failure(world):
    world.runs |= {11: "success", 12: "cancelled", 13: "failure", 14: "failure"}
    assert world.start()["run_url"] == url(13)
    assert world.start()["output_state"] == "nothing_new"
    assert world.blamed() == [13]


def test_a_newer_run_waits_for_an_older_one_that_is_still_going(world):
    world.runs |= {11: GOING, 12: "failure"}
    assert world.start()["output_state"] == "nothing_new"
    assert world.messages == []
    world.runs[11] = "failure"
    assert world.start()["run_url"] == url(11)
    assert world.start()["output_state"] == "nothing_new"
    assert world.blamed() == [11]


def test_the_newer_run_is_blamed_when_the_older_one_passes_in_the_end(world):
    world.runs |= {11: GOING, 12: "failure"}
    world.start()
    world.runs[11] = "success"
    assert world.start()["run_url"] == url(12)
    assert world.blamed() == [12]


def test_a_break_before_a_run_that_is_still_going_is_reported_at_once(world):
    world.runs |= {11: "failure", 12: GOING}
    assert world.start()["run_url"] == url(11)
    world.runs[12] = "success"
    assert world.start()["output_state"] == "nothing_new"
    assert world.blamed() == [11]


@pytest.mark.parametrize("conclusion", ["cancelled", "skipped", "neutral", "action_required", "stale"])
def test_only_success_counts_as_a_pass_and_the_rest_changes_nothing(world, conclusion):
    world.runs[11] = conclusion
    assert world.start()["output_state"] == "nothing_new"
    world.runs |= {12: "failure", 13: conclusion, 14: "failure"}
    assert world.start()["run_url"] == url(12)
    world.runs |= {15: "success", 16: "failure"}
    assert world.start()["run_url"] == url(16)
    assert world.blamed() == [12, 16]


def test_two_breaks_in_one_start_are_both_reported_and_the_output_has_the_last(world):
    world.runs |= {11: "failure", 12: "success", 13: "failure", 14: "success"}
    world.branches[13] = f"{MANAGER}/zoo"
    assert world.start("--dry-run")["run_url"] == url(11)
    out = world.start()
    assert (out["output_state"], out["run_url"], out["branch"], out["sent_to"]) == ("main_broken", url(13), f"{MANAGER}/zoo", [MANAGER])
    assert world.blamed() == [11, 13]
    assert world.start()["output_state"] == "nothing_new"


@pytest.mark.parametrize(("problem", "state"), [("lost", "error"), ("silent_commits", "unreachable")])
def test_a_second_break_that_cannot_be_reported_yet_does_not_repeat_the_first(world, problem, state):
    world.runs |= {11: "failure", 12: "success", 13: "failure"}
    setattr(world, problem, {13})
    assert world.start()["output_state"] == state
    assert world.blamed() == [11]
    setattr(world, problem, set())
    assert world.start()["run_url"] == url(13)
    assert world.blamed() == [11, 13]


# Who gets the message.


@pytest.mark.parametrize("branch", [None, "zoo_without_a_name"], ids=["no pull request", "no agent in the branch"])
def test_without_an_author_only_the_manager_gets_it(world, branch):
    world.runs[11], world.branches[11] = "failure", branch
    out = world.start()
    assert (out["output_state"], out["sent_to"]) == ("main_broken", [MANAGER])
    assert [name for name, _ in world.messages] == [MANAGER]


@pytest.mark.parametrize(("deaf", "reached"), [(AUTHOR, MANAGER), (MANAGER, AUTHOR)])
def test_one_message_that_is_not_sent_gives_a_warning_and_is_not_tried_again(world, deaf, reached):
    world.runs[11], world.deaf = "failure", {deaf}
    out = world.start()
    assert (out["output_state"], out["sent_to"]) == ("main_broken", [reached])
    assert deaf in str(out["warnings"])
    world.deaf = set()
    assert world.start()["output_state"] == "nothing_new"
    assert [name for name, _ in world.messages] == [reached]


def test_a_break_by_the_manager_itself_gives_it_one_message(world):
    world.runs[11], world.branches[11] = "failure", f"{MANAGER}/zoo"
    assert world.start()["sent_to"] == [MANAGER]
    assert [name for name, _ in world.messages] == [MANAGER]


@pytest.mark.parametrize("problem", [OSError("zoo"), subprocess.TimeoutExpired("zoo", 1)], ids=["can't start", "too slow"])
def test_a_sender_that_fails_is_an_error_and_the_next_start_tries_again(world, problem):
    world.runs[11], world.sender_fails = "failure", problem
    assert world.start()["output_state"] == "error"
    world.sender_fails = None
    assert world.start()["run_url"] == url(11)


def test_when_nobody_has_the_message_the_next_start_tries_again(world):
    world.runs |= {11: "failure", 12: "failure"}
    world.deaf = {MANAGER, AUTHOR}
    for _ in range(2):
        assert world.start()["output_state"] == "error"
    world.deaf = set()
    assert world.start()["run_url"] == url(11)
    assert world.start()["output_state"] == "nothing_new"
    assert world.blamed() == [11]


# GitHub doesn't answer.


def test_the_sixth_time_in_a_row_without_an_answer_is_an_error(world):
    world.unreachable = True
    assert [world.start()["output_state"] for _ in range(6)] == ["unreachable"] * 5 + ["error"]


def test_an_answer_starts_the_count_again_and_no_failure_is_lost(world):
    world.unreachable = True
    assert [world.start()["output_state"] for _ in range(5)] == ["unreachable"] * 5
    world.unreachable, world.runs[11] = False, "failure"
    assert world.start()["run_url"] == url(11)
    world.unreachable = True
    assert [world.start()["output_state"] for _ in range(5)] == ["unreachable"] * 5


def test_no_answer_about_the_pull_request_is_unreachable_and_the_report_comes_later(world):
    world.runs[11], world.silent_commits = "failure", {11}
    assert [world.start()["output_state"] for _ in range(6)] == ["unreachable"] * 5 + ["error"]
    assert world.messages == []
    world.silent_commits = set()
    assert world.start()["run_url"] == url(11)
    assert world.blamed() == [11]


def test_an_answer_that_makes_no_sense_is_an_error_and_loses_no_failure(world):
    world.runs[11] = "failure"
    good, world.fetch = world.fetch, lambda path: {"zoo": 1}
    assert world.start()["output_state"] == "error"
    world.fetch = good
    assert world.start()["run_url"] == url(11)


# --dry-run.


def test_a_dry_run_sends_and_saves_nothing(world):
    world.runs[11] = "failure"
    before = world.state_file.read_bytes()
    assert [world.state(), world.state()] == ["main_broken"] * 2
    world.unreachable = True
    world.state()
    assert world.state_file.read_bytes() == before and world.messages == []


def test_a_first_dry_run_makes_no_state_file(tmp_path, capsys):
    world = World(tmp_path / "state.json", capsys)
    world.runs = {1: "failure"}
    assert world.state() == "nothing_new"
    assert list(tmp_path.iterdir()) == []


# The message, and the command line.


def test_the_message_has_a_command_for_the_failed_tests_and_one_that_takes_the_change_back(world):
    world.runs[11] = "failure"
    world.start()
    text = world.messages[0][1]
    assert re.search(r"gh run view\b.*\b70011\b", text)
    assert re.search(rf"git revert\b.*\b{sha(11)}\b|gh pr revert\b.*\b911\b", text)


@pytest.mark.parametrize(("argument", "exit_code"), [("--zoo", 2), ("--help", 0)])
def test_a_bad_argument_and_help(world, argument, exit_code):
    with pytest.raises(SystemExit) as stopped:
        world.start(argument)
    assert stopped.value.code == exit_code
