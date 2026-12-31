"""Tests of plain_tester_timer_run, written from section 10 of test_systems__contract. Every outside program is a fake."""

from __future__ import annotations

import hashlib
import io
import itertools
import json
import math
import subprocess
import tarfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.test_systems.plain_tester_timer_run.jailed_run import judge_proof_run
from nn.test_systems.plain_tester_timer_run.plain_tester_timer_run import DAY_LIMIT_USD, SHARE, main

CODE = "src/nn/zoo/feed.py"
CONTRACT = "src/nn/zoo/docs/zoo__contract.md"
JAIL = "nn.test_systems.plain_tester_timer_run.jailed_run"
SENDER = "nn.agent_systems.named_agents.send_named_agent_message"
TEST_CODE = "zebra_count_in_the_proof"
UNKNOWN_COST = 5
FAILED, PASSED, COULD_NOT_RUN = 1, 0, 2


def is_drawn(number: int) -> bool:
    return int(hashlib.sha256(f"plain_tester_timer_run:{number}".encode()).hexdigest()[:8], 16) / 2**32 < SHARE


DRAWN = list(itertools.islice(filter(is_drawn, itertools.count(1000)), 60))


def head_sha(number: int) -> str:
    return hashlib.sha1(str(number).encode()).hexdigest()


def pull(number: int, **changes) -> dict:
    fields = {"number": number, "title": f"Zoo change {number}", "body": "Feeds the zebras.", "headRefName": "zoo_coder/task"}
    fields |= {"headRefOid": head_sha(number), "baseRefName": "main", "isDraft": False, "files": [{"path": CODE}]}
    return fields | changes


def finding(name: str) -> dict:
    texts = {key: f"{name}-{key}" for key in ("title", "input", "expected", "happened", "harm")}
    return {**texts, "proof": f"{name}__test.py"}


