"""Tests of glossary_conflict_check through its command, with fakes for nn-gdocs and for the mini-agent."""

import io
import json
import re
import subprocess

import pytest

from nn.pinfo.glossaries.glossary_conflict_check.glossary_conflict_check import main

HEAD = "| Term | Meaning |\n| --- | --- |\n"
# The rows are e1 to e3 here and e4 in the second glossary.
FIRST = (
    f"## Reviews\n{HEAD}| cold_read | A review by a new reader. |\n| gate, #gate | A stop before the merge. |\n\n"
    f"## Kitchen\n{HEAD}| cold_read | A look into the fridge. |\n"
)
SECOND = f"## sea\\_side\n{HEAD}| wave | Agents that start together. |\n"
READ_1 = ("cold_read", "A review by a new reader.")
GATE_2 = ("gate, #gate", "A stop before the merge.")
READ_3 = ("cold_read", "A look into the fridge.")
WAVE_4 = ("wave", "Agents that start together.")
ROWS = {"e1": READ_1, "e2": GATE_2, "e3": READ_3, "e4": WAVE_4}


def conflict(*pair, verdict="same_thing", **changes):
    return {"pair": list(pair), "verdict": verdict, "what_goes_wrong": f"{pair} go wrong.", "fix": f"Fix {pair}."} | changes


def answered(*conflicts, cost=0.25):
    return {"output_state": "answered", "cost_usd": cost, "answer": {"output_state": "answered", "conflicts": list(conflicts)}}


def without(one, field):
    return {name: value for name, value in one.items() if name != field}


TIMED_OUT = {"output_state": "error", "reasons": ["timed out"]}


def pairs_of(result):
    """The two entries of each listed conflict, as names and meaning. No order of the two is promised."""
    return [{(", ".join(entry["names"]), entry["meaning"]) for entry in one["entries"]} for one in result["conflicts"]]


def assert_brief_holds(brief, rows):
    """The brief lists exactly these entries, each with all its names and its meaning."""
    entries = dict(re.findall(r"^(e\d+):(.*)$", brief, re.MULTILINE))
    assert set(entries) == set(rows)
    for entry, (names, meaning) in rows.items():
        assert meaning in entries[entry]
        assert set(names.split(", ")) <= set(re.findall(r"[#\w]+", entries[entry].replace(meaning, "")))


class Tool:
    def __init__(self, folder, capsys):
        self.home, self.capsys = folder / "home", capsys
        self.home.mkdir()
        self.paths = {}
        for name, text in {"apples": FIRST, "pears": SECOND, "rowless": "## Empty\nNo table here.\n"}.items():
            self.paths[name] = str(folder / f"{name}.md")
            (folder / f"{name}.md").write_text(text, encoding="utf-8")
        self.live_text = FIRST
        self.answers = []  # what the mini-agent gives, one for each try
        self.doc_reads, self.given = [], []  # given holds all the text that the mini-agent got, one for each try
        self.briefs = []  # the briefs alone

    def nn_gdocs(self, command, **_):
        self.doc_reads.append(command)
        return subprocess.CompletedProcess(command, 0, json.dumps({"text": self.live_text}), "")

    def job_runner(self, _setup, pack, brief, **_):
        self.given.append(pack.text + brief)
        self.briefs.append(brief)
        return self.answers[len(self.given) - 1]

    def run(self, *options, files=(), stdin=""):
        arguments = [word for name in files for word in ("--file", self.paths[name])]
        code = main([*arguments, *options], stdin=io.StringIO(stdin), home=self.home, runner=self.nn_gdocs, job_runner=self.job_runner)
        return code, json.loads(self.capsys.readouterr().out)


@pytest.fixture
def tool(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "elsewhere"))  # so that a mistake can't reach the real one
    return Tool(tmp_path, capsys)


