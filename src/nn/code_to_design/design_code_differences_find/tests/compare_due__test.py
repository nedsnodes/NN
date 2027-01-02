"""Tests of compare_due, a command of design_code_differences_find, written from code_to_design__contract, section 8.

Each test names its row of code_to_design__test_plan. git is real, on a temporary repository. The rest is as in design_code_differences_find__test.py.
"""

from __future__ import annotations

import json
import multiprocessing
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from nn.code_to_design.design_code_differences_find.design_code_differences_find import run_design_code_differences_find
from nn.code_to_design.design_code_differences_find.tests.design_code_differences_find_fakes__common import (
    CODE,
    CONTRACT,
    DESIGN,
    DOCS,
    OTHER_CODE,
    FakeRun,
    Json,
    Zoo,
    compare_due_in_a_process,
    model_answer,
    model_difference,
)

PARK = "src/nn/zoo/zoo_park/"
FEED = PARK + "zoo_feed/zoo_feed.py"
LONG = PARK + "zoo_feed/zoo_long.py"
MIX = PARK + "zoo_feed/zoo_mix.py"
NAP = PARK + "zoo_nap.py"
SWEEP = PARK + "zoo_sweep.sh"
FEED_TEXT = f"first = 1\n{CODE}\n{OTHER_CODE}\n"


def _lines(count: int, name: str = "line") -> str:
    return "".join(f"{name}_{number} = {number}\n" for number in range(count))


@pytest.fixture
def zoo(tmp_path: Path) -> Zoo:
    """Its only program with a section in a contract is zoo_feed."""
    zoo = Zoo(tmp_path)
    zoo.top.mkdir()
    zoo.git("init", "--quiet", "--initial-branch=zoo_branch")
    zoo.commit({"src/nn/__init__.py": "", FEED: FEED_TEXT, LONG: _lines(500), NAP: "nap = 1\n", SWEEP: "echo sweep\n"})
    zoo.docs = {title: DOCS[title] for title in ("zoo_park__contract", "zoo_feed__HLD")}
    return zoo


def _add_sections(zoo: Zoo, *programs: str) -> None:
    zoo.docs["zoo_park__contract"] += "".join(f"\n## {number}. {program}: what it does\n\nIt works.\n" for number, program in enumerate(programs, start=6))


def _check_nothing_due(zoo: Zoo, due: list[str] | None = None) -> None:
    out, fake = zoo.compare_due(model_difference("Needless"))
    assert (out["output_state"], out["program"], out["due"], out["changed"]) == ("nothing_due", None, due or [], False)
    assert (fake.briefs, fake.messages) == ([], [])


def test_the_owner_gets_one_message_and_no_second_until_all_is_answered(zoo: Zoo) -> None:
    """D13"""
    both, code_only = model_difference("Herons"), model_difference("Badgers", design=None, code=OTHER_CODE)
    out, fake = zoo.compare_due(both, code_only)
    expected = {"output_state": "found", "program": "zoo_feed", "lines": None, "due": ["zoo_feed"], "sent_to": "zoo_manager", "cost_usd": 0.3, "changed": True}
    assert {name: out[name] for name in expected} == expected
    assert len(set(out["findings"])) == 2

    [(recipient, text)] = fake.messages
    assert recipient == "zoo_manager"
    places = [f"{FEED}:2", f"{FEED}:3", "zoo_park__contract", "2. zoo_feed: what goes in"]
    rules = ["test_manager", "test_coder", "pull request", "repo", "open pull request", *(f"record_answer {finding_id}" for finding_id in out["findings"])]
    words = [value for sent in (both, code_only) for value in sent.values() if value]
    assert [part for part in [*words, *places, *rules] if part not in text] == []

    [line] = zoo.comparisons()
    assert (line["program"], line["commit"], line["cost_usd"]) == ("zoo_feed", zoo.git("rev-parse", "HEAD"), 0.3)
    assert datetime.fromisoformat(line["compared_at"]) == zoo.now
    assert json.loads(zoo.saved_line(out["findings"][0]))["found_at"] == line["compared_at"]

    zoo.commit({FEED: FEED_TEXT + _lines(450)})
    _check_nothing_due(zoo)
    zoo.answer(out["findings"][0], "declined")
    _check_nothing_due(zoo)
    zoo.answer(out["findings"][1], "code")
    out, fake = zoo.compare_due()
    assert (out["output_state"], out["program"], out["lines"], out["findings"], out["sent_to"]) == ("none_found", "zoo_feed", 450, [], None)
    assert (len(fake.briefs), fake.messages) == (1, [])
    _check_nothing_due(zoo)


