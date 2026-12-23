from __future__ import annotations

import json
import subprocess
from collections import Counter
from typing import IO, Any

import pytest

from nn.agent_systems.named_agents import named_agent_resume_daemon_codex_reviews as codex
from nn.agent_systems.named_agents.named_agent_scratchpad_entries import split_scratchpad_entries

HEADER = "[2026-12-11 13:00 PST — agent_systems_manager → codex]"


def entry(body: str, header: str = HEADER) -> Any:
    return split_scratchpad_entries(f"{header} {body}")[0]


class FakeProcess:
    def __init__(self, stdout: IO[str], output: str | None, exit_code: int) -> None:
        self.stdout, self.output, self.exit_code = stdout, output, exit_code
        self.finished = False
        self.killed = False
        self.terminated = False
        self.ignores_term = False
        self.waits_after_kill = 0

    def finish(self) -> None:
        if self.output is not None:
            self.stdout.write(self.output)
        self.finished = True

    def poll(self) -> int | None:
        return self.exit_code if self.finished else None

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout: float | None = None) -> int:
        self.waits_after_kill += self.killed
        if self.ignores_term and not self.killed:
            raise subprocess.TimeoutExpired("sudo", timeout or 0)
        return -15


class Harness:
    """CodexReviews with fake process, post, alert and save; each answer is (output_state or raw text, exit code)."""

    def __init__(self, answers: list[tuple[Any, int]] | None = None, *, dry_run: bool = False) -> None:
        self.answers = list(answers or [])
        self.processes: list[FakeProcess] = []
        self.commands: list[list[str]] = []
        self.posts: list[tuple[str, str]] = []
        self.alerts: list[tuple[str, str]] = []
        self.events: list[dict[str, Any]] = []
        self.saves = 0
        self.queue: list[codex.CodexReviewRequest] = []
        self.timestamps: list[float] = []
        self.reviews = codex.CodexReviews(
            queue=self.queue,
            start_timestamps=self.timestamps,
            post=lambda to, text: self.posts.append((to, text)),
            alert=lambda title, msg: self.alerts.append((title, msg)),
            emit=self.events.append,
            save=self._save,
            dry_run=dry_run,
            spawn=self._spawn,
        )

    def _save(self) -> None:
        self.saves += 1

    def _spawn(self, command: list[str], stdout: IO[str], stderr: IO[str]) -> FakeProcess:
        self.commands.append(command)
        answer, exit_code = self.answers.pop(0)
        if isinstance(answer, str) and not answer.startswith("raw:"):
            output: str | None = json.dumps({"output_state": answer, "review_url": "https://github.com/x/pull/1#r", "reasons": [f"why {answer}"]})
        else:
            output = answer[4:] if isinstance(answer, str) else None
        process = FakeProcess(stdout, output, exit_code)
        self.processes.append(process)
        return process

    def run_one(self, now: float) -> None:
        """Start the due review at now, let it finish, and handle it at now + 60."""
        self.reviews.tick(now)
        self.processes[-1].finish()
        self.reviews.tick(now + 60)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("please review PR 151", [("nedsnodes/NN", 151)]),
        ("PR #151 and nn-gdocs PR 12", [("nedsnodes/NN", 151), ("nedsnodes/nn-gdocs", 12)]),
        ("see https://github.com/nedsnodes/NN/pull/151 (PR 151)", [("nedsnodes/NN", 151)]),
        ("nedsnodes/nn-gdocs#7 then NN PR 8", [("nedsnodes/nn-gdocs", 7), ("nedsnodes/NN", 8)]),
        ("PR 1, PR 2, PR 3, PR 4", [("nedsnodes/NN", 1), ("nedsnodes/NN", 2), ("nedsnodes/NN", 3)]),
        ("after 149 merges; issue #150; PR 0; someorg/NN#5; PRs; APR 3", []),
    ],
)
def test_only_pr_references_name_prs_and_the_repo_comes_from_the_allow_list(body, expected):
    assert codex.find_codex_review_pull_requests(entry(body)) == expected


def test_an_entry_to_codex_queues_each_pr_once_and_others_queue_nothing():
    harness = Harness()
    harness.reviews.queue_from_entries(
        [
            entry("review PR 151 and PR 151 again"),
            entry("PR 151", header="[2026-12-11 13:01 PST — nn-leader → codex, agy]"),
            entry("PR 9", header="[2026-12-11 13:02 PST — agy → agent_systems_manager]"),
            entry("PR 9", header="[2026-12-11 13:03 PST — codex-review → codex]"),
            entry("PR 9", header="[2026-12-11 13:04 PST — codex → codex]"),
            entry("PR 9", header="[2026-12-11 13:05 PST — named-agent-resume-daemon → codex]"),
            entry("PR 9", header="[2026-12-11 13:06 PST — agy-park → codex]"),
            entry("no number here", header="[2026-12-11 13:07 PST — agy → codex]"),
        ]
    )
    assert [(r.repo, r.number, r.requester, r.also_notify) for r in harness.queue] == [("nedsnodes/NN", 151, "agent_systems_manager", ["nn-leader"])]
    assert harness.saves == 1
    assert [e["kind"] for e in harness.events] == ["codex_review_queued", "codex_review_skipped"]