class World:
    """The open pull requests, what codex hands in, how each proof ends, and everything that the program starts or sends."""

    def __init__(self, home: Path, capsys):
        self.home, self.capsys = home, capsys
        self.now = datetime(2026, 12, 29, 20, 0, tzinfo=UTC)  # Noon, Pacific time.
        self.pulls: list[dict] = []
        self.handed_in: object = [finding("fault")]  # None: codex leaves no findings.json.
        self.codex = {"exit_code": 0, "cost_usd": 0.01, "problem": None}
        self.proofs: dict[str, tuple[int, int]] = {"fault": (FAILED, PASSED)}  # With the change, and without it.
        self.broken: str | None = None  # The program that fails.
        self.tested: list[int] = []
        self.messages: list[tuple[str, str]] = []
        self.synced: set[str] = set()  # The versions that got an environment.
        self.docs_read = 0
        (home / ".config/nn-agents").mkdir(parents=True)
        self.configure("zoo_coder", "test_systems_manager", "coordination_manager", "nn-leader")
        (home / "NN").mkdir()
        (home / "NN/work.txt").write_text("An agent's work.")

    def configure(self, *agents: str) -> None:
        (self.home / ".config/nn-agents/nn-agents.json").write_text(json.dumps({"agents": {name: {} for name in agents}}))

    def run(self, command, **kwargs) -> subprocess.CompletedProcess:
        command = [str(part) for part in command]
        for name, answer in {JAIL: self._jail, SENDER: self._send}.items():
            if name in command:
                return answer(command, kwargs.get("input"))
        name = next((name for name in ("gh", "git", "nn-gdocs") if Path(command[0]).name == name), None)
        assert name, command
        self.docs_read += name == "nn-gdocs"
        if self.broken == name:
            return self._done(command, 1, "", "zoo: it is down")
        if name == "gh":
            return self._done(command, 0, json.dumps(self._listed(command)))
        if name == "git":
            return self._git(command)
        assert "read" in command, command
        return self._done(command, 0, "The zoo feeds every zebra.")

    @staticmethod
    def _done(command: list[str], code: int, out: str, err: str = "") -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(command, code, out, err)

    def _listed(self, command: list[str]) -> list[dict]:
        """Like the real gh: newest first, 30 without --limit, drafts and other bases too unless the command leaves them out, and only the fields asked for."""
        options = {}
        for option, value in zip(command, [*command[1:], ""], strict=True):
            key, equals, attached = option.partition("=")
            options[{"-L": "--limit", "-B": "--base", "-S": "--search", "-d": "--draft"}.get(key, key)] = attached if equals else value
        assert command[1:3] == ["pr", "list"], command
        search = options.get("--search", "")
        found = sorted(self.pulls, key=lambda one: -one["number"])
        if options.get("--draft") == "false" or "draft:false" in search:
            found = [one for one in found if not one["isDraft"]]
        if options.get("--base") == "main" or "base:main" in search:
            found = [one for one in found if one["baseRefName"] == "main"]
        return [{field: one[field] for field in options["--json"].split(",")} for one in found[: int(options.get("--limit", 30))]]

    def _git(self, command: list[str]) -> subprocess.CompletedProcess:
        if "archive" not in command:
            assert {"fetch", "merge-base", "diff"} & set(command), command
            return self._done(command, 0, "b" * 40 + "\n" if "merge-base" in command else "a diff" if "diff" in command else "")
        file = next(part for part in command if part.startswith("--output=")).removeprefix("--output=")
        version = "without" if "b" * 40 in command else "with"
        assert version == "without" or any(one["headRefOid"] in command for one in self.pulls), command
        with tarfile.open(file, "w") as tar:
            for path, text in {"version.txt": version, "pyproject.toml": "", CODE: "", CONTRACT: "", "uv.lock": ""}.items():
                member = tarfile.TarInfo(path)
                member.size = len(text)
                tar.addfile(member, io.BytesIO(text.encode()))
        return self._done(command, 0, "")

    def _jail(self, command: list[str], brief: str | None) -> subprocess.CompletedProcess:
        if "--codex" in command:
            assert brief
            folder = Path(command[command.index("--handin") + 1])
            self.tested.append(int(folder.parent.name))
            if self.handed_in is not None:
                (folder / "findings.json").write_text(json.dumps(self.handed_in))
                for name in self.proofs:
                    (folder / f"{name}__test.py").write_text(f"def test_{name}():\n    assert {TEST_CODE} == 4\n")
            if self.broken == "codex":
                raise subprocess.TimeoutExpired(command, 1)
            return self._done(command, 0, json.dumps(self.codex))
        checkout = Path(command[command.index("--checkout") + 1])
        assert not checkout.is_relative_to(self.home / "NN"), checkout
        version = (checkout / "version.txt").read_text()
        if "--sync" in command:
            project = checkout / command[command.index("--sync") + 1]
            assert project.is_relative_to(checkout) and (project / "pyproject.toml").is_file(), project
            if self.broken == "slow sync":
                raise subprocess.TimeoutExpired(command, 1)
            self.synced.add(version)
            return self._done(command, 1 if self.broken == "sync" else 0, "")
        proof = Path(command[command.index("--proof") + 1])
        if self.broken == "proof":
            raise OSError("zoo: no memory left")
        if not proof.is_file():
            return self._done(command, 4, "")
        return self._done(command, self.proofs[proof.name.removesuffix("__test.py")][version == "without"], TEST_CODE)

    def _send(self, command: list[str], text: str) -> subprocess.CompletedProcess:
        if self.broken == "send" or (self.broken == "send at once" and "--can_wait" not in command):
            return self._done(command, 1, "", "zoo: its session has ended")
        self.messages.append((command[command.index("--to") + 1], text))
        return self._done(command, 0, "{}")

    def start(self, *arguments: str) -> dict:
        exit_code = main(list(arguments), home=self.home, run=self.run, now=lambda: self.now)
        out = json.loads(self.capsys.readouterr().out)
        assert exit_code == (2 if out["output_state"] in ("error", "no_result") else 0), out
        assert out["output_state"] not in ("error", "no_result") or out["reasons"]
        return out

    def states(self, times: int) -> list[str]:
        return [self.start()["output_state"] for _ in range(times)]

    def lines(self) -> list[dict]:
        log = self.home / ".local/state/NN_logs/test_systems/plain_tester.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def files(self) -> dict[str, bytes]:
        return {str(path): path.read_bytes() for path in self.home.rglob("*") if path.is_file()}