@pytest.mark.parametrize(
    ("files", "lines"),
    [
        pytest.param({FEED: FEED_TEXT + _lines(400)}, None, id="400 lines"),
        pytest.param({FEED: FEED_TEXT + _lines(401)}, 401, id="401 lines"),
        pytest.param({LONG: _lines(299) + _lines(201, "other")}, 402, id="201 lines replaced"),
        pytest.param({PARK + "zoo_feed/zoo_sub/zoo_new.py": _lines(401)}, 401, id="a new file"),
        pytest.param({LONG: None}, 500, id="a deleted file"),
        pytest.param({PARK + "zoo_feed/tests/zoo_feed__test.py": _lines(900), NAP: _lines(900)}, None, id="tests and another program"),
    ],
)
def test_a_program_is_due_after_more_than_400_changed_lines(zoo: Zoo, files: dict[str, str | None], lines: int | None) -> None:
    """D14: the first comparison is one by hand"""
    zoo.compare()
    for name in [name for name, text in files.items() if text is None]:
        (zoo.top / name).unlink()
    zoo.commit({name: text for name, text in files.items() if text is not None})
    if lines is None:
        _check_nothing_due(zoo)
    else:
        out, _ = zoo.compare_due()
        assert (out["output_state"], out["program"], out["lines"]) == ("none_found", "zoo_feed", lines)


@pytest.mark.parametrize("options", [("--files", FEED), ("--contract", "zoo_park__contract"), ("--sections", "2")])
def test_a_comparison_with_options_is_not_one_of_the_whole_program(zoo: Zoo, options: tuple[str, ...]) -> None:
    """D14"""
    assert zoo.compare(options=options)[0]["output_state"] == "none_found"
    assert zoo.comparisons() == []


def test_the_lines_of_the_branch_that_was_compared_do_not_count(zoo: Zoo) -> None:
    """D14"""
    zoo.git("switch", "--quiet", "--create", "zoo_work")
    zoo.commit({FEED: FEED_TEXT + _lines(450)})
    zoo.compare()
    zoo.git("switch", "--quiet", "zoo_branch")
    _check_nothing_due(zoo)
    zoo.git("merge", "--quiet", "--squash", "zoo_work")
    zoo.commit({})
    _check_nothing_due(zoo)
    zoo.commit({LONG: _lines(901)})
    out, _ = zoo.compare_due()
    assert (out["output_state"], out["program"], out["lines"]) == ("none_found", "zoo_feed", 401)


def test_a_moved_file_counts_no_lines(zoo: Zoo) -> None:
    """D14"""
    zoo.compare()
    (zoo.top / PARK / "zoo_feed/zoo_sub").mkdir()
    zoo.git("mv", LONG, PARK + "zoo_feed/zoo_sub/zoo_long.py")
    zoo.commit({})
    _check_nothing_due(zoo)


def test_an_unanswered_finding_of_an_earlier_comparison_does_not_block(zoo: Zoo) -> None:
    """D14"""
    assert zoo.compare(model_difference("Herons"))[0]["output_state"] == "found"
    zoo.now += timedelta(hours=1)
    assert zoo.compare()[0]["output_state"] == "none_found"
    zoo.commit({FEED: FEED_TEXT + _lines(401)})
    out, _ = zoo.compare_due()
    assert (out["output_state"], out["program"]) == ("none_found", "zoo_feed")


