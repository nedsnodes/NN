"""Tests of design_code_differences_find, written from code_to_design__contract. Each test names its row of code_to_design__test_plan.

git is real, on a temporary repository. nn-gdocs and the model are fakes. The programs, contracts and findings are made up.
"""

from __future__ import annotations

import contextlib
import io
import json
import multiprocessing
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from multiprocessing.synchronize import Barrier
from pathlib import Path
from typing import Any

import pytest

from nn.code_to_design.design_code_differences_find.design_code_differences_find import (
    DesignCodeDifferencesPaths,
    run_design_code_differences_find,
)

Json = dict[str, Any]

PARK = "src/nn/zoo/zoo_park/"
FEED = PARK + "zoo_feed/zoo_feed.py"
NAP = PARK + "zoo_nap.py"
SWEEP = PARK + "zoo_sweep.sh"
CLOCK = "src/nn/zoo/zoo_units/zoo_clock.service"
FEED_START = '''"""Feeds the animals. mark_code"""

from nn.zoo.zoo_bowls import bowl_fill


def feed() -> list[str]:
    first = "otters at noon"
    second = "herons at dawn"
    third = "badgers at night"
    return [first, second, third, bowl_fill(1)]
'''
FEED_SECOND = FEED_START.replace("herons at dawn", "herons at dusk")
FEED_THIRD = FEED_SECOND.replace("bowl_fill(1)", "bowl_fill(2)")
FILES = {
    "src/nn/__init__.py": "",
    "src/nn/zoo/zoo_bowls.py": 'def bowl_fill(count: int) -> str:\n    return f"mark_import {count}"\n',
    FEED: FEED_START,
    PARK + "zoo_feed/tests/zoo_feed__test.py": "# mark_test_folder\n",
    PARK + "zoo_feed/zoo_side__test.py": "# mark_test_file\n",
    PARK + "zoo_feed/conftest.py": "# mark_conftest\n",
    NAP: "nap = 1\n",
}

LATE = '''"""mark_uncommitted"""

from nn.zoo.zoo_shed import zoo_tools as shed
from nn_gdocs.zoo_signs import sign_read


def late() -> list[str]:
    return [sign_read(), shed.rake_lend()]
'''

BOWLS = "Bowls are round. mark_bowls"
CONTRACT = f"""Covers: the zoo's park

## 1. For all commands

Every command prints JSON.

## 2. zoo_feed: what goes in

mark_goes_in

The otters eat at noon, and the herons eat at dawn. The bowls are those of section 5.

## 3. zoo_feed: what comes out

Badgers eat at night. mark_comes_out

## 4. zoo_feed_gate: the door

The gate stays shut. mark_gate

## 5. Bowls

{BOWLS}
"""
HEADINGS = ["For all commands", "zoo_feed: what goes in", "zoo_feed: what comes out", "zoo_feed_gate: the door", "Bowls"]
DOCS = {
    "zoo_park__contract": CONTRACT,
    "zoo__contract": "The whole zoo.\n\n## 1. zoo_feed: in the whole zoo\n\nThe zoo feeds its animals. mark_whole_zoo\n",
    "zoo_feed__HLD": "## Why\n\nHungry animals bite. mark_hld\n",
}

DESIGN = "the herons eat at dawn"
OTHER_DESIGN = "Badgers eat at night."
CODE = 'second = "herons at dusk"'
OTHER_CODE = 'third = "badgers at night"'


def _difference(title: str, design: str | None = DESIGN, code: str | None = CODE) -> Json:
    return {"title": title, "difference": f"{title}: the sides differ", "case": f"{title}: at each meal", "design": design, "code": code}


def _answered(*differences: Json) -> Json:
    return {"output_state": "answered", "cost_usd": 0.3, "answer": {"output_state": "compared", "differences": list(differences)}}


def _line(quote: str, text: str = FEED_THIRD) -> int:
    return text[: text.index(quote)].count("\n") + 1


def _titles(out: Json) -> set[str]:
    return {finding["title"] for finding in out["findings"]}


def _marks(fake: FakeRun) -> set[str]:
    [brief] = fake.briefs
    return set(re.findall(r"mark_\w+", brief))


