"""claude_limit_alert: section 12 of the contract."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nn.design_to_main.code_review.claude_limit_alert.claude_limit_alert import AlertPaths, main
from nn.design_to_main.code_review.pull_request_mini_agent_review.tests.review_tool_test_helpers__common import ClaudeError, World
from nn.design_to_main.code_review.tests.code_review_test_helpers__common import HEAD, NUMBER, REPO, run_command

# Two real messages of headless claude
WEEKLY = "You've hit your weekly limit · resets Jan 2, 2027, 3am (America/Los_Angeles)"
FIVE_HOURS = "You've hit your 5-hour limit · resets 7am (America/Los_Angeles)"
REVIEWED = "a review with a verdict"
FAILED = "a review that failed for another reason"


class Setting:
    """The review tool's log, the state file and the messages."""

    def __init__(self, folder: Path, capsys) -> None:
        self.capsys, self.review_log, self.state_file = capsys, folder / "logs" / "review.jsonl", folder / "state" / "alert.json"
        self.sent: list[tuple[str, str]] = []  # who got a message, and its text
        self.is_reachable = True
        self.minute = 0

    def log(self, *reviews: str) -> list[dict]:
        """Adds a line for each, about a PR of its own: REVIEWED, FAILED, or the limit that claude reported. Returns the lines."""
        lines = []
        self.review_log.parent.mkdir(exist_ok=True)
        with self.review_log.open("a") as file:
            for review in reviews:
                self.minute += 1
                line = {"time": f"2026-12-28T10:{self.minute:02}:00+00:00", "repo": REPO, "number": NUMBER + self.minute, "head_sha": HEAD}
                line["verdict"] = "approve" if review == REVIEWED else None
                lines.append(line if review in (REVIEWED, FAILED) else line | {"usage_limit": review})
                file.write(json.dumps(lines[-1]) + "\n")
        return lines

    def send(self, command: list[str], **options) -> subprocess.CompletedProcess[str]:
        """Stands in for the send_named_agent_message command."""
        assert any("send_named_agent_message" in part for part in command) and "--from" in command
        to = command[command.index("--to") + 1]
        if not self.is_reachable:
            return subprocess.CompletedProcess(command, 1, json.dumps({"output_state": "not_sent", "sent": [], "refused": {to: "It is stopped."}}), "")
        self.sent.append((to, options.get("input") or command[-1]))
        return subprocess.CompletedProcess(command, 0, json.dumps({"output_state": "sent", "sent": [to]}), "")

    def run(self, *argv: str) -> tuple[int, dict, list[tuple[str, str]]]:
        """Runs the command, and returns its exit code, its result and the messages of this run."""
        before = len(self.sent)
        code, result = run_command(main, list(argv), self.capsys, paths=AlertPaths(review_log=self.review_log, state_file=self.state_file), run=self.send)
        assert result["dry_run"] is ("--dry-run" in argv)
        return code, result, self.sent[before:]

    def assert_nothing_new(self, *argv: str) -> None:
        code, result, messages = self.run(*argv)
        assert (code, result["output_state"], result["changed"], messages) == (0, "nothing_new", False, [])

    def assert_reports(self, *first_lines: dict) -> None:
        """One message for each limit, given as the first log line that has it."""
        code, result, messages = self.run()
        assert (code, result["output_state"], result["changed"]) == (0, "sent", True)
        assert sorted((sent["to"], sent["usage_limit"]) for sent in result["sent"]) == sorted(
            ("agent_systems_manager", line["usage_limit"]) for line in first_lines
        )
        assert [to for to, _ in messages] == ["agent_systems_manager"] * len(first_lines)
        for line in first_lines:
            (message,) = [message for _, message in messages if line["usage_limit"] in message]
            link = f"https://github.com/{line['repo']}/pull/{line['number']}"
            assert all(part in message for part in (line["time"], link, "nn-leader", "tells the user"))


@pytest.fixture
def setting(tmp_path, capsys) -> Setting:
    return Setting(tmp_path, capsys)


def test_a_limit_that_stops_the_real_review_tool_is_reported_once(setting, tmp_path, capsys):
    (tmp_path / "world").mkdir()
    world = World(tmp_path / "world", capsys)
    world.claude = ClaudeError(WEEKLY)
    world.run()
    setting.review_log = world.log
    setting.assert_reports(world.logged()[0])
    world.run()
    setting.assert_nothing_new()


def test_each_text_since_the_last_verdict_is_reported_with_its_first_time_and_pull_request(setting):
    lines = setting.log(FIVE_HOURS, REVIEWED, WEEKLY, WEEKLY, FAILED, FIVE_HOURS)
    setting.assert_reports(lines[2], lines[5])
    setting.log(FAILED, WEEKLY)
    setting.assert_nothing_new()


def test_a_limit_that_is_over_is_not_reported(setting):
    setting.log(WEEKLY, REVIEWED, FAILED)
    setting.assert_nothing_new()


def test_the_same_text_is_reported_again_after_a_verdict(setting):
    (first,) = setting.log(FIVE_HOURS)
    setting.assert_reports(first)
    _, again = setting.log(REVIEWED, FIVE_HOURS)  # both before the next run, which so never sees that the limit was over
    setting.assert_reports(again)
    setting.assert_nothing_new()


def test_a_message_that_cannot_be_sent_is_tried_again(setting):
    (line,) = setting.log(WEEKLY)
    setting.is_reachable = False
    code, result, _ = setting.run()
    assert (code, result["output_state"], result["changed"], result["sent"]) == (2, "error", False, [])
    setting.is_reachable = True
    setting.assert_reports(line)


def test_a_dry_run_sends_and_saves_nothing(setting):
    (line,) = setting.log(WEEKLY)
    code, result, messages = setting.run("--dry-run")
    assert (code, result["output_state"], result["changed"], messages) == (0, "planned", True, [])
    assert not setting.state_file.exists()
    setting.assert_reports(line)


def test_a_missing_log_is_an_error(setting):
    code, result, messages = setting.run()
    assert (code, result["output_state"], result["changed"], messages) == (2, "error", False, [])