def test_a_program_is_due_when_git_has_lost_the_commit(zoo: Zoo) -> None:
    """D14"""
    zoo.compare()
    path = zoo.state / "comparisons.jsonl"
    path.write_text(path.read_text(encoding="utf-8").replace(zoo.git("rev-parse", "HEAD"), "1234567890" * 4), encoding="utf-8")
    out, _ = zoo.compare_due()
    assert (out["output_state"], out["program"], out["lines"]) == ("none_found", "zoo_feed", None)


def test_each_due_program_gets_its_turn(zoo: Zoo) -> None:
    """D15"""
    _add_sections(zoo, "zoo_nap", "zoo_sweep")
    for due in (["zoo_feed", "zoo_nap", "zoo_sweep"], ["zoo_nap", "zoo_sweep"], ["zoo_sweep"]):
        out, _ = zoo.compare_due()
        assert (out["output_state"], out["program"], out["due"]) == ("none_found", due[0], due)
    _check_nothing_due(zoo)
    zoo.commit({NAP: "nap = 1\n" + _lines(450), SWEEP: "echo sweep\n" + _lines(500)})
    out, _ = zoo.compare_due()
    assert (out["program"], out["lines"], out["due"]) == ("zoo_sweep", 500, ["zoo_sweep", "zoo_nap"])


def test_a_program_with_code_only_in_subfolders_is_found(zoo: Zoo) -> None:
    """D16"""
    zoo.commit({PARK + "zoo_den/zoo_inner/zoo_dig.py": "dig = 1\n"})
    _add_sections(zoo, "zoo_den")
    out, _ = zoo.compare_due(options=("--dry-run",))
    assert out["due"] == ["zoo_den", "zoo_feed"]


@pytest.mark.parametrize("own_section", [False, True])
def test_a_program_inside_a_larger_one(zoo: Zoo, own_section: bool) -> None:
    """D16: the larger one counts, unless the smaller one has a section that isn't among the larger one's"""
    zoo.commit({MIX: "mix = 1\n"})
    if own_section:
        _add_sections(zoo, "zoo_mix")
    else:
        zoo.docs["zoo_park__contract"] = CONTRACT.replace("zoo_feed: what goes in", "zoo_feed: what goes in, with zoo_mix")
    out, _ = zoo.compare_due(options=("--dry-run",))
    assert out["due"] == (["zoo_mix"] if own_section else ["zoo_feed"])


@pytest.mark.parametrize(
    "record",
    [
        pytest.param({"output_state": "error", "reasons": ["the zoo is closed"]}, id="error"),
        pytest.param(subprocess.TimeoutExpired("mini_agent_start", 25 * 60), id="out of time"),
    ],
)
def test_a_failed_comparison_is_tried_again_after_a_day(zoo: Zoo, record: Json | Exception) -> None:
    """D17"""
    _add_sections(zoo, "zoo_nap")
    out, fake = zoo.compare_due(fake=FakeRun(zoo.docs, record))
    assert (out["output_state"], out["program"], out["findings"], out["sent_to"]) == ("error", "zoo_feed", [], None)
    assert (len(fake.briefs), fake.messages, zoo.comparisons(), zoo.saved()) == (1, [], [], "")

    zoo.now += timedelta(hours=1)
    out, _ = zoo.compare_due()
    assert (out["output_state"], out["program"], out["due"]) == ("none_found", "zoo_nap", ["zoo_nap", "zoo_feed"])
    zoo.now += timedelta(hours=22)
    _check_nothing_due(zoo, due=["zoo_feed"])
    zoo.now += timedelta(hours=2)
    out, _ = zoo.compare_due()
    assert (out["output_state"], out["program"]) == ("none_found", "zoo_feed")
    _check_nothing_due(zoo)


