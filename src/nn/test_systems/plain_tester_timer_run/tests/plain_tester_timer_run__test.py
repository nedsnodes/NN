"""Tests of plain_tester_timer_run, written from section 10 of test_systems__contract. Every outside program is a fake."""

from __future__ import annotations

import hashlib
import io
import itertools
import json
import math
import re
import subprocess
import tarfile
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.test_systems.plain_tester_timer_run.jailed_run import judge_proof_run
from nn.test_systems.plain_tester_timer_run.plain_tester_timer_run import DAY_LIMIT_USD, main

CODE = "src/nn/zoo/feed.py"
CONTRACT = "src/nn/zoo/docs/zoo__contract.md"
JAIL = "nn.test_systems.plain_tester_timer_run.jailed_run"
SENDER = "nn.agent_systems.named_agents.send_named_agent_message"
TEST_CODE = "zebra_count_in_the_proof"
UNKNOWN_COST = 5
FAILED, PASSED, COULD_NOT_RUN = 1, 0, 2


def draw(number: int) -> float:
    return int(hashlib.sha256(f"plain_tester_timer_run:{number}".encode()).hexdigest()[:8], 16) / 2**32


def numbers_drawn(low: float, high: float, count: int) -> list[int]:
    return list(itertools.islice((number for number in itertools.count(1000) if low <= draw(number) < high), count))


# The shares of the contract: Claude below 0.5, codex from 0.375 to below 0.625.
FOR_CLAUDE = numbers_drawn(0, 0.375, 2)
[FOR_BOTH] = numbers_drawn(0.375, 0.5, 1)
DRAWN = numbers_drawn(0.5, 0.625, 60)  # codex alone
[NOT_DRAWN] = numbers_drawn(0.625, 1, 1)


def head_sha(number: int) -> str:
    return hashlib.sha1(str(number).encode()).hexdigest()


def pull(number: int, **changes) -> dict:
    fields = {"number": number, "title": f"Zoo change {number}", "body": "Feeds the zebras.", "headRefName": "zoo_coder/task"}
    fields |= {"headRefOid": head_sha(number), "baseRefName": "main", "isDraft": False, "isCrossRepository": False, "files": [{"path": CODE}]}
    return fields | changes


def finding(name: str, proof: str = "") -> dict:
    texts = {key: f"{name}-{key}" for key in ("title", "input", "expected", "happened", "harm")}
    return {**texts, "proof": proof or f"{name}__test.py"}


@dataclass
class FakeTester:
    """What codex or Claude hands in, and how each of its proofs ends with the change and without it."""

    proofs: dict[str, tuple[int, int]]
    handed_in: Any = None  # None: it leaves no findings.json.
    answer: dict[str, Any] = field(default_factory=lambda: {"exit_code": 0, "cost_usd": 0.01, "problem": None})
    broken: str | None = None  # How the call that runs it, or its proofs, fail.