@pytest.mark.parametrize("state", sorted(codex.CODEX_REVIEW_FINAL_STATES))
def test_a_final_answer_is_posted_to_the_requester_and_leaves_the_queue(state):
    harness = Harness([(state, 0 if state == "approve" else 1)])
    harness.reviews.queue_from_entries([entry("PR 151")])
    harness.run_one(1000.0)
    assert harness.commands == [["sudo", "-n", "-u", "nn-merge-gate", "/usr/local/bin/nn-merge-gate", "codex-review", "151", "--repo", "nedsnodes/NN"]]
    assert harness.queue == [] and harness.alerts == []
    ((to, text),) = harness.posts
    assert to == "agent_systems_manager" and f"nedsnodes/NN PR 151 (asked in {HEADER}): {state}." in text
    if state in ("approve", "request_changes"):
        assert "https://github.com/x/pull/1#r" in text
    else:
        assert f"why {state}" in text


@pytest.mark.parametrize("answer", ["head_moved", "error", "raw:not json", "raw:", None])
def test_a_retryable_answer_waits_and_retries_then_gives_up_with_an_alert(answer):
    harness = Harness([(answer, 1)] * codex.CODEX_REVIEW_MAX_ATTEMPTS)
    harness.reviews.queue_from_entries([entry("PR 151")])
    now = 1000.0
    harness.run_one(now)
    assert harness.queue[0].attempts == 1 and harness.posts == []
    harness.reviews.tick(now + 120)  # not due yet
    assert len(harness.commands) == 1
    for attempt in range(2, codex.CODEX_REVIEW_MAX_ATTEMPTS + 1):
        now += codex.CODEX_REVIEW_RETRY_S + 60
        harness.run_one(now)
    assert len(harness.commands) == codex.CODEX_REVIEW_MAX_ATTEMPTS and harness.queue == []
    ((to, text),) = harness.posts
    assert to == "agent_systems_manager" and ": failed." in text and f"gave up after {codex.CODEX_REVIEW_MAX_ATTEMPTS} runs" in text
    assert "then run: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex-review " in text
    assert len(harness.alerts) == 1


def test_every_sender_who_asked_for_the_pr_hears_the_outcome():
    harness = Harness([("approve", 0)])
    harness.reviews.queue_from_entries([entry("PR 1"), entry("PR 1", header="[2026-12-11 13:01 PST — agy → codex]")])
    harness.run_one(1000.0)
    assert [to for to, _ in harness.posts] == ["agent_systems_manager,agy"]


def test_a_review_past_the_timeout_is_killed_and_retried():
    harness = Harness([("approve", 0), ("approve", 0)])
    harness.reviews.queue_from_entries([entry("PR 151")])
    harness.reviews.tick(1000.0)
    harness.reviews.tick(1000.0 + codex.CODEX_REVIEW_TIMEOUT_S - 1)
    assert not harness.processes[0].terminated
    harness.reviews.tick(1000.0 + codex.CODEX_REVIEW_TIMEOUT_S)
    assert harness.processes[0].terminated and not harness.processes[0].killed and harness.queue[0].attempts == 1
    harness.run_one(1000.0 + codex.CODEX_REVIEW_TIMEOUT_S + codex.CODEX_REVIEW_RETRY_S)
    assert harness.queue == [] and ": approve." in harness.posts[0][1]


def test_one_review_runs_at_a_time_in_queue_order():
    harness = Harness([("approve", 0), ("approve", 0)])
    harness.reviews.queue_from_entries([entry("PR 1 and PR 2")])
    harness.reviews.tick(1000.0)
    harness.reviews.tick(1010.0)
    assert len(harness.commands) == 1
    harness.processes[0].finish()
    harness.reviews.tick(1020.0)
    assert [c[6] for c in harness.commands] == ["1", "2"]


def test_the_daily_cap_drops_a_request_tells_its_sender_and_alerts_once():
    harness = Harness()
    harness.timestamps.extend([1000.0] * codex.CODEX_REVIEW_MAX_PER_DAY)
    harness.reviews.queue_from_entries([entry("PR 1 and PR 2")])
    harness.reviews.tick(2000.0)
    harness.reviews.tick(2010.0)
    assert harness.commands == [] and harness.queue == []
    assert [text.split(": ")[1].split(".")[0] for _, text in harness.posts] == ["dropped", "dropped"]
    assert len(harness.alerts) == 1


def test_the_daily_cap_clears_after_24_hours():
    harness = Harness([("approve", 0)])
    harness.timestamps.extend([1000.0] * codex.CODEX_REVIEW_MAX_PER_DAY)
    harness.reviews.queue_from_entries([entry("PR 1")])
    harness.run_one(1000.0 + 86400.0)
    assert len(harness.commands) == 1 and harness.timestamps == [1000.0 + 86400.0]


