"""Tests of design_code_differences_find, written from code_to_design__contract. Each test names its row of code_to_design__test_plan.

git is real, on a temporary repository. nn-gdocs and the model are fakes. The programs, contracts and findings are made up.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from nn.code_to_design.design_code_differences_find.tests.design_code_differences_find_fakes__common import (
    BOWLS,
    CODE,
    CONTRACT,
    DESIGN,
    DOCS,
    OTHER_CODE,
    OTHER_DESIGN,
    FakeRun,
    Json,
    Zoo,
    answer_at_once,
    compare_at_once,
    model_answer,
    model_difference,
)

PARK = "src/nn/zoo/zoo_park/"
FEED = PARK + "zoo_feed/zoo_feed.py"
NAP = PARK + "zoo_nap.py"
SWEEP = PARK + "zoo_sweep.sh"
CLOCK = "src/nn/zoo/zoo_units/zoo_clock.service"
TWINS = [PARK + "zoo_twin/zoo_door.py", "src/nn/aquarium/zoo_twin.py"]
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

HEADINGS = ["For all commands", "zoo_feed: what goes in", "zoo_feed: what comes out", "zoo_feed_gate: the door", "Bowls"]
HERONS = model_difference("Herons")


def _line(quote: str, text: str = FEED_THIRD) -> int:
    return text[: text.index(quote)].count("\n") + 1


def _titles(out: Json) -> set[str]:
    return {finding["title"] for finding in out["findings"]}


def _marks(fake: FakeRun) -> set[str]:
    [brief] = fake.briefs
    return set(re.findall(r"mark_\w+", brief))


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
    both, code_only = model_difference("Herons", code=three_lines), model_difference("Snacks", design=None, code=last_two_lines)
    out, fake = zoo.compare(both, code_only)
    assert fake.messages == []

    assert (out["output_state"], out["dropped"], out["cost_usd"]) == ("found", 0, 0.3)
    compared = out["compared"]
    assert (compared["files"], compared["contract"], compared["hld"], compared["left_out"]) == ([FEED], "zoo_park__contract", "zoo_feed__HLD", [])
    assert [str(number) for number in compared["sections"]] == ["2", "3"]

    for named in ("test_manager", "test_coder", "pull request", r"\brepo", "open pull request"):  # Who may not see the findings, and where they may not go.
        assert re.search(named, out["what_to_do"])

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
        assert len([line for line in out["what_to_do"].splitlines() if re.search(rf"record_answer {finding['id']}\b", line)]) == 1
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
        pytest.param("zoo_twin", (), None, None, id="two places with the name"),
    ],
)
def test_which_files_are_compared(zoo: Zoo, program: str, options: tuple[str, ...], compared: list[str] | None, marks: set[str] | None) -> None:
    """D12"""
    zoo.write({SWEEP: "echo mark_sweep\n", NAP: "nap = 1  # mark_nap\n", CLOCK: "[Unit]\nDescription=mark_clock\n", **dict.fromkeys(TWINS, "twin = 1\n")})
    out, fake = zoo.compare(program=program, options=(*options, "--contract", "zoo_park__contract", "--sections", "1"))
    if compared is None:
        assert (out["output_state"], fake.briefs) == ("error", [])
        if program == "zoo_twin":
            assert [text for text in ("zoo_park/zoo_twin", "aquarium/zoo_twin", "--files") if text not in " ".join(out["reasons"])] == []
    else:
        assert (sorted(out["compared"]["files"]), _marks(fake)) == (compared, marks)


@pytest.mark.parametrize(
    ("options", "contract", "mark"),
    [
        ((), "zoo_park__contract", "mark_goes_in"),
        (("--contract", "zoo__contract"), "zoo__contract", "mark_whole_zoo"),
        (("--files", FEED, CLOCK), "zoo__contract", "mark_whole_zoo"),
    ],
)
def test_which_contract_is_used(zoo: Zoo, options: tuple[str, ...], contract: str, mark: str) -> None:
    """D3"""
    zoo.write({CLOCK: "[Unit]\n"})
    out, fake = zoo.compare(options=options)
    assert (out["output_state"], out["compared"]["contract"]) == ("none_found", contract)
    assert mark in fake.briefs[0]


@pytest.mark.parametrize(
    ("docs", "options"),
    [
        pytest.param({"zoo_feed__HLD": DOCS["zoo_feed__HLD"], "aquarium__contract": CONTRACT}, (), id="none"),
        pytest.param({**DOCS, "zoo_park__contract#2": CONTRACT}, (), id="two with the title"),
        pytest.param({**DOCS, "zoo__contract#2": DOCS["zoo__contract"]}, ("--contract", "zoo__contract"), id="two with the title in --contract"),
    ],
)
def test_no_contract_or_several_with_its_title_is_an_error(zoo: Zoo, docs: dict[str, str], options: tuple[str, ...]) -> None:
    """D3"""
    zoo.docs = docs
    out, fake = zoo.compare(model_difference("Herons"), options=options)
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
    out, fake = zoo.compare(model_difference("Herons"), program=program, options=options)
    assert (out["output_state"], fake.briefs) == ("error", [])
    reasons = " ".join(out["reasons"])
    assert [text for text in [*named, *HEADINGS] if text not in reasons] == []


def test_what_is_over_a_limit_is_named(zoo: Zoo) -> None:
    """D5"""
    long = "mark_bowls " * 5100
    zoo.docs["zoo_park__contract"] = CONTRACT.replace(BOWLS, long)
    straw = "mark_import " * 4100
    zoo.write({"src/nn/zoo/zoo_bowls.py": f'def bowl_fill(count: int) -> str:\n    return """{straw}"""\n'})
    out, fake = zoo.compare()
    assert not {"mark_bowls", "mark_import"} & _marks(fake)
    section, imported = sorted(out["compared"]["left_out"], key=lambda left_out: -left_out["words"])
    assert re.search(r"\b5\b|Bowls", section["what"])
    assert 5100 <= section["words"] <= 5103  # The three words of its heading may count too.
    assert re.search("zoo_bowls|bowl_fill", imported["what"])
    assert 4100 <= imported["words"] <= 4110  # The code around the text counts too.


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
        model_difference("Other spaces", design="the  herons\n   eat at\tdawn", code='second   =\n "herons  at dusk"'),
        model_difference("No such design", design=invented),
        model_difference("Design words as code", code=DESIGN),
        model_difference("Code words as design", design=CODE),
        model_difference("No quote", design=None, code=None),
        model_difference("In a section that the model didn't get", design="The gate stays shut."),
        model_difference("Only design", code=None),
        model_difference("Only in the HLD", design="Hungry animals bite."),
        model_difference("Whole lines", design=snack_design, code=snack_code),
    )
    findings = {finding["title"]: finding for finding in out["findings"]}
    assert (set(findings), out["dropped"]) == ({"Other spaces", "Only design", "Only in the HLD", "Whole lines"}, 5)
    spaces, hld, whole = findings["Other spaces"], findings["Only in the HLD"], findings["Whole lines"]
    assert spaces["code_at"] == f"{FEED}:{_line(CODE)}"
    assert spaces["design_at"]["doc"] == "zoo_park__contract" and "zoo_feed: what goes in" in spaces["design_at"]["heading"]
    assert hld["design_at"]["doc"] == "zoo_feed__HLD" and "Why" in hld["design_at"]["heading"]
    assert whole["code_at"] == f"{FEED}:{longer_lines.count(chr(10)) + 1}"
    assert whole["design_at"]["doc"] == "zoo_park__contract" and "zoo_feed: what comes out" in whole["design_at"]["heading"]

    out, _ = zoo.compare(model_difference("No such design", design=invented))
    assert (out["output_state"], out["dropped"]) == ("none_found", 1)


@pytest.mark.parametrize(
    ("answers", "dropped"),
    [(["declined"], {"Both", "Code only"}), (["code"], set()), (["declined", "code"], set())],
)
def test_findings_that_were_answered(zoo: Zoo, answers: list[str], dropped: set[str]) -> None:
    """D7, and D11: a later answer takes the place of the earlier one"""
    first, _ = zoo.compare(model_difference("Both"), model_difference("Code only", design=None))
    for finding in first["findings"]:
        for answer in answers:
            zoo.answer(finding["id"], answer)
    again = [
        model_difference("Both", design=DESIGN.replace(" ", "\n  "), code=CODE.replace(" ", "  ")),
        model_difference("Code only", design=None),
        model_difference("Both, other code", code=OTHER_CODE),
        model_difference("Both, other design", design=OTHER_DESIGN),
    ]
    out, _ = zoo.compare(*again)
    assert (_titles(out), out["dropped"]) == ({sent["title"] for sent in again} - dropped, len(dropped))


@pytest.mark.parametrize(
    "record",
    [
        pytest.param({"output_state": "error", "reasons": ["the zoo is closed"]}, id="error"),
        pytest.param({"output_state": "unparsed_answer", "cost_usd": 0.3, "reasons": ["no JSON"]}, id="unparsed_answer"),
        pytest.param(model_answer(model_difference("Herons"), {"title": "Only a title"}, model_difference("Badgers")), id="one difference in the wrong form"),
        pytest.param({"output_state": "answered", "cost_usd": 0.3, "answer": {"output_state": "compared"}}, id="no differences"),
        pytest.param({**model_answer(HERONS), "answer": {"output_state": "error", "differences": [HERONS]}}, id="not compared"),
        pytest.param(model_answer({name: value for name, value in HERONS.items() if name != "design"}), id="no design"),
        pytest.param(model_answer({name: value for name, value in HERONS.items() if name != "code"}), id="no code"),
        pytest.param(subprocess.TimeoutExpired("mini_agent_start", 25 * 60), id="out of time"),
    ],
)
def test_a_failed_comparison_is_an_error(zoo: Zoo, record: Json | Exception) -> None:
    """D8"""
    zoo.compare(model_difference("Earlier"))
    before = (zoo.saved(), zoo.comparisons())
    assert before[0] and len(before[1]) == 1
    fake = FakeRun(zoo.docs, record)
    out = zoo.start(["compare", "zoo_feed"], fake)
    assert (out["output_state"], len(fake.briefs)) == ("error", 1)
    assert (zoo.saved(), zoo.comparisons()) == before


def test_dry_run_starts_no_model_and_saves_nothing(zoo: Zoo) -> None:
    """D9"""
    out, fake = zoo.compare(model_difference("Herons"), options=("--dry-run",))
    assert (out["output_state"], out["dry_run"], fake.briefs, zoo.saved(), zoo.comparisons()) == ("would_compare", True, [], "", [])
    assert out["words"] > 0


def test_nothing_is_lost_when_runs_meet(zoo: Zoo, tmp_path: Path) -> None:
    """D10: the runs are processes. They wait for each other, the compare runs until just before the model answers."""
    first, _ = zoo.compare(*[model_difference(f"First {number}") for number in range(20)])
    first_ids = [finding["id"] for finding in first["findings"]]
    processes = multiprocessing.get_context("spawn")  # A fork can deadlock, because pytest-xdist has threads.
    meet = processes.Barrier(8, timeout=30)

    runs = [
        processes.Process(target=target, args=(tmp_path, meet, run, first_ids), daemon=True) for target in (compare_at_once, answer_at_once) for run in range(4)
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
    soft_break = DESIGN.replace("herons eat", "herons\u2028eat")  # A soft line break of a Google Doc, which some readers of lines take for an end of line.
    zoo.docs["zoo_park__contract"] = CONTRACT.replace(DESIGN, soft_break)
    found, _ = zoo.compare(model_difference("Herons", design=soft_break), model_difference("Badgers", design=OTHER_DESIGN, code=OTHER_CODE))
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
    assert zoo.compare()[0]["output_state"] == "none_found"