def test_a_file_and_stdin_are_compared_together_and_each_conflict_shows_its_two_entries(tool):
    conflicts = [
        conflict("e1", "e3", verdict="two_meanings"),
        conflict("e4", "e1", verdict="same_thing"),
        conflict("e2", "e4", verdict="contradiction"),
        conflict("e1", "e2", verdict="easily_confused"),
    ]
    tool.answers = [answered(*conflicts)]
    code, result = tool.run("--file", "-", files=["apples"], stdin=SECOND)
    assert (code, result["output_state"], result["cost_usd"]) == (1, "conflicts_listed", 0.25)
    assert pairs_of(result) == [{READ_1, READ_3}, {WAVE_4, READ_1}, {GATE_2, WAVE_4}, {READ_1, GATE_2}]
    for shown, one in zip(result["conflicts"], conflicts, strict=True):
        assert [shown[field] for field in ("verdict", "what_goes_wrong", "fix")] == [one[field] for field in ("verdict", "what_goes_wrong", "fix")]
    places = {entry["meaning"]: entry["place"] for one in result["conflicts"] for entry in one["entries"]}
    for (_, meaning), file, section in ((READ_1, "apples", "Reviews"), (READ_3, "apples", "Kitchen"), (WAVE_4, "stdin", "sea_side")):
        assert file in places[meaning] and section in places[meaning]
    [brief] = tool.briefs
    assert_brief_holds(brief, ROWS)
    assert tool.doc_reads == []


def test_without_a_file_it_reads_the_live_glossary_with_its_suggestions_accepted(tool):
    tool.live_text = FIRST.replace("A stop before", "A stop [-SUGGESTED_DEL:before][+SUGGESTED_INS:after]")
    tool.answers = [answered(conflict("e1", "e2"))]
    code, result = tool.run()
    assert code == 1 and result["warnings"] == [] and len(tool.doc_reads) == 1
    assert pairs_of(result) == [{READ_1, ("gate, #gate", "A stop after the merge.")}]


def test_a_dry_run_runs_no_model(tool):
    code, result = tool.run("--dry_run", files=["apples"])
    assert (code, result["output_state"], tool.given) == (0, "planned", [])


@pytest.mark.parametrize(
    ("terms", "chosen", "listed"),
    [
        pytest.param(["cold_read"], {"e1", "e3"}, [{READ_1, GATE_2}, {READ_3, WAVE_4}, {READ_1, READ_3}], id="a name in two rows"),
        pytest.param(["#gate", "wave"], {"e2", "e4"}, [{READ_1, GATE_2}, {READ_3, WAVE_4}, {GATE_2, WAVE_4}], id="two terms"),
    ],
)
def test_term_compares_the_named_entries_with_all_and_lists_only_their_conflicts(tool, terms, chosen, listed):
    tool.answers = [answered(conflict("e1", "e2"), conflict("e3", "e4"), conflict("e2", "e4"), conflict("e1", "e3"))]
    code, result = tool.run(*(word for term in terms for word in ("--term", term)), files=["apples", "pears"])
    assert code == 1 and pairs_of(result) == listed
    tool.answers.append(answered())
    tool.run(files=["apples", "pears"])
    limited, unlimited = tool.briefs
    assert_brief_holds(limited, ROWS)
    only_in_limited = set(limited.splitlines()) - set(unlimited.splitlines())
    assert set(re.findall(r"\be\d+\b", "\n".join(only_in_limited))) == chosen