@pytest.fixture
def world(tmp_path: Path, capsys) -> World:
    world = World(tmp_path / "home", capsys)
    world.pulls = [pull(DRAWN[0])]
    return world


# What becomes of the findings.


def test_the_author_gets_only_the_findings_whose_proof_fails_and_no_test_code(world):
    world.proofs = {"new": (FAILED, PASSED), "old": (FAILED, FAILED), "half": (FAILED, COULD_NOT_RUN)}
    world.proofs |= {"wrong": (PASSED, PASSED), "stuck": (COULD_NOT_RUN, FAILED)}
    world.handed_in = [finding(name) for name in (*world.proofs, "missing")]
    out = world.start()
    assert (out["output_state"], out["number"], out["shown"], out["sent_to"], out["cost_usd"]) == ("tested", DRAWN[0], 3, "zoo_coder", 0.01)

    ((receiver, text),) = world.messages
    assert receiver == "zoo_coder"
    for name in ("new", "old", "half"):
        assert all(finding(name)[key] in text for key in ("title", "input", "expected", "happened", "harm")), name
    assert not [name for name in ("wrong", "stuck", "missing") if f"{name}-" in text]
    handin = world.home / f".local/state/nn-agents/plain_tester/{DRAWN[0]}/handin"
    assert TEST_CODE not in text
    assert str(DRAWN[0]) in text.replace(str(handin), "")
    assert all(part in text for part in ("zoo_coder/task", head_sha(DRAWN[0])[:7], str(handin), "Plain tester"))
    assert (handin / "new__test.py").is_file()

    assert world.synced == {"with", "without"}
    assert [path.name for path in (world.home / "NN").iterdir()] == ["work.txt"]

    (line,) = world.lines()
    expected = {"number": DRAWN[0], "head_sha": head_sha(DRAWN[0]), "branch": "zoo_coder/task", "output_state": "tested"}
    expected |= {"cost_usd": 0.01, "claimed": 6, "sent_to": "zoo_coder"}
    assert {key: line[key] for key in expected} == expected
    results = {one["title"].removesuffix("-title"): (one["fails_with_change"], one["fails_without_change"]) for one in line["findings"]}
    assert {name: results[name] for name in ("new", "old", "half")} == {"new": (True, False), "old": (True, True), "half": (True, None)}
    assert (results["wrong"][0], results["stuck"][0], results["missing"][0]) == (False, None, None)


def test_the_message_says_when_the_test_also_fails_without_the_change(world, tmp_path, capsys):
    other = World(tmp_path / "other/home", capsys)
    other.pulls, other.proofs = world.pulls, {"fault": (FAILED, FAILED)}
    world.start()
    other.start()
    ((_, new),), ((_, old),) = world.messages, other.messages
    (added,) = set(old.replace(str(other.home), "HOME").splitlines()) - set(new.replace(str(world.home), "HOME").splitlines())
    assert "fail" in added and "without" in added and "before" not in added


@pytest.mark.parametrize(
    ("branch", "receiver"),
    [
        ("stranger/task", "test_systems_manager"),
        ("zoo_coder", "test_systems_manager"),
        ("nn-leader/task", "coordination_manager"),
    ],
)
def test_an_author_who_cannot_get_the_message_is_replaced(world, branch, receiver):
    world.pulls = [pull(DRAWN[0], headRefName=branch)]
    assert world.start()["sent_to"] == receiver
    assert [name for name, _ in world.messages] == [receiver]