class World:
    """The open pull requests, the two testers, and everything that the program starts or sends."""

    def __init__(self, home: Path, capsys):
        self.home, self.capsys = home, capsys
        self.now = datetime(2027, 1, 12, 20, 0, tzinfo=UTC)  # Noon, Pacific time.
        self.pulls: list[dict] = []
        self.codex = FakeTester({"fault": (FAILED, PASSED)}, [finding("fault")])
        self.claude = FakeTester({"slip": (FAILED, PASSED)}, [finding("slip")])
        self.broken: str | None = None  # The program that fails.
        self.tested: list[tuple[int, str]] = []  # The pull request and its tester.
        self.messages: list[tuple[str, str]] = []
        self.told_its_own_folder: dict[str, bool] = {}  # Whether each tester's brief names its own hand-in folder, and no other's.
        self.synced: set[str] = set()  # The versions that got an environment.
        self.docs_read = 0
        (home / ".config/nn-agents").mkdir(parents=True)
        self.configure("zoo_coder", "test_systems_manager")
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
        if self.broken == "slow fetch" and "fetch" in command:
            raise subprocess.TimeoutExpired(command, 1)
        if self.broken == ("fetch" if "fetch" in command else name):
            return self._done(command, 1, "", "zoo: it is down")
        if name == "gh":
            return self._done(command, 0, json.dumps(self._listed(command)))
        if name == "git":
            return self._git(command)
        assert "read" in command, command
        return self._done(command, 0, json.dumps({"output_state": "ok", "text": "The zoo feeds every zebra."}))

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
            if "--name-only" in command:
                [paths] = [[file["path"] for file in one["files"]] for one in self.pulls if one["headRefOid"] in " ".join(command)]
                return self._done(command, 0, "".join(f"{path}\n" for path in paths))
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
        if "--tester" in command:
            assert brief and Path(command[command.index("--case") + 1]).is_dir()
            name = command[command.index("--tester") + 1]
            tester = {"codex": self.codex, "claude": self.claude}[name]
            folder = Path(command[command.index("--handin") + 1])
            self.tested.append((int(folder.parent.parent.name), name))
            self.told_its_own_folder[name] = str(folder) in brief and str(folder.parent.parent / OTHER[name]) not in brief
            if tester.handed_in is not None:
                (folder / "findings.json").write_text(json.dumps(tester.handed_in))
            for handed_in in tester.handed_in if isinstance(tester.handed_in, list) else ():
                proof = handed_in["title"].removesuffix("-title")
                if proof in tester.proofs:
                    (folder / handed_in["proof"]).write_text(f"# {name} {proof}\ndef test_it():\n    assert {TEST_CODE} == 4\n")
            if tester.broken == "too slow":
                raise subprocess.TimeoutExpired(command, 1)
            return self._done(command, 3 if tester.broken == "exits 3" else 0, "zoo" if tester.broken == "no JSON" else json.dumps(tester.answer))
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
        if not proof.is_file():
            return self._done(command, 4, "")
        _, name, title = proof.read_text().splitlines()[0].split()  # Both testers may give a file the same name.
        tester = {"codex": self.codex, "claude": self.claude}[name]
        if tester.broken == "its proofs can't start":
            raise OSError("zoo: no memory left")
        return self._done(command, tester.proofs[title][version == "without"], TEST_CODE)

    def _send(self, command: list[str], text: str) -> subprocess.CompletedProcess:
        if self.broken == "slow send":
            raise subprocess.TimeoutExpired(command, 1)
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
    world.codex.proofs = {"new": (FAILED, PASSED), "old": (FAILED, FAILED), "half": (FAILED, COULD_NOT_RUN)}
    world.codex.proofs |= {"wrong": (PASSED, PASSED), "stuck": (COULD_NOT_RUN, FAILED)}
    world.codex.handed_in = [finding(name) for name in (*world.codex.proofs, "missing")]
    out = world.start()
    assert (out["output_state"], out["number"], out["shown"], out["sent_to"], out["cost_usd"]) == ("tested", DRAWN[0], 3, "zoo_coder", 0.01)

    ((receiver, text),) = world.messages
    assert receiver == "zoo_coder"
    for name in ("new", "old", "half"):
        assert all(finding(name)[key] in text for key in ("title", "input", "expected", "happened", "harm")), name
    assert not [name for name in ("wrong", "stuck", "missing") if f"{name}-" in text]
    handin = world.home / f".local/state/nn-agents/plain_tester/{DRAWN[0]}/codex/handin"
    assert TEST_CODE not in text
    assert str(DRAWN[0]) in text.replace(str(handin), "")
    assert all(part in text for part in ("zoo_coder/task", head_sha(DRAWN[0])[:7], str(handin), "Plain tester"))
    assert (handin / "new__test.py").is_file()

    assert world.synced == {"with", "without"}
    assert [path.name for path in (world.home / "NN").iterdir()] == ["work.txt"]

    (line,) = world.lines()
    expected = {"number": DRAWN[0], "head_sha": head_sha(DRAWN[0]), "branch": "zoo_coder/task", "tester": "codex", "output_state": "tested"}
    expected |= {"cost_usd": 0.01, "claimed": 6, "sent_to": "zoo_coder"}
    assert {key: line[key] for key in expected} == expected
    results = {one["title"].removesuffix("-title"): (one["fails_with_change"], one["fails_without_change"]) for one in line["findings"]}
    assert {name: results[name] for name in ("new", "old", "half")} == {"new": (True, False), "old": (True, True), "half": (True, None)}
    assert [one["number"] for one in line["findings"]] == [1, 2, 3, None, None, None]
    assert (results["wrong"][0], results["stuck"][0], results["missing"][0]) == (False, None, None)