@pytest.mark.parametrize(
    ("files", "options", "named"),
    [
        pytest.param(["apples"], ["--term", "cold_read", "--term", "zebra_term"], "zebra_term", id="unknown term"),
        pytest.param(["apples", "rowless"], [], "rowless", id="file without a row"),
    ],
)
def test_an_unknown_term_or_a_file_without_rows_is_an_error_that_names_it(tool, files, options, named):
    code, result = tool.run(*options, files=files)
    assert (code, result["output_state"], tool.given) == (2, "error", [])
    assert named in " ".join(result["reasons"])


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param(answered(conflict("e1", "e2"), conflict("e2", "e2")), id="one entry twice"),
        pytest.param(answered(conflict("e1", "e2"), conflict("e1", "e4")), id="an unknown entry"),
        pytest.param(answered(conflict("e1", "e2"), conflict("e1")), id="one ID"),
        pytest.param(answered(conflict("e1", "e2"), conflict("e1", "e2", "e3")), id="three IDs"),
        pytest.param(answered(conflict("e1", "e2"), conflict("e1", "e3", verdict="unsure")), id="an unknown verdict"),
        pytest.param(answered(conflict("e1", "e2"), without(conflict("e1", "e3"), "what_goes_wrong")), id="no what_goes_wrong"),
        pytest.param(answered(conflict("e1", "e2"), conflict("e1", "e3", fix="")), id="an empty fix"),
        pytest.param({"output_state": "answered", "cost_usd": 0.25, "answer": {"output_state": "answered"}}, id="no conflicts field"),
        pytest.param({"output_state": "answered", "cost_usd": 0.25, "answer": {"output_state": "error", "conflicts": []}}, id="the answer is an error"),
        pytest.param({"output_state": "error", "cost_usd": 0.25, "reasons": ["not signed in"]}, id="no answer"),
    ],
)
def test_two_unusable_answers_are_an_error_and_never_clean(tool, bad):
    tool.answers = [bad, bad | {"cost_usd": 0.5}]
    code, result = tool.run(files=["apples"])
    assert (code, result["output_state"], len(tool.given)) == (2, "error", 2)
    assert result["cost_usd"] == pytest.approx(0.75)


def test_a_good_second_answer_counts_and_the_cost_includes_both_tries(tool):
    tool.answers = [answered(conflict("e1", "e9")), answered(cost=0.5)]
    code, result = tool.run(files=["apples"])
    assert (code, result["output_state"], result["conflicts"], len(tool.given)) == (0, "clean", [], 2)
    assert result["cost_usd"] == pytest.approx(0.75)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(TIMED_OUT, answered(), id="a good second try after a timeout"),
        pytest.param(answered(conflict("e1", "e9")), without(answered(), "cost_usd"), id="a good second try of unknown cost"),
        pytest.param(TIMED_OUT, TIMED_OUT, id="two timeouts"),
    ],
)
def test_the_cost_is_null_if_the_cost_of_any_try_is_unknown(tool, first, second):
    tool.answers = [first, second]
    _, result = tool.run(files=["apples"])
    assert len(tool.given) == 2 and result["cost_usd"] is None


def test_a_table_whose_first_column_is_not_term_has_no_entries_but_later_tables_of_terms_count(tool, tmp_path):
    other = "| Glossary | Contains |\n| --- | --- |\n| fruit_list | Names of fruit. |\n\n"
    path = tmp_path / "mixed.md"
    path.write_text(f"## Overview\n{other}{HEAD}| tide | One. |\n\n## Sea\n{HEAD}| reef | Two. |\n", encoding="utf-8")
    tool.paths["mixed"] = str(path)
    tool.answers = [answered()]
    code, result = tool.run(files=["mixed"])
    assert (code, result["own_terms"]) == (0, {"mixed, Overview": 1, "mixed, Sea": 1})
    [brief] = tool.briefs
    assert_brief_holds(brief, {"e1": ("tide", "One."), "e2": ("reef", "Two.")})


def test_own_terms_counts_the_entries_of_each_section_whose_first_name_is_unmarked(tool, tmp_path):
    plums = f"## Common\n{HEAD}| tide, #tide | One. |\n| #reef, reef | Two. |\n| shell | Three. |\n\n## Marked\n{HEAD}| #sand | Four. |\n| $salt | Five. |\n| __foam | Six. |\n"
    figs = f"## Common\n{HEAD}| crab | Seven. |\n"
    for name, text in {"plums": plums, "figs": figs}.items():
        path = tmp_path / f"{name}.md"
        path.write_text(text, encoding="utf-8")
        tool.paths[name] = str(path)
    tool.answers = [answered()]
    planned, ordinary = tool.run("--dry_run", files=["plums", "figs"]), tool.run(files=["plums", "figs"])
    assert (planned[0], ordinary[0]) == (0, 0)
    assert planned[1]["own_terms"] == ordinary[1]["own_terms"] == {"plums, Common": 2, "figs, Common": 1}
