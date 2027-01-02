"""Tests of cost_per_merged_lines, from efficiency__contract, section 8."""

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from nn.common.claude_api_price__common import price_turn
from nn.operations.efficiency.cost_per_merged_lines import run_cost_per_merged_lines_cli
from nn.operations.efficiency.tests.use_summary_fakes__common import MODEL, JSONObject, Machine, bash_call

GIT = shutil.which("git")  # looked up before conftest.py empties PATH
LOG = ".local/state/NN_logs/operations/cost_per_merged_lines/days.jsonl"
MANIFEST = "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json"
EXPORTED_DOC, NO_LONGER_EXPORTED = "src/nn/x/docs/x__AA.md", "src/nn/x/docs/old__AA.md"
NEWLY_EXPORTED = "src/nn/x/docs/new__AA.md"  # only in the manifest on origin/main, not in the checkout's file
# Midnight in Pacific time is 08:00 UTC in December.
TODAY = date(2026, 12, 17)
RENAMED_DOC = ("src/nn/x/docs/before__AA.md", "src/nn/x/docs/after__AA.md")
LAST_SECOND_OF_15TH, FIRST_SECOND_OF_16TH = "2026-12-16T07:59:59.000Z", "2026-12-16T08:00:00.000Z"
LAST_SECOND_OF_16TH, FIRST_SECOND_OF_17TH = "2026-12-17T07:59:59.000Z", "2026-12-17T08:00:00.000Z"