def test_nn_leader_is_replaced_also_when_the_config_does_not_name_it(world):
    world.configure("test_systems_manager", "coordination_manager")
    world.pulls = [pull(DRAWN[0], headRefName="nn-leader/task")]
    assert world.start()["sent_to"] == "coordination_manager"


@pytest.mark.parametrize("handed_in", [[], [finding("fault")]])
def test_without_a_shown_finding_nobody_gets_a_message(world, handed_in):
    world.handed_in, world.proofs = handed_in, {"fault": (PASSED, PASSED)}
    out = world.start()
    assert (out["output_state"], out["shown"], out["sent_to"], world.messages) == ("tested", 0, None, [])
    assert [line["claimed"] for line in world.lines()] == [len(handed_in)]


SUMMARY = "=========================== short test summary info ============================\n"
BAD = "FAILED a__test.py::test_bad - assert 1 == 2\n"
BROKEN = "ERROR a__test.py::test_fix - RuntimeError: x\n"


@pytest.mark.parametrize(
    ("exit_code", "output", "verdict"),
    [
        (0, ".                                                                        [100%]\n1 passed in 0.05s\n", PASSED),
        (1, f"{SUMMARY}{BAD}1 failed in 0.05s\n", FAILED),
        (1, f"{SUMMARY}{BAD}1 failed, 1 passed, 1 warning in 75.20s (0:01:15)\n", FAILED),
        (1, f"----- Captured stdout call -----\n1 passed, 1 error in 0.10s\n{SUMMARY}{BAD}1 failed in 0.05s\n", FAILED),
        (1, f"{SUMMARY}{BROKEN}1 error in 0.05s\n", COULD_NOT_RUN),
        (1, f"{SUMMARY}{BROKEN}1 passed, 1 error in 0.06s\n", COULD_NOT_RUN),
        (1, f"{SUMMARY}{BAD}{BROKEN}1 failed, 1 error in 0.05s\n", COULD_NOT_RUN),
        (1, f"{SUMMARY}{BROKEN}1 xfailed, 2 errors in 0.05s\n", COULD_NOT_RUN),
        (1, f"----- Captured stdout setup -----\n1 failed in 0.10s\n{SUMMARY}{BROKEN}1 error in 0.05s\n", COULD_NOT_RUN),
        (2, f"{SUMMARY}ERROR a__test.py\n!!!!! Interrupted: 1 error during collection !!!!!\n1 error in 0.14s\n", COULD_NOT_RUN),
        (5, "\nno tests ran in 0.01s\n", COULD_NOT_RUN),
        (137, "", COULD_NOT_RUN),
    ],
    ids=["passed", "failed", "slow", "prints error", "fixture", "teardown", "both", "xfailed", "prints failed", "import", "no test", "killed"],
)
def test_a_proof_counts_as_failed_only_if_a_test_failed_and_none_had_an_error(exit_code, output, verdict):
    assert judge_proof_run(exit_code, output) == verdict


# Which pull request is tested, and how often.


@pytest.mark.parametrize(
    "changes",
    [
        {"isDraft": True},
        {"baseRefName": "zoo_coder/other"},
        {"number": next(number for number in itertools.count(1000) if not is_drawn(number)) if SHARE < 1 else None},
        {"files": [{"path": path} for path in ("src/nn/zoo/tests/fakes.py", "src/nn/zoo/feed__test.py", "src/nn/zoo/zoo__AA.md")]},
    ],
    ids=["draft", "other base", "not drawn", "no code"],
)
def test_a_pull_request_that_is_not_due_is_left_alone(world, changes):
    if changes.get("number", 0) is None:
        pytest.skip("SHARE draws every pull request")
    world.pulls = [pull(**{"number": DRAWN[0], **changes})]
    assert world.start()["output_state"] == "nothing_due"
    assert (world.tested, world.messages, world.lines()) == ([], [], [])