def test_the_findings_of_both_testers_go_out_in_one_message(world):
    world.pulls = [pull(FOR_BOTH)]
    world.codex.handed_in = [finding("wrong", "finding_1__test.py"), finding("fault", "finding_2__test.py")]
    world.codex.proofs["wrong"] = (PASSED, PASSED)
    world.claude.handed_in = [finding("slip", "finding_1__test.py"), finding("bad", "finding_2__test.py")]  # The same names of files.
    world.claude.proofs["bad"] = (PASSED, PASSED)
    out = world.start()
    assert (out["output_state"], out["shown"], out["sent_to"], out["cost_usd"]) == ("tested", 2, "zoo_coder", pytest.approx(0.02))
    assert sorted(world.tested) == [(FOR_BOTH, "claude"), (FOR_BOTH, "codex")]
    assert world.told_its_own_folder == {"codex": True, "claude": True}

    ((_, text),) = world.messages
    assert "wrong-" not in text and "bad-" not in text
    folder = world.home / f".local/state/nn-agents/plain_tester/{FOR_BOTH}"
    shown = re.findall(r"^(\d+)\. (.*?)(?=^\d+\. |^$|\Z)", text, re.MULTILINE | re.DOTALL)
    assert [number for number, _ in shown] == ["1", "2"]
    own = [("fault", "codex", "finding_2__test.py"), ("slip", "claude", "finding_1__test.py")]
    for (number, part), (name, tester, file) in zip(shown, own, strict=True):
        proof = str(folder / tester / "handin" / file)
        assert all(value in part for value in finding(name, file).values()) and proof in part, number
        assert part.count(str(folder)) == 1, "no other finding's proof"
        assert [one for one in ("codex", "claude") if one in part.replace(proof, "").lower()] == [tester], number
    lines = {line["tester"]: line for line in world.lines()}
    assert len(world.lines()) == 2 and lines.keys() == {"codex", "claude"}
    assert {name: [one["number"] for one in line["findings"]] for name, line in lines.items()} == {"codex": [None, 1], "claude": [2, None]}
    assert {(line["sent_to"], line["output_state"], line["cost_usd"], line["claimed"]) for line in lines.values()} == {("zoo_coder", "tested", 0.01, 2)}
    assert world.states(1) == ["nothing_due"]


def test_the_message_says_when_the_test_also_fails_without_the_change(world, tmp_path, capsys):
    other = World(tmp_path / "other/home", capsys)
    other.pulls, other.codex.proofs = world.pulls, {"fault": (FAILED, FAILED)}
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
    ],
)
def test_an_author_who_cannot_get_the_message_is_replaced(world, branch, receiver):
    world.pulls = [pull(DRAWN[0], headRefName=branch)]
    assert world.start()["sent_to"] == receiver
    assert [name for name, _ in world.messages] == [receiver]


@pytest.mark.parametrize("handed_in", [[], [finding("fault")]])
def test_without_a_shown_finding_nobody_gets_a_message(world, handed_in):
    world.codex.handed_in, world.codex.proofs = handed_in, {"fault": (PASSED, PASSED)}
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
        {"isCrossRepository": True},
        {"baseRefName": "zoo_coder/other"},
        {"number": NOT_DRAWN},
        {"files": [{"path": path} for path in ("src/nn/zoo/tests/fakes.py", "src/nn/zoo/feed__test.py", "src/nn/zoo/conftest.py", "src/nn/zoo/zoo__AA.md")]},
    ],
    ids=["draft", "from a fork", "other base", "not drawn", "no code"],
)
def test_a_pull_request_that_is_not_due_is_left_alone(world, changes):
    world.pulls = [pull(**{"number": DRAWN[0], **changes})]
    assert world.start()["output_state"] == "nothing_due"
    assert (world.tested, world.messages, world.lines()) == ([], [], [])


