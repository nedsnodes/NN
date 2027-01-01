"""late_agy_finding_alert: section 10 of the contract. The real tools write the two logs that it reads, with fakes for agy, GitHub and the launcher."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from nn.design_to_main.code_review.late_agy_finding_alert.late_agy_finding_alert import AlertPaths, main
from nn.design_to_main.code_review.pull_request_needed_reviews.pull_request_needed_reviews import run_pull_request_needed_reviews_cli
from nn.design_to_main.code_review.pull_request_review.pull_request_review import REVIEWERS, review_pull_request
from nn.design_to_main.code_review.tests.code_review_test_helpers__common import (
    HEAD,
    NUMBER,
    OTHER_SHA,
    REPO,
    FakeGitHub,
    FakeReviewers,
    Raw,
    answer,
    finding,
    let_companies_read,
    make_codex_environ,
    once_agy_is_not_spared,
    read_fake_codex_version,
    run_command,
)

IMPORTANT = finding("important", "docs/a.md", 41, "The wrong day.")
BLOCKING = finding("blocking", "src/b.py", 52, "It deletes the log.")
MINOR = finding("minor", "src/c.py", 63, "A long name.")

WHAT_TO_DO = [
    "still open",
    "fix or decline",
    "newer commit",
    "push nothing",
    "do harm",
    "follow-up",
    "agent_tasks__list",
    "skip",
    "run_reviews",
    "is merged",
    "new pull request",
    "let it finish before you push",
]
AGENTS = ["some_agent", "first_agent", "second_agent", "agent_systems_manager", "code_review_system_manager"]


class Setting:
    """The two logs, the state file, the list of agents and the messages that they get."""

    def __init__(self, tmp_path: Path, capsys) -> None:
        self.capsys, self.environ = capsys, make_codex_environ(tmp_path)
        self.not_awaited_log, self.review_log = tmp_path / "logs" / "not_awaited.jsonl", tmp_path / "logs" / "review.jsonl"
        self.state_file, self.agents_file = tmp_path / "state" / "alert.json", tmp_path / "nn-agents.json"
        self.agents_file.write_text(json.dumps({"agents": {agent: {} for agent in AGENTS}}))
        self.sent: list[tuple[str, str]] = []  # who got a message, and its text
        self.unreachable: set[str] = set()
        self.installation_settings = let_companies_read(tmp_path / "installation_settings.json", {REPO: ["openai", "google"]})

    def answer_without_agy(self, head: str = HEAD, branch: str = "some_agent/a-task") -> None:
        """pull_request_needed_reviews answers while agy still reviews."""

        def approve(argv, **_):
            return subprocess.CompletedProcess(argv, 0, json.dumps({"output_state": "approve", "changed": True}), "")

        def start(argv, **_):
            return SimpleNamespace(poll=lambda: None, wait=lambda timeout=None: 0)

        fakes = {"build_gh": lambda _: FakeGitHub(head=head, branch=branch), "run": approve, "start": start, "not_awaited_log": self.not_awaited_log}
        fakes |= {"now": once_agy_is_not_spared, "installation_settings": self.installation_settings}
        assert run_command(run_pull_request_needed_reviews_cli, [str(NUMBER)], self.capsys, **fakes)[1]["not_awaited"] == ["agy"]

    def review(self, given: dict | Raw, head: str = HEAD, family: str = "gemini") -> None:
        """agy, or codex with family gpt, reviews the head and gives this answer."""
        reviewers = [next(reviewer for reviewer in REVIEWERS if reviewer.family == family)]
        fakes = {"gh": FakeGitHub(head=head), "runner": FakeReviewers(**{family: given}), "environ": self.environ, "log_path": self.review_log}
        review_pull_request(REPO, NUMBER, reviewers=reviewers, timeout_s=60, read_codex_version=read_fake_codex_version, **fakes)

    def send(self, command: list[str], **options) -> subprocess.CompletedProcess[str]:
        """Stands in for the send_named_agent_message command."""
        assert any("send_named_agent_message" in part for part in command) and "--from" in command
        to = command[command.index("--to") + 1]
        if to in self.unreachable:
            return subprocess.CompletedProcess(command, 1, json.dumps({"output_state": "not_sent", "sent": [], "refused": {to: "It is stopped."}}), "")
        self.sent.append((to, options.get("input") or command[-1]))
        return subprocess.CompletedProcess(command, 0, json.dumps({"output_state": "sent", "sent": [to]}), "")

    def run(self, *argv: str, later: timedelta = timedelta()) -> tuple[int, dict, list[tuple[str, str]]]:
        """Runs the command, and returns its exit code, its result and the messages of this run."""
        before = len(self.sent)
        paths = AlertPaths(not_awaited_log=self.not_awaited_log, review_log=self.review_log, state_file=self.state_file, agents_file=self.agents_file)
        code, result = run_command(main, list(argv), self.capsys, paths=paths, run=self.send, clock=lambda: datetime.now(UTC) + later)
        assert result["dry_run"] is ("--dry-run" in argv)
        return code, result, self.sent[before:]

    def assert_nothing_new(self, *argv: str, **options) -> None:
        code, result, messages = self.run(*argv, **options)
        assert (code, result["output_state"], result["changed"], messages) == (0, "nothing_new", False, [])

    def assert_sends(self, *recipients: str, **options) -> None:
        code, result, messages = self.run(**options)
        assert (code, result["output_state"], result["changed"]) == (0, "sent", True)
        assert sorted(to for to, _ in messages) == sorted(recipients)
        assert sorted((sent["to"], sent["number"]) for sent in result["sent"]) == [(to, NUMBER) for to in sorted(recipients)]


@pytest.fixture
def setting(tmp_path, capsys) -> Setting:
    return Setting(tmp_path, capsys)


@pytest.mark.parametrize("said", ["approve", "request_changes"])
def test_the_author_gets_one_message_with_the_serious_findings(setting, said):
    setting.answer_without_agy()
    setting.review(answer(said, IMPORTANT, MINOR, BLOCKING))
    setting.assert_sends("some_agent")
    ((_, text),) = setting.sent
    assert f"https://github.com/{REPO}/pull/{NUMBER}" in text and HEAD[:7] in text and "some_agent/a-task" in text
    said = " ".join(text.lower().split())
    assert all(words in said for words in WHAT_TO_DO), text
    # once for a PR whose newer commit is approved, and once for an author who declines everything
    assert said.count("push nothing") >= 2 and "empty commit" not in said, text
    for found in (IMPORTANT, BLOCKING):
        assert all(str(found[name]) in text for name in ("severity", "file", "line", "summary"))
    assert MINOR["summary"] not in text and MINOR["file"] not in text
    setting.assert_nothing_new()


@pytest.mark.parametrize(
    ("branch", "recipient"),
    [
        ("fix-the-date", "code_review_system_manager"),
        ("not_an_agent/fix-the-date", "code_review_system_manager"),
        ("nn-leader/fix-the-date", "agent_systems_manager"),
    ],
)
def test_a_branch_whose_author_cannot_be_messaged_goes_to_a_manager(setting, branch, recipient):
    setting.answer_without_agy(branch=branch)
    setting.review(answer("request_changes", IMPORTANT))
    setting.assert_sends(recipient)
    assert branch in setting.sent[0][1]


@pytest.mark.parametrize("given", [answer(), answer("request_changes", MINOR)], ids=["approve", "only a minor finding"])
def test_an_answer_without_a_serious_finding_is_done_without_a_message(setting, given):
    setting.answer_without_agy()
    setting.review(given)
    setting.assert_nothing_new("--dry-run")
    setting.assert_nothing_new()
    setting.review(answer("request_changes", IMPORTANT))
    setting.assert_nothing_new()


def test_the_first_answer_counts_even_if_a_later_one_on_the_same_commit_approves(setting):
    setting.answer_without_agy()
    setting.review(answer("request_changes", IMPORTANT))
    setting.review(answer())
    assert len(setting.review_log.read_text().splitlines()) == 2
    setting.assert_sends("some_agent")
    assert IMPORTANT["summary"] in setting.sent[0][1]
    setting.assert_nothing_new()


def test_a_later_answer_with_a_serious_finding_does_not_count(setting):
    setting.answer_without_agy()
    setting.review(answer())
    setting.review(answer("request_changes", IMPORTANT))
    assert len(setting.review_log.read_text().splitlines()) == 2
    setting.assert_nothing_new()


def test_a_commit_waits_for_agys_own_answer_about_it(setting):
    setting.answer_without_agy()
    setting.assert_nothing_new()
    setting.review(answer("request_changes", IMPORTANT), family="gpt")
    setting.review(answer("request_changes", IMPORTANT), head=OTHER_SHA)
    setting.review(Raw("No answer."))
    setting.assert_nothing_new()
    setting.review(answer("request_changes", IMPORTANT))
    setting.assert_sends("some_agent")


def test_a_review_that_was_awaited_is_not_reported(setting):
    setting.review(answer("request_changes", IMPORTANT))
    setting.assert_nothing_new()


@pytest.mark.parametrize(("hours", "is_sent"), [(23, True), (25, False)])
def test_a_commit_is_looked_for_until_it_is_24_hours_old(setting, hours, is_sent):
    setting.answer_without_agy()
    setting.review(answer("request_changes", IMPORTANT))
    if is_sent:
        setting.assert_sends("some_agent", later=timedelta(hours=hours))
    else:
        setting.assert_nothing_new(later=timedelta(hours=hours))


def test_a_commit_that_is_in_the_log_twice_gets_one_message(setting):
    for _ in range(2):
        setting.answer_without_agy()
    setting.review(answer("request_changes", IMPORTANT))
    setting.assert_sends("some_agent")


def test_when_a_message_cannot_be_sent_the_others_are_and_the_next_run_tries_it_again(setting):
    for head, branch in ((HEAD, "first_agent/a-task"), (OTHER_SHA, "second_agent/a-task")):
        setting.answer_without_agy(head, branch)
        setting.review(answer("request_changes", IMPORTANT), head)
    setting.unreachable = {"first_agent"}
    code, result, messages = setting.run()
    assert (code, result["output_state"], result["changed"], [to for to, _ in messages]) == (2, "error", True, ["second_agent"])
    assert [(sent["to"], sent["number"]) for sent in result["sent"]] == [("second_agent", NUMBER)]
    code, result, messages = setting.run()
    assert (code, result["output_state"], result["changed"], result["sent"], messages) == (2, "error", False, [], [])
    setting.unreachable = set()
    setting.assert_sends("first_agent")
    setting.assert_nothing_new()


def test_a_dry_run_sends_and_saves_nothing(setting):
    setting.answer_without_agy()
    setting.assert_nothing_new("--dry-run")
    setting.review(answer("request_changes", IMPORTANT))
    code, result, messages = setting.run("--dry-run")
    assert (code, result["output_state"], result["changed"], messages) == (0, "planned", True, [])
    assert not setting.state_file.exists()
    setting.assert_sends("some_agent")


def test_missing_logs_and_a_missing_state_file_count_as_empty(setting):
    setting.assert_nothing_new()