class FakeRun:
    """Takes the place of subprocess.run: passes git on, answers for nn-gdocs from docs, and for the model with record, which may be an exception."""

    def __init__(self, docs: dict[str, str], record: Json | Exception, before_answer: Callable[[], object] | None = None):
        self.docs = docs
        self.record = record
        self.before_answer = before_answer
        self.briefs: list[str] = []
        self.unknown: list[list[str]] = []

    def __call__(self, command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        command = [str(part) for part in command]
        if Path(command[0]).name == "git":
            return subprocess.run(command, check=kwargs.pop("check", False), **kwargs)
        if "nn.agent_systems.mini_agents.mini_agent_start" in command:
            exit_code, answer = self._model(command)
        else:
            exit_code, answer = self._gdocs(command)
        stdout: str | bytes = json.dumps(answer)
        if not (kwargs.get("text") or kwargs.get("encoding") or kwargs.get("universal_newlines")):
            stdout = json.dumps(answer).encode()
        if exit_code and kwargs.get("check"):
            raise subprocess.CalledProcessError(exit_code, command, stdout, stdout[:0])
        return subprocess.CompletedProcess(command, exit_code, stdout, stdout[:0])

    def _model(self, command: list[str]) -> tuple[int, Json]:
        options = dict(part.split("=", 1) for part in command if part.startswith("--") and "=" in part)
        self.briefs.append(Path(options["--brief-file"]).read_text(encoding="utf-8"))
        if self.before_answer:
            self.before_answer()
        if isinstance(self.record, Exception):
            raise self.record
        Path(options["--answer-file"]).write_text(json.dumps(self.record), encoding="utf-8")
        return (0 if self.record["output_state"] == "answered" else 2), self.record

    def _gdocs(self, command: list[str]) -> tuple[int, Json]:
        if "list-folder" in command and "zoo_folder" in command:
            return 0, {"files": [{"id": f"id_of_{name}", "name": name} for name in self.docs]}
        if "read" in command:
            for name, text in self.docs.items():
                if f"id_of_{name}" in command:
                    return 0, {"text": text}
        self.unknown.append(command)
        return 2, {"output_state": "error", "reasons": ["the fake doesn't know this command"]}


class Zoo:
    """A worktree, the docs in Drive, and the state folder of the commands."""

    def __init__(self, folder: Path):
        self.top = folder / "repo"
        self.state = folder / "state"
        self.config = folder / "nn-agents.json"
        if not self.config.exists():  # The processes of D10 share one.
            self.config.write_text('{"folder_id": "zoo_folder"}', encoding="utf-8")
        self.docs = dict(DOCS)

    def write(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            (self.top / name).parent.mkdir(parents=True, exist_ok=True)
            (self.top / name).write_text(text, encoding="utf-8")

    def start(self, arguments: list[str], fake: FakeRun) -> Json:
        paths = DesignCodeDifferencesPaths(repo=self.top, config=self.config, state_folder=self.state)
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exit_code = run_design_code_differences_find(arguments, paths, fake)
        out: Json = json.loads(stdout.getvalue())
        assert not fake.unknown
        failed = out["output_state"] == "error"
        assert (exit_code, bool(out["reasons"])) == ((2, True) if failed else (0, False)), out
        if arguments[0] == "compare":
            assert stderr.getvalue() or not failed
            found = out["output_state"] == "found"
            assert (bool(out["findings"]), bool(out["what_to_do"]), out["changed"]) == (found, found, found), out
        return out

    def compare(self, *differences: Json, options: tuple[str, ...] = (), program: str = "zoo_feed") -> tuple[Json, FakeRun]:
        fake = FakeRun(self.docs, _answered(*differences))
        return self.start(["compare", program, *options], fake), fake

    def answer(self, finding_id: str, answer: str, reason: str = "seen at lunch", case_happened: str = "yes") -> Json:
        arguments = ["record_answer", finding_id, answer, "--case_happened", case_happened, "--reason", reason]
        return self.start(arguments, FakeRun(self.docs, _answered()))

    def saved(self) -> str:
        path = self.state / "findings.jsonl"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def saved_line(self, finding_id: str) -> str:
        [line] = [line for line in self.saved().splitlines() if f'"{finding_id}"' in line]
        return line

    def saved_values(self, finding_id: str) -> set[str]:
        return set(re.findall(r':\s*"([^"]*)"', self.saved_line(finding_id)))


@pytest.fixture(scope="session")
def first_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    top = tmp_path_factory.mktemp("first") / "repo"
    for name, text in FILES.items():
        (top / name).parent.mkdir(parents=True, exist_ok=True)
        (top / name).write_text(text, encoding="utf-8")

    def git(*arguments: str, day: str = "2026-03-01") -> None:
        noon = f"{day}T12:00:00+00:00"
        environment = {**os.environ, "GIT_AUTHOR_DATE": noon, "GIT_COMMITTER_DATE": noon}
        command = ["git", "-c", "user.name=zoo", "-c", "user.email=zoo@example.com", *arguments]
        subprocess.run(command, cwd=top, env=environment, check=True, capture_output=True)

    git("init", "--quiet", "--initial-branch=zoo_branch")
    git("add", "--all")
    git("commit", "--quiet", "--message", "Open the zoo")
    for text, title, day in [(FEED_SECOND, "Feed the herons later", "2026-03-05"), (FEED_THIRD, "Fill two bowls", "2026-03-09")]:
        (top / FEED).write_text(text, encoding="utf-8")
        git("commit", "--quiet", "--all", "--message", title, day=day)
    return top


@pytest.fixture
def zoo(first_repo: Path, tmp_path: Path) -> Zoo:
    shutil.copytree(first_repo, tmp_path / "repo")
    return Zoo(tmp_path)


def test_compare_the_usual_way(zoo: Zoo) -> None:
    """D1"""
    added = "SNACKS = 3"
    (zoo.top / FEED).write_text(FEED_THIRD + added + "\n", encoding="utf-8")
    # The middle one of the three quoted lines is from the second commit, and the line below them from the third.
    three_lines = FEED_THIRD[FEED_THIRD.index("first =") : FEED_THIRD.index("    return")].strip()
    last_two_lines = "return [first, second, third, bowl_fill(2)]\n" + added
    both, code_only = _difference("Herons", code=three_lines), _difference("Snacks", design=None, code=last_two_lines)
    out, _ = zoo.compare(both, code_only)

    assert (out["output_state"], out["dropped"], out["cost_usd"]) == ("found", 0, 0.3)
    compared = out["compared"]
    assert (compared["files"], compared["contract"], compared["hld"], compared["left_out"]) == ([FEED], "zoo_park__contract", "zoo_feed__HLD", [])
    assert [str(number) for number in compared["sections"]] == ["2", "3"]
    assert "record_answer" in out["what_to_do"]

    findings = {finding["title"]: finding for finding in out["findings"]}
    assert set(findings) == {"Herons", "Snacks"}
    for sent in (both, code_only):
        assert {name: findings[sent["title"]][name] for name in sent} == sent
    herons, snacks = findings["Herons"], findings["Snacks"]
    assert herons["design_at"]["doc"] == "zoo_park__contract"
    assert "2. zoo_feed: what goes in" in herons["design_at"]["heading"]
    assert herons["code_at"] == f"{FEED}:{_line('first =')}"
    changed = json.dumps(herons["code_changed"])
    assert "2026-03-05" in changed and "Feed the herons later" in changed
    assert (snacks["design_at"], snacks["code_at"], snacks["code_changed"]) == (None, f"{FEED}:{_line('return [')}", None)

    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=zoo.top, check=True, capture_output=True, text=True).stdout.strip()
    assert herons["id"] != snacks["id"]
    for finding in (herons, snacks):
        assert re.fullmatch(r"F\d+", finding["id"])
        line = zoo.saved_line(finding["id"])
        for value in (finding["title"], finding["difference"], finding["case"], finding["code"], "zoo_feed", "zoo_park__contract", head):
            assert json.dumps(value) in line


def test_what_the_model_gets(zoo: Zoo) -> None:
    """D2"""
    zoo.write(
        {
            PARK + "zoo_feed/zoo_open.sh": "echo mark_shell\n",
            PARK + "zoo_feed/.venv/lib/zoo_dependency.py": "# mark_venv\n",
            PARK + "zoo_feed/zoo_sub/zoo_late.py": LATE,
            "src/nn/tools/gdocs_tools/nn_gdocs/src/nn_gdocs/zoo_signs.py": 'def sign_read() -> str:\n    return "mark_gdocs_import"\n',
            "src/nn/zoo/zoo_shed/zoo_tools.py": 'def rake_lend() -> str:\n    return "mark_module_import"\n',
        }
    )
    _, fake = zoo.compare()
    code = {"mark_code", "mark_shell", "mark_uncommitted", "mark_import", "mark_gdocs_import", "mark_module_import"}
    assert _marks(fake) == code | {"mark_hld", "mark_goes_in", "mark_comes_out", "mark_bowls"}


@pytest.mark.parametrize(
    ("program", "options", "compared", "marks"),
    [
        pytest.param("zoo_sweep", (), [SWEEP], {"mark_sweep"}, id="one .sh file"),
        pytest.param("zoo_part_two", ("--files", NAP, CLOCK), [NAP, CLOCK], {"mark_nap", "mark_clock"}, id="--files"),
        pytest.param("zoo_part_two", ("--files", NAP, PARK + "zoo_gone.py"), None, None, id="a file that isn't there"),
    ],
)
def test_which_files_are_compared(zoo: Zoo, program: str, options: tuple[str, ...], compared: list[str] | None, marks: set[str] | None) -> None:
    """D12"""
    zoo.write({SWEEP: "echo mark_sweep\n", NAP: "nap = 1  # mark_nap\n", CLOCK: "[Unit]\nDescription=mark_clock\n"})
    out, fake = zoo.compare(program=program, options=(*options, "--contract", "zoo_park__contract", "--sections", "1"))
    if compared is None:
        assert (out["output_state"], fake.briefs) == ("error", [])
    else:
        assert (sorted(out["compared"]["files"]), _marks(fake)) == (compared, marks)


@pytest.mark.parametrize(
    ("options", "contract", "mark"),
    [((), "zoo_park__contract", "mark_goes_in"), (("--contract", "zoo__contract"), "zoo__contract", "mark_whole_zoo")],
)
def test_which_contract_is_used(zoo: Zoo, options: tuple[str, ...], contract: str, mark: str) -> None:
    """D3"""
    out, fake = zoo.compare(options=options)
    assert (out["output_state"], out["compared"]["contract"]) == ("none_found", contract)
    assert mark in fake.briefs[0]


def test_no_contract_is_an_error(zoo: Zoo) -> None:
    """D3"""
    zoo.docs = {"zoo_feed__HLD": DOCS["zoo_feed__HLD"], "aquarium__contract": CONTRACT}
    out, fake = zoo.compare(_difference("Herons"))
    assert (out["output_state"], fake.briefs) == ("error", [])
    assert "--contract" in " ".join(out["reasons"])


def test_sections_takes_exactly_those(zoo: Zoo) -> None:
    """D4"""
    out, fake = zoo.compare(options=("--sections", "3", "4"))
    assert [str(number) for number in out["compared"]["sections"]] == ["3", "4"]
    marks = set(re.findall(r"mark_\w+", fake.briefs[0]))
    assert {"mark_comes_out", "mark_gate"} <= marks and not {"mark_goes_in", "mark_bowls"} & marks


@pytest.mark.parametrize(
    ("program", "options", "named"),
    [("zoo_feed", ("--sections", "3", "77"), []), ("zoo_nap", (), ["--sections"])],
)
def test_sections_that_are_not_there(zoo: Zoo, program: str, options: tuple[str, ...], named: list[str]) -> None:
    """D4"""
    out, fake = zoo.compare(_difference("Herons"), program=program, options=options)
    assert (out["output_state"], fake.briefs) == ("error", [])
    reasons = " ".join(out["reasons"])
    assert [text for text in [*named, *HEADINGS] if text not in reasons] == []


def test_a_section_over_the_limit_is_named(zoo: Zoo) -> None:
    """D5"""
    long = "mark_bowls " * 5100
    zoo.docs["zoo_park__contract"] = CONTRACT.replace(BOWLS, long)
    out, fake = zoo.compare()
    assert "mark_bowls" not in fake.briefs[0]
    [left_out] = out["compared"]["left_out"]
    assert re.search(r"\b5\b|Bowls", left_out["what"])
    assert 5100 <= left_out["words"] <= 5103  # The three words of its heading may count too.


def test_which_findings_are_dropped(zoo: Zoo) -> None:
    """D6"""
    invented = "the pandas eat at tea time"
    # Each of the two quotes also stands earlier, as the end of one longer line and as the start of another.
    snack_code, snack_design = "snacks = 1", "Sparrows eat crumbs"
    longer_lines = FEED_THIRD + "more_snacks = 1\nsnacks = 12\n"
    zoo.write({FEED: longer_lines + snack_code + "\n"})
    contract = CONTRACT.replace("mark_goes_in", f"At noon, {snack_design}\n\n{snack_design} and seeds.")
    zoo.docs["zoo_park__contract"] = contract.replace("Badgers eat at night. mark_comes_out", f"{OTHER_DESIGN}\n\n{snack_design}")
    out, _ = zoo.compare(
        _difference("Other spaces", design="the  herons\n   eat at\tdawn", code='second   =\n "herons  at dusk"'),
        _difference("No such design", design=invented),
        _difference("Design words as code", code=DESIGN),
        _difference("Code words as design", design=CODE),
        _difference("No quote", design=None, code=None),
        _difference("Only design", code=None),
        _difference("Only in the HLD", design="Hungry animals bite."),
        _difference("Whole lines", design=snack_design, code=snack_code),
    )
    findings = {finding["title"]: finding for finding in out["findings"]}
    assert (set(findings), out["dropped"]) == ({"Other spaces", "Only design", "Only in the HLD", "Whole lines"}, 4)
    spaces, hld, whole = findings["Other spaces"], findings["Only in the HLD"], findings["Whole lines"]
    assert spaces["code_at"] == f"{FEED}:{_line(CODE)}"
    assert spaces["design_at"]["doc"] == "zoo_park__contract" and "zoo_feed: what goes in" in spaces["design_at"]["heading"]
    assert hld["design_at"]["doc"] == "zoo_feed__HLD" and "Why" in hld["design_at"]["heading"]
    assert whole["code_at"] == f"{FEED}:{longer_lines.count(chr(10)) + 1}"
    assert whole["design_at"]["doc"] == "zoo_park__contract" and "zoo_feed: what comes out" in whole["design_at"]["heading"]

    out, _ = zoo.compare(_difference("No such design", design=invented))
    assert (out["output_state"], out["dropped"]) == ("none_found", 1)


@pytest.mark.parametrize(
    ("answers", "dropped"),
    [(["declined"], {"Both", "Code only"}), (["code"], set()), (["declined", "code"], set())],
)
def test_findings_that_were_answered(zoo: Zoo, answers: list[str], dropped: set[str]) -> None:
    """D7, and D11: a later answer takes the place of the earlier one"""
    first, _ = zoo.compare(_difference("Both"), _difference("Code only", design=None))
    for finding in first["findings"]:
        for answer in answers:
            zoo.answer(finding["id"], answer)
    again = [
        _difference("Both", design=DESIGN.replace(" ", "\n  "), code=CODE.replace(" ", "  ")),
        _difference("Code only", design=None),
        _difference("Both, other code", code=OTHER_CODE),
        _difference("Both, other design", design=OTHER_DESIGN),
    ]
    out, _ = zoo.compare(*again)
    assert (_titles(out), out["dropped"]) == ({sent["title"] for sent in again} - dropped, len(dropped))


@pytest.mark.parametrize(
    "record",
    [
        pytest.param({"output_state": "error", "reasons": ["the zoo is closed"]}, id="error"),
        pytest.param({"output_state": "unparsed_answer", "cost_usd": 0.3, "reasons": ["no JSON"]}, id="unparsed_answer"),
        pytest.param(_answered(_difference("Herons"), {"title": "Only a title"}, _difference("Badgers")), id="one difference in the wrong form"),
        pytest.param({"output_state": "answered", "cost_usd": 0.3, "answer": {"output_state": "compared"}}, id="no differences"),
        pytest.param(subprocess.TimeoutExpired("mini_agent_start", 25 * 60), id="out of time"),
    ],
)
def test_a_failed_comparison_is_an_error(zoo: Zoo, record: Json | Exception) -> None:
    """D8"""
    zoo.compare(_difference("Earlier"))
    before = zoo.saved()
    assert before
    fake = FakeRun(zoo.docs, record)
    out = zoo.start(["compare", "zoo_feed"], fake)
    assert (out["output_state"], len(fake.briefs)) == ("error", 1)
    assert zoo.saved() == before


def test_dry_run_starts_no_model_and_saves_nothing(zoo: Zoo) -> None:
    """D9"""
    out, fake = zoo.compare(_difference("Herons"), options=("--dry-run",))
    assert (out["output_state"], out["dry_run"], fake.briefs, zoo.saved()) == ("would_compare", True, [], "")
    assert out["words"] > 0


def _compare_at_once(folder: Path, meet: Barrier, run: int, _first_ids: list[str]) -> None:
    zoo = Zoo(folder)
    fake = FakeRun(zoo.docs, _answered(*[_difference(f"Run {run} finding {number}") for number in range(5)]), before_answer=meet.wait)
    out = zoo.start(["compare", "zoo_feed"], fake)
    (folder / f"out_{run}.json").write_text(json.dumps(out), encoding="utf-8")


def _answer_at_once(folder: Path, meet: Barrier, run: int, first_ids: list[str]) -> None:
    zoo = Zoo(folder)
    meet.wait()
    for finding_id in first_ids[run::4]:
        assert zoo.answer(finding_id, "design", reason=f"reason for {finding_id}")["output_state"] == "recorded"


def test_nothing_is_lost_when_runs_meet(zoo: Zoo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pytestconfig: pytest.Config) -> None:
    """D10: the runs are processes. They wait for each other, the compare runs until just before the model answers."""
    first, _ = zoo.compare(*[_difference(f"First {number}") for number in range(20)])
    first_ids = [finding["id"] for finding in first["findings"]]
    monkeypatch.syspath_prepend(pytestconfig.rootpath)  # pytest names this module by its path from there, and the new processes import it.
    processes = multiprocessing.get_context("spawn")  # A fork can deadlock, because pytest-xdist has threads.
    meet = processes.Barrier(8, timeout=30)

    runs = [
        processes.Process(target=target, args=(tmp_path, meet, run, first_ids), daemon=True)
        for target in (_compare_at_once, _answer_at_once)
        for run in range(4)
    ]
    for process in runs:
        process.start()
    for process in runs:
        process.join(timeout=60)
    assert [process.exitcode for process in runs] == [0] * 8

    outs = [json.loads((tmp_path / f"out_{run}.json").read_text(encoding="utf-8")) for run in range(4)]
    new = [finding for out in outs for finding in out["findings"]]
    assert len(new) == 20
    assert len({*first_ids, *(finding["id"] for finding in new)}) == 40
    for finding in new:
        assert json.dumps(finding["title"]) in zoo.saved_line(finding["id"])
    for finding_id in first_ids:
        assert json.dumps(f"reason for {finding_id}") in zoo.saved_line(finding_id)


def test_record_answer(zoo: Zoo) -> None:
    """D11"""
    found, _ = zoo.compare(_difference("Herons"), _difference("Badgers", design=OTHER_DESIGN, code=OTHER_CODE))
    herons, badgers = (finding["id"] for finding in found["findings"])
    zoo.answer(badgers, "code", reason="the badgers' own reason")
    badgers_line = zoo.saved_line(badgers)

    out = zoo.answer(herons, "code", reason="the earlier reason", case_happened="not_checked")
    expected = {"output_state": "recorded", "id": herons, "answer": "code", "case_happened": "not_checked", "changed": True, "reasons": []}
    assert {name: out.get(name) for name in expected} == expected
    earlier, later = {"code", "not_checked", "the earlier reason"}, {"design", "no", "the later reason"}
    assert earlier <= zoo.saved_values(herons)

    assert zoo.answer(herons, "design", reason="the later reason", case_happened="no")["changed"] is True
    values = zoo.saved_values(herons)
    assert later <= values and not earlier & values
    assert zoo.saved_line(badgers) == badgers_line

    before = zoo.saved()
    out = zoo.answer(herons, "design", reason="the later reason", case_happened="no")
    assert (out["output_state"], out["changed"], zoo.saved()) == ("recorded", False, before)

    out = zoo.answer("F987654", "code")
    assert (out["output_state"], out["changed"]) == ("error", False)
    assert zoo.saved() == before