@dataclass
class CostMachine(Machine):
    """A Machine whose checkout is a real Git clone. Others push to its origin."""

    capsys: pytest.CaptureFixture[str]

    def __post_init__(self) -> None:
        super().__post_init__()
        (self.home / ".claude/projects").mkdir(parents=True)
        self.origin = self.root / "origin.git"
        self.other_clone = self.root / "other_clone"
        self.git(self.root, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.git(self.root, "init", "-q", "-b", "main", str(self.other_clone))
        self.git(self.other_clone, "remote", "add", "origin", str(self.origin))
        self.merge(
            "2026-11-01T12:00:00Z",
            {
                MANIFEST: manifest(EXPORTED_DOC, NO_LONGER_EXPORTED, *RENAMED_DOC),
                RENAMED_DOC[0]: lines(60, "doc text"),
                NO_LONGER_EXPORTED: lines(400, "old text"),
                "old.py": lines(40),
            },
        )
        self.git(self.root, "clone", "-q", str(self.origin), str(self.checkout))

    def git(self, folder: Path, *arguments: str, at: str = "") -> None:
        dates = {"GIT_AUTHOR_DATE": "2026-11-01T12:00:00Z", "GIT_COMMITTER_DATE": at} if at else {}
        names = {f"GIT_{who}_{what}": "someone@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
        subprocess.run(["git", *arguments], cwd=folder, env={**os.environ, **names, **dates}, check=True, capture_output=True)

    def merge(self, at: str, files: dict[str, str | bytes | None], renamed: tuple[str, str] | None = None) -> None:
        """One squashed pull request on origin/main, which the checkout hasn't fetched yet. None deletes a file."""
        if renamed:
            self.git(self.other_clone, "mv", *renamed)
        for name, content in files.items():
            path = self.other_clone / name
            if content is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content if isinstance(content, bytes) else content.encode())
        self.git(self.other_clone, "add", "--all")
        self.git(self.other_clone, "commit", "-q", "-m", "A change (#1)", at=at)
        self.git(self.other_clone, "push", "-q", "origin", "main")

    def add_mac_transcript(self, agent: str, file: str, lines: list[JSONObject]) -> None:
        """A transcript that was copied from the Mac, where the home folder has another name."""
        folder = f".local/state/nn-agents/mac-transcripts/-Users-someone-NN-worktrees-{agent.replace('_', '-')}"
        self.write(self.home / folder / f"{file}.jsonl", "".join(json.dumps(line) + "\n" for line in lines))

    def set_changed(self, agent: str, file: str, day: int) -> None:
        changed = datetime(2026, 12, day, 12, tzinfo=UTC).timestamp()
        os.utime(self.home / f".claude/projects/{self.project_folder(agent)}/{file}.jsonl", (changed, changed))

    def run_program(self, today: date, *argv: str) -> tuple[int, JSONObject]:
        exit_code = run_cost_per_merged_lines_cli(
            argv=list(argv), home=self.home, checkout=self.checkout, gate_logs=self.gate_logs, run=subprocess.run, today=today
        )
        return exit_code, json.loads(self.capsys.readouterr().out)

    @property
    def log_file(self) -> Path:
        return self.home / LOG

    def logged(self) -> list[JSONObject]:
        return [json.loads(line) for line in self.log_file.read_text().splitlines()]


def lines(count: int, word: str = "line") -> str:
    return "".join(f"{word} {number}\n" for number in range(count))


def manifest(*docs: str) -> str:
    return json.dumps({"files": {doc: {"applied_suggestion_ids": []} for doc in docs}, "version": 1}, indent=2) + "\n"


def request(name: str, dollars: float, at: str, **options: Any) -> list[JSONObject]:
    """The lines of one request that costs so many dollars, and of its tool's result."""
    usage = {"input_tokens": 0, "output_tokens": round(dollars / price_turn(MODEL, {"output_tokens": 1_000_000}) * 1_000_000)}
    return [{**line, "requestId": f"request-{name}"} for line in bash_call(name, "true", at=at, **{"usage": usage, **options})]


def december(first: int, last: int) -> list[str]:
    return [f"2026-12-{day:02}" for day in range(first, last + 1)]


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> CostMachine:
    assert GIT
    monkeypatch.setenv("PATH", str(Path(GIT).parent))
    return CostMachine(tmp_path, capsys)


def test_each_finished_pacific_day_is_logged_once_with_its_costs_and_merged_lines(machine: CostMachine) -> None:
    advisor = {"type": "advisor_message", "model": "claude-fable-5-2", "input_tokens": 0, "output_tokens": 100_000}
    with_advisor = {"input_tokens": 0, "output_tokens": 100_000, "iterations": [{"type": "message", "input_tokens": 0, "output_tokens": 100_000}, advisor]}
    machine.add_transcript(
        "tools_manager",
        "s1",
        [
            *request("on-15th", 1, LAST_SECOND_OF_15TH),
            # One request in three lines, the last of them on the next day.
            *request("over-midnight", 2, LAST_SECOND_OF_15TH)[:1],
            *request("over-midnight", 2, LAST_SECOND_OF_15TH)[:1],
            *request("over-midnight", 2, FIRST_SECOND_OF_16TH),
            *request("with-advisor", 0, LAST_SECOND_OF_16TH, usage=with_advisor),
            *request("on-17th", 4, FIRST_SECOND_OF_17TH),
        ],
    )
    noon = "2026-12-16T20:00:00.000Z"
    machine.add_transcript("tools_manager", "s2", request("claude-p", 8, noon, entrypoint="sdk-cli"))
    machine.add_transcript("efficiency_manager", "s3", request("efficiency", 16, noon))
    home_folder = str(machine.home).replace("/", "-")
    machine.write_transcript(f"{home_folder}/s4.jsonl", "s4", request("no-agent", 32, noon))
    machine.add_transcript("nn_create_trial", "s5", request("trial", 64, noon))
    machine.add_transcript("tools_test_manager", "s6", request("test-manager", 128, noon))
    machine.add_mac_transcript("nn_leader", "s7", request("on-mac", 256, noon))
    machine.add_mac_transcript("nn_leader", "s7/subagents/agent-x", request("subagent-on-mac", 512, noon))
    machine.add_mac_transcript("nn_lifecycle_trial", "s8", request("trial-on-mac", 1024, noon))
    review = {"number": 1, "wall_s": 60.0, "verdict": "approve", "input_tokens": 1, "output_tokens": 1}
    machine.write_log(
        machine.gate_logs / "pull_request_mini_agent_review.jsonl",
        {**review, "time": "2026-12-16T07:59:59+00:00", "cost_usd": 64.0},
        {**review, "time": "2026-12-17T07:59:59+00:00", "cost_usd": 0.5, "repo": "nedsnodes/NN"},
        {**review, "time": "2026-12-16T20:00:00+00:00", "cost_usd": 256.0, "repo": "someone/other_project"},
        {**review, "time": "2026-12-17T08:00:00+00:00", "cost_usd": 128.0},
    )
    gpt_usage = {"input_tokens": 100_000, "cached_input_tokens": 0, "cache_write_input_tokens": 0, "output_tokens": 10_000, "reasoning_output_tokens": 0}
    gpt_review = {"at": "2026-12-16T20:00:00+00:00", "tool": "pull_request_review", "number": 1, "output_state": "approve", "wall_s": 9.0}
    gpt_review = {**gpt_review, "family": "gpt", "model": "gpt-6.3-astra", "usage": gpt_usage}
    machine.write_log(machine.gate_logs / "pull_request_review.jsonl", gpt_review, {**gpt_review, "number": 2, "repo": "someone/other_project"})

    machine.merge("2026-12-14T20:00:00Z", {"uv.lock": lines(300)})
    machine.merge(LAST_SECOND_OF_15TH, {"a.py": lines(50)})
    not_counted = {
        "uv.lock": lines(700),
        "web/package-lock.json": lines(600),
        EXPORTED_DOC: lines(500),
        NEWLY_EXPORTED: lines(80),
        "picture.png": b"\0\1\n" * 90,
    }
    tests = {"src/nn/x/tests/b__test.py": lines(43), "src/nn/x/tests/cases.md": lines(7)}
    no_longer_exported = {NO_LONGER_EXPORTED: None, MANIFEST: manifest(EXPORTED_DOC, NEWLY_EXPORTED, *RENAMED_DOC)}
    # 20 lines deleted and 178 added.
    machine.merge(FIRST_SECOND_OF_16TH, {"a.py": lines(30), "b.py": lines(98), "src/nn/x/y__AA.md": lines(30), **tests, **not_counted, **no_longer_exported})
    renamed = lines(40).replace("line 7\n", "another line\n")
    machine.merge(LAST_SECOND_OF_16TH, {"src/new.py": renamed}, renamed=("old.py", "src/new.py"))
    machine.merge(LAST_SECOND_OF_16TH, {"d.py": lines(10), RENAMED_DOC[1]: lines(67, "doc text")}, renamed=RENAMED_DOC)
    machine.merge(FIRST_SECOND_OF_17TH, {"c.py": lines(9)})

    exit_code, shown = machine.run_program(TODAY, "--dry-run")
    assert (exit_code, shown["dry_run"], shown["changed"]) == (0, True, True)
    assert not machine.log_file.exists()
    assert {day["pull_requests"] for day in shown["days"]} == {0}  # it doesn't fetch the merges
    exit_code, printed = machine.run_program(TODAY)

    assert (exit_code, printed["output_state"], printed["changed"], printed["dry_run"]) == (0, "logged", True, False)
    assert machine.logged() == printed["days"]
    for days in (shown["days"], printed["days"]):
        assert [day["day"] for day in days] == december(10, 16)
    assert [day["dollars_of_sessions"] for day in shown["days"]] == [day["dollars_of_sessions"] for day in printed["days"]]
    *_, on_13th, on_14th, on_15th, on_16th = printed["days"]
    assert (on_13th["pull_requests"], on_13th["dollars_per_100_lines"], on_13th["dollars_per_pull_request"]) == (0, None, None)
    assert on_13th["median_lines_per_pull_request"] is None
    assert (on_14th["pull_requests"], on_14th["lines"], on_14th["dollars_per_100_lines"]) == (1, 0, None)
    assert (on_15th["pull_requests"], on_15th["lines"]) == (1, 50)
    assert (on_15th["dollars_of_sessions"], on_15th["dollars_of_reviews"], on_15th["dollars_of_studies"]) == pytest.approx((1, 64, 0), abs=0.01)
    sessions = 2 + price_turn(MODEL, with_advisor) + 128 + 256 + 512
    reviews = 0.5 + 0.1 * 8 + 0.01 * 40
    assert (on_16th["pull_requests"], on_16th["lines"], on_16th["median_lines_per_pull_request"]) == (3, 210, 10)  # of 198, 2 and 10
    assert (on_16th["lines_of_programs"], on_16th["lines_of_tests"], on_16th["lines_of_texts"]) == (130, 50, 30)
    assert (on_16th["dollars_of_sessions"], on_16th["dollars_of_reviews"], on_16th["dollars_of_studies"]) == pytest.approx(
        (sessions, reviews, 8 + 16 + 32 + 64 + 1024), abs=0.01
    )
    figures = (on_16th["dollars_per_100_lines"], on_16th["dollars_per_pull_request"])
    assert figures == pytest.approx(((sessions + reviews) / 2.1, (sessions + reviews) / 3), abs=0.01)

    saved = machine.log_file.read_bytes()
    exit_code, printed = machine.run_program(TODAY)
    assert (exit_code, printed["output_state"], printed["changed"]) == (0, "nothing_due", False)
    assert machine.run_program(TODAY, "--dry-run")[1]["changed"] is False
    assert machine.log_file.read_bytes() == saved


def test_a_request_copied_into_other_files_counts_once_where_it_was_made(machine: CostMachine) -> None:
    at = "2026-12-16T20:00:00.000Z"
    first = request("first", 1, at)
    as_study = [{**line, "entrypoint": "sdk-cli"} for line in first]
    machine.add_transcript("tools_manager", "s1", first)
    machine.add_transcript("tools_manager", "a-resumed", [*first, *request("resumed", 2, at)])
    machine.add_subagent("tools_manager", "s1", "agent-fork", "fork", [*first, *request("fork", 4, at)])
    machine.add_transcript("tools_manager", "a-study", [*as_study, *request("study", 8, at, entrypoint="sdk-cli")])
    machine.add_subagent("tools_manager", "a-study", "agent-x", "Explore", request("subagent-of-study", 16, at, entrypoint="sdk-cli"))
    home_folder = str(machine.home).replace("/", "-")
    machine.write_transcript(f"{home_folder}/fork-elsewhere.jsonl", "fork-elsewhere", [*first, *request("elsewhere", 32, at)])
    long_ago = datetime(2026, 12, 17, 9, tzinfo=UTC).timestamp()
    os.utime(machine.home / f".claude/projects/{home_folder}/fork-elsewhere.jsonl", (long_ago, long_ago))
    machine.set_changed("tools_manager", "s1/subagents/agent-fork", 17)
    machine.set_changed("tools_manager", "s1", 18)
    for later in ("a-resumed", "a-study", "a-study/subagents/agent-x"):
        machine.set_changed("tools_manager", later, 19)

    exit_code, printed = machine.run_program(TODAY)

    assert exit_code == 0
    day = printed["days"][-1]
    assert (day["dollars_of_sessions"], day["dollars_of_studies"]) == pytest.approx((1 + 2 + 4, 8 + 16 + 32), abs=0.01)


def test_days_missed_through_an_error_are_logged_once_by_the_next_run_and_none_older_than_a_week(machine: CostMachine) -> None:
    assert machine.run_program(date(2026, 12, 8))[0] == 0
    saved = machine.log_file.read_bytes()
    away = machine.origin.rename(machine.root / "away.git")

    exit_code, printed = machine.run_program(date(2026, 12, 9))

    assert (exit_code, printed["output_state"], printed["changed"]) == (2, "error", False)
    assert machine.log_file.read_bytes() == saved
    away.rename(machine.origin)
    assert machine.run_program(date(2026, 12, 10))[0] == 0
    assert [day["day"] for day in machine.logged()] == december(1, 9)
    assert machine.run_program(date(2026, 12, 25))[0] == 0
    assert [day["day"] for day in machine.logged()] == december(1, 9) + december(18, 24)