def test_a_failed_spawn_counts_as_an_attempt():
    harness = Harness()

    def broken_spawn(*_args: Any) -> Any:
        raise OSError("no sudo")

    harness.reviews._spawn = broken_spawn
    harness.reviews.queue_from_entries([entry("PR 1")])
    harness.reviews.tick(1000.0)
    assert harness.queue[0].attempts == 1 and harness.events[-1]["kind"] == "codex_review_retry" and "no sudo" in harness.events[-1]["reasons"][0]


def test_a_failed_result_post_alerts_nn_leader():
    harness = Harness([("approve", 0)])

    def broken_post(*_args: Any) -> None:
        raise RuntimeError("Docs down")

    harness.reviews._post = broken_post
    harness.reviews.queue_from_entries([entry("PR 1")])
    harness.run_one(1000.0)
    assert harness.queue == [] and "Docs down" in harness.alerts[0][1]


def test_dry_run_queues_with_a_plan_but_saves_and_starts_nothing():
    harness = Harness(dry_run=True)
    harness.reviews.queue_from_entries([entry("PR 1")])
    harness.reviews.tick(1000.0)
    assert harness.commands == [] and harness.saves == 0
    assert harness.events[0]["planned_actions"] == ["sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex-review 1 --repo nedsnodes/NN"]


def test_stop_kills_the_running_review_and_keeps_it_queued():
    harness = Harness([("approve", 0)])
    harness.reviews.queue_from_entries([entry("PR 1")])
    harness.reviews.tick(1000.0)
    harness.reviews.stop()
    assert harness.processes[0].terminated and len(harness.queue) == 1


def test_a_review_that_ignores_sigterm_is_killed_without_raising():
    harness = Harness([("approve", 0), ("approve", 0)])
    harness.reviews.queue_from_entries([entry("PR 1")])
    harness.reviews.tick(1000.0)
    harness.processes[0].ignores_term = True
    harness.reviews.tick(1000.0 + codex.CODEX_REVIEW_TIMEOUT_S)
    assert harness.processes[0].killed and harness.processes[0].waits_after_kill == 1 and harness.queue[0].attempts == 1


def test_the_persisted_queue_round_trips_and_bad_shapes_are_refused():
    request = codex.CodexReviewRequest("nedsnodes/NN", 151, "agy", HEADER, attempts=2, retry_at=5.0, also_notify=["nn-leader"])
    assert codex.load_codex_review_requests(codex.dump_codex_review_requests([request])) == [request]
    good = codex.dump_codex_review_requests([request])[0]
    for bad in (
        {},
        [{**good, "repo": "evil/repo"}],
        [{**good, "number": True}],
        [{**good, "extra": 1}],
        [{**good, "requester": ""}],
        [{**good, "also_notify": [""]}],
        [{**good, "number": 0}],
        [{**good, "retry_at": float("nan")}],
    ):
        with pytest.raises((TypeError, ValueError)):
            codex.load_codex_review_requests(bad)


def test_fresh_entries_carry_their_text_and_skip_seen_headers():
    text = f"{HEADER} old\n[2026-12-11 13:05 PST — agy → codex] review PR 2"
    fresh = codex.find_fresh_scratchpad_entries(text, Counter({HEADER: 1}))
    assert [e.text for e in fresh] == ["[2026-12-11 13:05 PST — agy → codex] review PR 2"]


def test_more_than_three_recipients_are_told_in_posts_of_three():
    harness = Harness([("approve", 0)])
    senders = ["a1", "a2", "a3", "a4"]
    harness.reviews.queue_from_entries([entry("PR 1", header=f"[2026-12-11 13:0{i} PST — {name} → codex]") for i, name in enumerate(senders)])
    harness.run_one(1000.0)
    assert [to for to, _ in harness.posts] == ["a1,a2,a3", "a4"]


def test_a_start_and_a_final_answer_are_each_saved_at_once():
    harness = Harness([("approve", 0)])
    harness.reviews.queue_from_entries([entry("PR 1")])
    saves = harness.saves
    harness.reviews.tick(1000.0)
    assert harness.saves == saves + 1 and harness.queue[0].attempts == 1 and harness.timestamps == [1000.0]
    harness.processes[0].finish()
    harness.reviews.tick(1060.0)
    assert harness.saves == saves + 2 and harness.queue == []


def test_a_second_cap_outage_after_the_window_clears_alerts_again():
    harness = Harness([("approve", 0)])
    harness.timestamps.extend([1000.0] * codex.CODEX_REVIEW_MAX_PER_DAY)
    harness.reviews.queue_from_entries([entry("PR 1")])
    harness.reviews.tick(2000.0)
    assert len(harness.alerts) == 1
    harness.reviews.queue_from_entries([entry("PR 2", header="[2026-12-11 14:00 PST — agy → codex]")])
    harness.run_one(1000.0 + 86400.0)  # window cleared: PR 2 runs and the alert flag resets
    harness.timestamps[:] = [90000.0] * codex.CODEX_REVIEW_MAX_PER_DAY
    harness.reviews.queue_from_entries([entry("PR 3", header="[2026-12-11 15:00 PST — agy → codex]")])
    harness.reviews.tick(90100.0)
    assert len(harness.alerts) == 2