def test_each_pull_request_is_tested_once_and_the_lowest_number_first(world):
    others = [pull(number, files=[{"path": "src/nn/zoo/zoo__AA.md"}]) for number in range(DRAWN[-1] + 1, DRAWN[-1] + 41)]
    world.pulls = [pull(DRAWN[1]), pull(DRAWN[0], files=[{"path": "zoo.sh"}]), *others]
    assert world.states(2) == ["tested", "tested"]
    world.pulls[0]["headRefOid"] = "c" * 40
    assert world.states(1) == ["nothing_due"]
    assert world.tested == [(number, "codex") for number in DRAWN[:2]]


def test_while_codex_rests_claude_tests_its_share_and_codex_its_own_afterwards(world):
    claudes = sorted([FOR_CLAUDE[0], FOR_BOTH])
    world.pulls = [pull(number) for number in (*claudes, DRAWN[0])]
    world.now = datetime(2027, 1, 6, 1, 47, tzinfo=UTC)
    assert world.states(3) == ["tested", "tested", "nothing_due"]
    assert world.tested == [(number, "claude") for number in claudes]
    assert [(line["number"], line["tester"]) for line in world.lines()] == world.tested
    assert len(world.messages) == 2 and all("slip-title" in text for _, text in world.messages)
    world.pulls.append(pull(FOR_CLAUDE[1]))
    world.now += timedelta(minutes=2)
    assert world.states(3) == ["tested", "tested", "nothing_due"]
    assert sorted(world.tested[2:]) == sorted([(DRAWN[0], "codex"), (FOR_CLAUDE[1], "claude")])


@pytest.mark.parametrize("cost", [DAY_LIMIT_USD / 2, None], ids=["known", "not known"])
def test_the_limit_holds_for_one_day_in_pacific_time(world, cost):
    world.codex.answer["cost_usd"] = cost
    runs = math.ceil(DAY_LIMIT_USD / (UNKNOWN_COST if cost is None else cost))
    world.pulls = [pull(number) for number in DRAWN[: runs + 1]]
    world.now = datetime(2027, 1, 12, 8, 1, tzinfo=UTC)  # One minute after midnight, Pacific time.
    assert world.states(runs) == ["tested"] * runs
    world.now = datetime(2027, 1, 13, 7, 59, tzinfo=UTC)
    assert world.states(1) == ["over_day_limit"]
    assert len(world.tested) == len(world.lines()) == runs
    world.now += timedelta(minutes=2)
    assert world.states(2) == ["tested", "nothing_due"]


def test_a_line_from_before_there_were_two_testers_counts(world):
    world.start()
    (line,) = world.lines()
    del line["tester"]
    (world.home / ".local/state/NN_logs/test_systems/plain_tester.jsonl").write_text(json.dumps(line) + "\n")
    assert world.states(1) == ["nothing_due"]


def test_a_dry_run_tests_sends_and_saves_nothing(world):
    before = world.files()
    assert world.start("--dry_run")["output_state"] == "planned"
    assert (world.tested, world.messages, world.files()) == ([], [], before)
    assert world.states(1) == ["tested"]


# When something fails.


OTHER = {"codex": "claude", "claude": "codex"}
# How a tester, or the call that runs it, fails, and the state in its own line.
TESTER_FAILURES = {
    "too slow": "error",
    "exits 3": "error",
    "no JSON": "error",
    "no list": "no_result",
    "not a list": "no_result",
    "its proofs can't start": None,
}