@pytest.mark.parametrize("owner", ["zoo_manager", None])
def test_a_message_that_was_not_sent_goes_out_before_the_next_comparison(zoo: Zoo, owner: str | None) -> None:
    """D18"""
    _add_sections(zoo, "zoo_nap")
    fake = FakeRun(zoo.docs, model_answer(model_difference("Herons")))
    fake.owner, fake.message_exit_code = owner, 1
    first, _ = zoo.compare_due(fake=fake)
    assert (first["output_state"], first["program"], first["sent_to"], first["cost_usd"], first["changed"]) == ("error", "zoo_feed", None, 0.3, True)
    [finding_id] = first["findings"]
    assert json.dumps(DESIGN) in zoo.saved_line(finding_id)

    again, _ = zoo.compare_due(fake=fake)
    assert (again["output_state"], len(fake.briefs), fake.messages) == ("error", 1, [])

    fake.owner, fake.message_exit_code = "aquarium_manager", 0
    sent, _ = zoo.compare_due(fake=fake)
    expected = {"output_state": "message_sent", "program": "zoo_feed", "findings": [finding_id], "sent_to": "aquarium_manager", "changed": True}
    assert {name: sent[name] for name in expected} == expected
    [(recipient, text)] = fake.messages
    assert recipient == "aquarium_manager"
    assert DESIGN in text and CODE in text and f"record_answer {finding_id}" in text
    assert len(fake.briefs) == 1

    out, later = zoo.compare_due()
    assert (out["output_state"], out["program"], later.messages) == ("none_found", "zoo_nap", [])


def test_dry_run_only_names_the_program(zoo: Zoo) -> None:
    """D19"""
    out, fake = zoo.compare_due(model_difference("Herons"), options=("--dry-run",))
    assert (out["output_state"], out["program"], out["due"], out["changed"]) == ("would_compare", "zoo_feed", ["zoo_feed"], False)
    assert (out["dry_run"], fake.briefs, fake.messages, list(zoo.state.rglob("*"))) == (True, [], [], [])


def test_it_compares_the_code_in_NN_wherever_it_is_started(
    zoo: Zoo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """D19"""
    _add_sections(zoo, "zoo_den")
    home = tmp_path / "home"
    (home / ".config/nn-agents").mkdir(parents=True)
    zoo.config.rename(home / ".config/nn-agents/nn-agents.json")
    zoo.top.rename(home / "NN")
    zoo.top.mkdir()  # A worktree with another program, in which the command is started.
    zoo.git("init", "--quiet", "--initial-branch=zoo_branch")
    zoo.commit({"src/nn/__init__.py": "", PARK + "zoo_den.py": "den = 1\n"})
    monkeypatch.chdir(zoo.top)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NN_GDOCS_BIN", "nn-gdocs")
    exit_code = run_design_code_differences_find(["compare_due", "--dry-run"], run=FakeRun(zoo.docs, model_answer()))
    out = json.loads(capsys.readouterr().out)
    assert (exit_code, out["output_state"], out["due"]) == (0, "would_compare", ["zoo_feed"])


def test_a_second_run_at_the_same_time_does_nothing(zoo: Zoo, tmp_path: Path) -> None:
    """D20: the second run is a process that starts and ends while the model of the first one works"""

    def second_run() -> None:
        process = multiprocessing.get_context("spawn").Process(target=compare_due_in_a_process, args=(tmp_path, zoo.docs), daemon=True)
        process.start()
        process.join(timeout=60)
        assert process.exitcode == 0

    first = FakeRun(zoo.docs, model_answer(model_difference("First run")), before_answer=second_run)
    out, _ = zoo.compare_due(fake=first)
    assert (out["output_state"], len(first.messages), len(zoo.comparisons())) == ("found", 1, 1)
    second, briefs, messages = json.loads((tmp_path / "second_run.json").read_text(encoding="utf-8"))
    assert (second["output_state"], briefs, messages) == ("busy", [], [])