def test_each_pull_request_is_tested_once_and_the_lowest_number_first(world):
    others = [pull(number, files=[{"path": "src/nn/zoo/zoo__AA.md"}]) for number in range(DRAWN[-1] + 1, DRAWN[-1] + 41)]
    world.pulls = [pull(DRAWN[1]), pull(DRAWN[0], files=[{"path": "zoo.sh"}]), *others]
    assert world.states(2) == ["tested", "tested"]
    world.pulls[0]["headRefOid"] = "c" * 40
    assert world.states(1) == ["nothing_due"]
    assert world.tested == DRAWN[:2]


@pytest.mark.parametrize("cost", [DAY_LIMIT_USD / 2, None], ids=["known", "not known"])
def test_the_limit_holds_for_one_day_in_pacific_time(world, cost):
    world.codex["cost_usd"] = cost
    runs = math.ceil(DAY_LIMIT_USD / (UNKNOWN_COST if cost is None else cost))
    world.pulls = [pull(number) for number in DRAWN[: runs + 1]]
    world.now = datetime(2026, 12, 29, 8, 1, tzinfo=UTC)  # One minute after midnight, Pacific time.
    assert world.states(runs) == ["tested"] * runs
    world.now = datetime(2026, 12, 30, 7, 59, tzinfo=UTC)
    assert world.states(1) == ["over_day_limit"]
    assert len(world.tested) == len(world.lines()) == runs
    world.now += timedelta(minutes=2)
    assert world.states(2) == ["tested", "nothing_due"]


def test_a_dry_run_tests_sends_and_saves_nothing(world):
    before = world.files()
    assert world.start("--dry_run")["output_state"] == "planned"
    assert (world.tested, world.messages, world.files()) == ([], [], before)
    assert world.states(1) == ["tested"]


# When something fails.


@pytest.mark.parametrize("handed_in", [None, {"title": "not a list"}])
def test_codex_without_a_list_of_findings_is_no_result_and_is_not_tried_again(world, handed_in):
    world.handed_in = handed_in
    world.codex = {"exit_code": 1, "cost_usd": None, "problem": "its limit is used up"}
    assert world.states(2) == ["no_result", "nothing_due"]
    assert (len(world.tested), world.messages) == (1, [])
    assert [(line["output_state"], line["cost_usd"]) for line in world.lines()] == [("no_result", None)]


@pytest.mark.parametrize("program", ["gh", "git", "sync", "slow sync"])
def test_a_failure_before_codex_is_an_error_and_the_next_run_tries_again(world, program):
    world.broken = program
    assert world.states(1) == ["error"]
    assert (world.tested, world.lines()) == ([], [])
    world.broken = None
    assert world.states(1) == ["tested"]


def test_findings_that_reach_nobody_are_an_error_and_stay_in_the_log(world):
    world.broken = "send"
    assert world.states(2) == ["error", "nothing_due"]
    (line,) = world.lines()
    assert (line["sent_to"], [one["title"] for one in line["findings"]], len(world.tested)) == (None, ["fault-title"], 1)
    assert line["reasons"]


def test_a_refused_message_is_sent_again_to_wait_for_the_author(world):
    world.broken = "send at once"
    out = world.start()
    assert (out["output_state"], out["sent_to"]) == ("tested", "zoo_coder")
    ((receiver, text),) = world.messages
    assert receiver == "zoo_coder" and "fault-title" in text


@pytest.mark.parametrize("program", ["codex", "proof"])
def test_a_pull_request_is_not_tested_again_when_codex_or_a_proof_breaks_off(world, program):
    world.broken = program
    world.start()
    world.broken = None
    assert world.states(1) == ["nothing_due"]
    assert (len(world.tested), len(world.lines()), world.messages) == (1, 1, [])


def test_a_contract_that_cannot_be_read_is_left_out(world):
    world.broken = "nn-gdocs"
    assert world.states(1) == ["tested"]
    assert world.docs_read