@pytest.mark.parametrize("failure", TESTER_FAILURES)
@pytest.mark.parametrize("name", ["codex", "claude"])
def test_a_tester_that_fails_costs_the_other_nothing_and_isnt_tried_again(world, name, failure):
    world.pulls = [pull(FOR_BOTH)]
    tester, works = getattr(world, name), OTHER[name]
    tester.broken, state = failure, TESTER_FAILURES[failure]
    if state:
        tester.handed_in = {"title": "not a list"} if failure == "not a list" else None
    if state == "no_result":
        tester.answer = {"exit_code": 1, "cost_usd": None, "problem": "ITS LIMIT IS USED UP"}
    out = world.start()

    ((receiver, text),) = world.messages
    shown, lost = ("fault", "slip") if works == "codex" else ("slip", "fault")
    assert receiver == "zoo_coder" and f"{shown}-title" in text and f"{lost}-title" not in text
    words = text.replace(str(world.home), "").lower()
    assert works in words and (name in words) == (state is None), "it names the testers that gave a list, and only these"
    lines = {line["tester"]: line for line in world.lines()}
    assert (len(world.lines()), lines[works]["output_state"], lines[works]["sent_to"]) == (2, "tested", "zoo_coder")
    assert (lines[name]["sent_to"], out["shown"], out["sent_to"]) == (None, 1, "zoo_coder")
    if state:
        assert (out["output_state"], lines[name]["output_state"], out["cost_usd"], lines[name]["cost_usd"]) == (state, state, None, None)
        assert lines[name]["reasons"]
    if state == "no_result":
        reasons = "".join(out["reasons"])
        assert name in reasons.lower() and "ITS LIMIT IS USED UP" in reasons
    world.start()
    assert (len(world.tested), len(world.lines()), len(world.messages)) == (2, 2, 1)


def test_a_list_of_a_tester_that_was_stopped_at_its_limit_counts(world):
    world.codex.answer = {"exit_code": 1, "cost_usd": 9, "problem": "ITS LIMIT IS USED UP"}
    out = world.start()
    assert (out["output_state"], out["shown"], len(world.messages)) == ("tested", 1, 1)
    (line,) = world.lines()
    assert line["output_state"] == "tested" and "ITS LIMIT IS USED UP" in "".join(line["reasons"])


@pytest.mark.parametrize("program", ["gh", "fetch", "slow fetch"])
def test_without_the_list_of_pull_requests_or_a_fetch_the_next_run_tries_again(world, program):
    world.broken = program
    assert world.states(1) == ["error"]
    assert (world.tested, world.lines(), world.messages) == ([], [], [])
    world.broken = None
    assert world.states(1) == ["tested"]


@pytest.mark.parametrize("program", ["git", "sync", "slow sync"])
def test_a_pull_request_that_cant_be_prepared_doesnt_hold_up_the_others(world, program):
    world.pulls = [pull(FOR_BOTH)]
    world.broken = program
    assert world.states(1) == ["error"]
    lines = world.lines()
    assert sorted((line["tester"], line["output_state"], line["cost_usd"]) for line in lines) == [("claude", "error", 0), ("codex", "error", 0)]
    assert all(line["number"] == FOR_BOTH and line["reasons"] for line in lines) and world.tested == []
    world.broken = None
    world.pulls.append(pull(next(number for number in DRAWN if number > FOR_BOTH)))
    assert world.states(2) == ["tested", "nothing_due"]
    assert FOR_BOTH not in [number for number, _ in world.tested]


@pytest.mark.parametrize("program", ["send", "slow send"], ids=["refused", "nobody knows whether it arrived"])
def test_findings_that_may_have_reached_nobody_are_an_error_and_stay_in_the_log(world, program):
    world.pulls = [pull(FOR_BOTH)]
    world.broken = program
    assert world.states(2) == ["error", "nothing_due"]
    lines = sorted(world.lines(), key=lambda line: line["tester"])
    assert [(line["output_state"], [one["title"] for one in line["findings"]]) for line in lines] == [("error", ["slip-title"]), ("error", ["fault-title"])]
    assert all(line["reasons"] for line in lines) and len(world.tested) == 2
    if program == "send":
        assert [line["sent_to"] for line in lines] == [None, None]


def test_a_refused_message_is_sent_again_to_wait_for_the_author(world):
    world.broken = "send at once"
    out = world.start()
    assert (out["output_state"], out["sent_to"]) == ("tested", "zoo_coder")
    ((receiver, text),) = world.messages
    assert receiver == "zoo_coder" and "fault-title" in text


def test_a_contract_that_cannot_be_read_is_left_out(world):
    world.broken = "nn-gdocs"
    assert world.states(1) == ["tested"]
    assert world.docs_read
