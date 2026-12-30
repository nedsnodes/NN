"""Tests of prose_review__contract, section 4, through the command and the fakes that the contract names."""

import copy
import io
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from nn.common.tests.claude_output__common import claude_output
from nn.pinfo.prose_review.glossary_definition_check.glossary_definition_check import main
from nn.pinfo.prose_review.tests.glossaries_list__common import small_glossary, tables
from nn.pinfo.prose_review.tests.live_glossary__common import LINKS_AND_MARKS, MARKS, nn_gdocs_result

REPO = next(parent for parent in Path(__file__).resolve().parents if (parent / "pyproject.toml").exists())
GLOSSARY_ID = "1tG8WskFXqxwjaNfmX0qbEeUDJixIcfXAnY7zp1RS-cA"
READERS = {"claude-": "claude", "gpt-": "codex", "gemini-": "agy"}  # by the start of the model's name
EVERY_READER = ("agy", "claude", "codex")
NO_ANSWER = {"output_state": "error", "reasons": ["it is not signed in"]}
NO_FOLDER = OSError(28, "No space left on device")
UNPARSED_ANSWER = {"output_state": "unparsed_answer", "reasons": ["the answer is not a JSON object"], "result": "Sorry, no.", "cost_usd": 0.1, "wall_s": 1}
ROWS = {
    "cold_read": "A review by a reader who sees only the text.",
    "cold_read_tier": "How thorough such a review is.",
    "#live": "The user approved it and it is running.",
    "$cost": "What a job takes in dollars.",
    "__HLD": "A page that says how something works.",
    "deep_check": "A check that starts with a cold_read.",
    "cosmetic_change, #cosmetic_change": "A change to layout only.",
    "last_one": "It stands at the end of the first table.",
}
SECOND_TABLE = {"further_down": "It stands in a table of its own."}
WORDINGS = ["Only the layout changes.", "No word changes its meaning.", "The page looks different and says the same."]


def glossary(rows, second_table=SECOND_TABLE):
    return small_glossary(rows, second_table)


def without_empty_lines(text):
    return "\n".join(line for line in text.split("\n") if line.strip())


def case(term, definition=None, *, new=False, examples=2, **more):
    """An object of CASES. The first half of its examples is covered. new gives the term names, as one without a row needs."""
    made = {"term": term, "examples": [{"example": f"Example {n} of {term}", "covered": n * 2 <= examples} for n in range(1, examples + 1)]}
    if definition:
        made["definition"] = definition
    if new:
        made["names"] = [term]
    return made | more


def fillers(count):
    return [case(f"filler_{n}", f"The meaning of number {n}.", new=True) for n in range(count)]


def read_examples(brief):
    """The brief's examples by id."""
    return {match[1]: json.loads(match[2]) for match in re.finditer(r"^(\d+): (\{.*\})$", brief, re.MULTILINE)}


def meaning_in(brief, term):
    """What the glossary in the brief says of a term."""
    rows = re.findall(r"^\| (.+?) \| (.+) \|$", brief, re.MULTILINE)
    return next((meaning for names, meaning in rows if term in re.split(r"[,\s]+", names)), "nothing")


def entry_of(reader, term, meaning):
    """What a reader says of a term by default. It shows the reader and the wording that it saw."""
    return {
        "term": term,
        "explained": f"{reader} explains: {meaning}",
        "two_meanings": [{"words": f"{reader} doubts: {meaning}", "meanings": ["one thing", "another"]}],
        "confused_with": [{"entry": "deep_check", "why": f"{reader} mixes up: {meaning}"}],
    }


def definition_of(term, meaning, *, answered_by=EVERY_READER, wrong_answers=0, examples=()):
    """The object of definitions for one tested wording, when the readers say what entry_of gives."""
    entries = {reader: entry_of(reader, term, meaning) for reader in answered_by}
    by_reader = {field: {reader: entry[field] for reader, entry in entries.items()} for field in ("explained", "two_meanings", "confused_with")}
    return {"term": term, "definition": meaning, "answered_by": sorted(answered_by), "wrong_answers": wrong_answers, "examples": list(examples), **by_reader}


def example_of(one, number, *, wrong=(), unclear=()):
    """The object in examples for the example with this number, counted from 1. unclear holds readers, which say what Tool gives."""
    shown = one["examples"][number - 1]
    return {**shown, "wrong_readers": sorted(wrong), "unclear": [{"reader": reader, "text": f"{reader} is unsure."} for reader in sorted(unclear)]}


class Tool:
    """Runs the command with fakes. By default each reader answers everything right.

    wrong and unclear hold (reader, text of an example), or (reader, text of an example, wording that the reader saw).
    changes holds what a reader gives instead, by reader: a record, an exception that its job raises, or a function that changes its answer and may
    return a record.
    """

    def __init__(self, tmp_path, capsys):
        self.folder, self.home, self.capsys = tmp_path, tmp_path / "home", capsys
        self.home.mkdir()
        self.text = glossary(ROWS)
        self.nn_gdocs_answer = None  # instead of the glossary: what the process gives, or an exception
        self.more_glossaries = {}  # by ID: what nn-gdocs gives for the glossaries besides NN_glossary
        self.wrong, self.unclear, self.changes = set(), set(), {}
        self.costs = dict.fromkeys(EVERY_READER, 0.1)  # a reader that isn't in it gives no cost_usd
        self.right = {}
        self.calls, self.packs = [], []  # calls holds (brief, reader)
        self.running = self.most_running = 0
        self.wait_s = 0
        self.lock = threading.Lock()

    def nn_gdocs(self, cmd, **kwargs):
        assert [str(word) for word in cmd[:4]] == [str(self.home / ".local/share/nn-gdocs-venv/bin/nn-gdocs"), "--account", "claude", "read"]
        assert kwargs["timeout"] == 120
        if cmd[4] in self.more_glossaries:
            assert cmd[5:] == LINKS_AND_MARKS
            return nn_gdocs_result(cmd, self.more_glossaries[cmd[4]])
        assert cmd[4:] == [GLOSSARY_ID, *MARKS]
        if isinstance(self.nn_gdocs_answer, Exception):
            raise self.nn_gdocs_answer
        return self.nn_gdocs_answer or subprocess.CompletedProcess(cmd, 0, json.dumps({"text": self.text, "title": "NN Glossary"}), "")

    def job_runner(self, setup, pack, brief, *, cwd, pack_dir):
        [reader] = [name for start, name in READERS.items() if setup.model.startswith(start)]
        with self.lock:
            self.calls.append((brief, reader))
            self.packs.append(pack.text)
            self.running += 1
            self.most_running = max(self.most_running, self.running)
        time.sleep(self.wait_s)
        with self.lock:
            self.running -= 1
        answer = {"output_state": "answered", "entries": [], "answers": []}
        for key, shown in read_examples(brief).items():
            term, example = shown["term"], shown["example"]
            meaning = meaning_in(brief, term)
            if term not in [entry["term"] for entry in answer["entries"]]:
                answer["entries"].append(entry_of(reader, term, meaning))
            marks = {(reader, example), (reader, example, meaning)}
            covered = self.right[term, example] != bool(marks & self.wrong)
            answer["answers"].append({"id": key, "covered": covered, "unclear": f"{reader} is unsure." if marks & self.unclear else None})
        change = self.changes.get(reader)
        instead = change(answer) if callable(change) else change
        if isinstance(instead, Exception):
            raise instead
        if isinstance(instead, dict) and "output_state" in instead:
            return copy.deepcopy(instead)
        cost = {"cost_usd": self.costs[reader]} if reader in self.costs else {}
        return {"output_state": "answered", "answer": answer, "result": json.dumps(answer), "wall_s": 1, **cost}

    def run_text(self, text, *options):
        """Runs the command with this text as CASES, from stdin."""
        return self.start("-", *options, stdin=text)

    def run(self, *cases, options=(), from_stdin=False):
        self.right = {(one["term"], shown["example"]): shown["covered"] for one in cases for shown in one["examples"]}
        if from_stdin:
            return self.run_text(json.dumps(cases), *options)
        path = self.folder / "cases.json"
        path.write_text(json.dumps(cases), encoding="utf-8")
        return self.start(str(path), *options)

    def start(self, cases, *options, stdin=""):
        self.calls, self.packs = [], []
        code = main(["--cases", cases, *options], stdin=io.StringIO(stdin), home=self.home, runner=self.nn_gdocs, job_runner=self.job_runner)
        shown = self.capsys.readouterr()
        assert "Traceback" not in shown.err
        result = json.loads(shown.out)
        assert result["output_state"] == {0: "planned" if "--dry_run" in options else "clean", 1: "findings_listed", 2: "error"}[code], result
        if code == 2:
            assert result["reasons"] and all(isinstance(reason, str) and reason for reason in result["reasons"])
        for one in result.get("definitions", []):  # the contract promises no order of the readers
            one["answered_by"].sort()
            for example in one["examples"]:
                example["wrong_readers"].sort()
                example["unclear"].sort(key=lambda said: said["reader"])
        return code, result

    def plan(self, *cases):
        """The briefs of a dry run."""
        code, result = self.run(*cases, options=["--dry_run"])
        assert code == 0 and self.calls == [] and result["dry_run"] is True
        assert (result["terms"], result["examples"]) == (len(cases), sum(len(one["examples"]) for one in cases))
        return result["briefs"]


@pytest.fixture
def tool(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "elsewhere"))  # so that a mistake can't reach the real one
    return Tool(tmp_path, capsys)


# A lost answer is never a pass


@pytest.mark.parametrize(
    ("reader", "change"),
    [
        pytest.param("claude", NO_ANSWER, id="an error"),
        pytest.param("agy", NO_FOLDER, id="its folder can't be made"),
        pytest.param("codex", {"output_state": "answered", "answer": "", "result": "", "cost_usd": 0.1, "wall_s": 1}, id="an empty text"),
        pytest.param("agy", {"output_state": "answered", "answer": None, "result": "", "cost_usd": 0.1, "wall_s": 1}, id="null"),
        pytest.param("codex", UNPARSED_ANSWER, id="unparsed answer"),
        pytest.param("claude", lambda answer: answer["answers"].pop(), id="leaves out an id"),
        pytest.param("codex", lambda answer: answer["answers"].append(answer["answers"][0]), id="repeats an id"),
        pytest.param("agy", lambda answer: answer["answers"].append(answer["answers"][0] | {"id": "99"}), id="invents an id"),
        pytest.param("claude", lambda answer: answer["answers"][0].update(id=1), id="an id is a number"),
        pytest.param("codex", lambda answer: answer["answers"][0].pop("unclear"), id="unclear is missing"),
        pytest.param("agy", lambda answer: answer["answers"][0].update(unclear=False), id="unclear is no text"),
        pytest.param("claude", lambda answer: answer["answers"][0].update(covered="yes"), id="covered is a text"),
        pytest.param("codex", lambda answer: answer["answers"][0].pop("covered"), id="covered is missing"),
        pytest.param("agy", lambda answer: answer["answers"][0].update(note="x"), id="an unknown field in an item"),
        pytest.param("claude", lambda answer: answer.update(answers="all covered"), id="answers is a text"),
        pytest.param("codex", lambda answer: answer.pop("answers"), id="answers is missing"),
        pytest.param("agy", lambda answer: answer["entries"].pop(), id="leaves out a term"),
        pytest.param("claude", lambda answer: answer["entries"].append(answer["entries"][0]), id="repeats a term"),
        pytest.param("codex", lambda answer: answer["entries"].append(answer["entries"][0] | {"term": "deep_check"}), id="invents a term"),
        pytest.param("agy", lambda answer: answer["entries"][0].pop("explained"), id="explained is missing"),
        pytest.param("claude", lambda answer: answer["entries"][0].update(explained="  "), id="explained is only spaces"),
    ],
)
def test_a_lost_answer_is_never_a_pass_and_costs_nothing_else(tool, reader, change):
    others = [name for name in EVERY_READER if name != reader]
    tool.changes = {reader: change}
    tool.wrong = {(others[0], "Example 1 of #live")}
    live = case("#live")
    code, result = tool.run(live, case("cold_read"))
    assert code == 2 and len(tool.calls) == 3
    assert result["definitions"] == [
        definition_of("#live", ROWS["#live"], answered_by=others, wrong_answers=1, examples=[example_of(live, 1, wrong=others[:1])]),
        definition_of("cold_read", ROWS["cold_read"], answered_by=others),
    ]
    reasons = " ".join(result["reasons"])
    assert [word for word in (reader, "#live", "cold_read") if word not in reasons] == []
    assert change is not NO_ANSWER or NO_ANSWER["reasons"][0] in reasons
    assert change is not NO_FOLDER or NO_FOLDER.strerror in reasons


@pytest.mark.parametrize("has_temporary_folders", [True, False], ids=["error records", "no reader's folder can be made"])
def test_without_any_answer_the_exit_is_2(tool, monkeypatch, has_temporary_folders):
    if has_temporary_folders:
        tool.changes = dict.fromkeys(EVERY_READER, NO_ANSWER)
    else:
        monkeypatch.setattr(tempfile, "tempdir", str(tool.folder / "missing"))
    code, result = tool.run(case("#live"))
    assert code == 2 and result["definitions"] == [definition_of("#live", ROWS["#live"], answered_by=[])]


def test_reasons_says_which_batch_to_run_again(tool):
    tool.changes = {"codex": lambda answer: NO_ANSWER if len(answer["entries"]) == 1 else None}  # only in the second batch
    code, result = tool.run(*fillers(9))
    reasons = " ".join(result["reasons"])
    assert code == 2 and set(re.findall(r"filler_\d", reasons)) == {"filler_8"} and "prose_review_system_manager" in reasons


def test_reasons_says_which_wording_to_run_again(tool):
    tool.changes = {"agy": lambda answer: NO_ANSWER if WORDINGS[1] in answer["entries"][0]["explained"] else None}
    code, result = tool.run(case("cosmetic_change", wordings=WORDINGS))
    reasons = " ".join(result["reasons"])
    assert code == 2 and "definition" in reasons and (WORDINGS[1] in reasons or re.search(r"\b(2|2nd|second)\b", reasons))
    assert WORDINGS[0] not in reasons and WORDINGS[2] not in reasons
    assert result["definitions"] == [
        definition_of("cosmetic_change", wording, answered_by=("claude", "codex") if wording == WORDINGS[1] else EVERY_READER) for wording in WORDINGS
    ]


def test_a_mistake_in_a_side_answer_never_makes_a_reader_fail(tool):
    good = {"words": "running", "meanings": ["in use", "moving fast"]}
    six = [{"words": f"phrase {n}", "meanings": ["one", "two", "three"][: 3 if n == 4 else 2]} for n in (4, 2, 6, 1, 5, 3)]

    def claude(answer):
        answer["entries"][0]["two_meanings"] = [good, {"words": "approved", "meanings": ["agreed to"]}, {"meanings": ["one", "two"]}, "user"]

    def codex(answer):
        del answer["entries"][0]["confused_with"]

    def agy(answer):
        answer["entries"][0].update(two_meanings=six, confused_with="none")

    tool.changes = {"claude": claude, "codex": codex, "agy": agy}
    code, result = tool.run(case("#live"))
    [tested] = result["definitions"]
    assert code == 0 and tested["answered_by"] == list(EVERY_READER)
    assert tested["two_meanings"] == {"claude": [good], "codex": entry_of("codex", "#live", ROWS["#live"])["two_meanings"], "agy": six}
    assert tested["confused_with"] == {"claude": entry_of("claude", "#live", ROWS["#live"])["confused_with"], "codex": [], "agy": []}
    warnings = " ".join(result["warnings"])
    assert [word for word in (*EVERY_READER, "#live") if word not in warnings] == []


# What a reader gets


@pytest.mark.parametrize(
    ("one", "row"),
    [
        pytest.param(case("#live"), {}, id="no wording"),
        pytest.param(
            case("#cosmetic_change", "Only the layout\nchanges."), {"cosmetic_change, #cosmetic_change": "Only the layout changes."}, id="a new wording"
        ),
        pytest.param(case("topic", "It is new here.", names=["topic", "#topic"]), {"topic, #topic": "It is new here."}, id="a new term"),
        pytest.param(case("walrus_tusk", "It is new here.", new=True), {"walrus_tusk": "It is new here."}, id="a new term named in a table without terms"),
    ],
)
def test_the_readers_get_the_whole_glossary_with_the_new_wording_in_it(tool, one, row):
    [brief] = tool.plan(one)
    assert without_empty_lines(glossary(ROWS | row)) in without_empty_lines(brief)  # a new term's row is the last one of the first table
    old = [ROWS[names] for names in row if names in ROWS]
    assert [meaning for meaning in old if meaning in brief] == [] and all(brief.count(meaning) == 1 for meaning in row.values())


@pytest.mark.parametrize(
    ("one", "place", "row"),
    [
        pytest.param(case("walrus_whisker", "It is long."), "walrus__glossary", {"walrus_whisker": "It is long."}, id="a new wording"),
        pytest.param(
            case("topic", "It is new here.", new=True, glossary="walrus__glossary"), "walrus__glossary", {"topic": "It is new here."}, id="a new term"
        ),
        pytest.param(case("topic", "It is new here.", new=True), "NN_glossary", {"topic": "It is new here."}, id="a new term without the field glossary"),
    ],
)
def test_the_readers_get_all_glossaries_with_the_new_wording_in_its_own(tool, three_glossaries, one, place, row):
    rows = {"NN_glossary": [ROWS, SECOND_TABLE], **{name: tables(name) for name in ("walrus__glossary", "heron__glossary")}}
    rows[place][0] = rows[place][0] | row  # a new term's row is the last one of the first table
    parts = [part for name, both in rows.items() for part in ([] if name == "NN_glossary" else [f"# {name}"]) + [small_glossary(*both)]]
    [brief] = tool.plan(one)
    assert without_empty_lines("\n".join(parts)) in without_empty_lines(brief)
    [(name, new)] = row.items()
    assert brief.count(f"| {name} |") == brief.count(new) == 1 and (name == "topic" or tables(place)[0][name] not in brief)


def test_both_batches_have_all_new_wordings_and_none_of_the_old_ones(tool):
    first, second = ({names: f"The new meaning of {names}." for names in table} for table in (ROWS, SECOND_TABLE))
    briefs = tool.plan(*(case(names.split(", ")[0], meaning) for names, meaning in (first | second).items()))
    assert len(briefs) == 2
    for brief in briefs:
        assert without_empty_lines(glossary(first, second)) in without_empty_lines(brief)
        assert [meaning for meaning in (*ROWS.values(), *SECOND_TABLE.values()) if meaning in brief] == []


def test_the_readers_get_the_examples_unchanged_and_no_right_answer(tool):
    cases = [case("#live", examples=6), case("new_topic", "It is new here.", new=True)]
    cases[0]["examples"][0]["example"] = text = 'It says "done",\nand links to [[some_page]].'
    briefs = tool.plan(*cases)
    assert [shown["example"] for shown in read_examples(briefs[0]).values()].count(text) == 1
    turned_around = copy.deepcopy(cases)
    for shown in (shown for one in turned_around for shown in one["examples"]):
        shown["covered"] = not shown["covered"]
    assert tool.plan(*turned_around) == briefs
    assert tool.run(*cases)[0] == 0 and {brief for brief, _ in tool.calls} == set(briefs)
    rules = [line for line in (REPO / "AGENTS.md").read_text(encoding="utf-8").splitlines() if len(line) > 30]
    assert [line for line in rules for given in (*briefs, *tool.packs) if line in given] == []


def test_a_reader_of_one_wording_gets_no_hint_of_the_others(tool):
    briefs = tool.plan(case("cosmetic_change", wordings=WORDINGS))
    # The brief of a wording that is given alone can't show another one.
    assert briefs == [brief for wording in WORDINGS for brief in tool.plan(case("cosmetic_change", wording))]
    rows = [f"| cosmetic_change, #cosmetic_change | {wording} |" for wording in WORDINGS]
    assert len({brief.replace(row, "THE ROW") for brief, row in zip(briefs, rows, strict=True)}) == 1


def test_how_the_glossary_is_read(tool):
    rows = {
        "small_change, #small_change": "A change to [[some_page]] only.",
        "edited": "It is [-SUGGESTED_DEL:never ]read[+SUGGESTED_INS: often] and kept.",
        "linked": "Read[+SUGGESTED_INS: [[other_page]] and then] this.",
        "with_links": "Read [the page](https://example.com/a), [+SUGGESTED_LINK:[that one](https://example.com/b)] or [-SUGGESTED_LINK:this one].",
        "[-SUGGESTED_DEL:old_page]": "It is gone from here.",
        "kept_page,\x0b#kept\x0b__kept": "It stays\x0bas it is.",
    }
    tool.text = glossary(ROWS | rows)
    [brief] = tool.plan(case("#small_change"), case("edited"), case("linked"), case("with_links"), case("further_down"))
    lines = brief.split("\n")
    for line in (
        "| small_change, #small_change | A change to some_page only. |",
        "| edited | It is read often and kept. |",
        "| linked | Read other_page and then this. |",
        "| with_links | Read the page, that one or this one. |",
    ):
        assert lines.count(line) == 1
    assert "It is gone from here." not in brief and "SUGGESTED_" not in brief
    for name in ("kept_page", "#kept", "__kept"):
        [brief] = tool.plan(case(name, "Nobody changes it."))
        shown = " ".join(brief.split())  # how a brief shows a line break between names isn't promised
        assert re.search(r"\| kept_page, ?#kept,? __kept \| Nobody changes it\. \|", shown) and "It stays" not in shown


# Batches


@pytest.mark.parametrize(
    ("cases", "batches"),
    [(fillers(8), 1), (fillers(9), 2), ([case("#live", wordings=[*WORDINGS, "It is in use.", "People rely on it."])], 5)],
    ids=["8 terms", "9 terms", "5 wordings"],
)
def test_each_batch_goes_once_to_each_reader_and_at_most_ten_run_at_once(tool, cases, batches):
    tool.wait_s = 0.05
    code, result = tool.run(*cases)
    briefs = {brief for brief, _ in tool.calls}
    assert code == 0 and len(briefs) == batches and 1 < tool.most_running <= 10
    assert sorted(tool.calls) == sorted((brief, reader) for brief in briefs for reader in EVERY_READER)
    assert (result["terms"], result["examples"]) == (len(cases), 2 * len(cases))
    for brief in briefs:
        given = read_examples(brief)
        assert list(given) == [str(number) for number in range(1, len(given) + 1)]
    assert len({shown["example"] for brief in briefs for shown in read_examples(brief).values()}) == 2 * len(cases)


def test_the_examples_are_shuffled_in_the_same_way_each_time(tool):
    one = case("#live", examples=10)
    [brief] = tool.plan(one)
    assert tool.plan(one) == [brief]
    shown = [shown["example"] for shown in read_examples(brief).values()]
    given = [shown["example"] for shown in one["examples"]]
    assert shown != given and sorted(shown) == sorted(given)


# Results


@pytest.mark.parametrize("from_stdin", [False, True])
def test_all_answers_right_and_nothing_unclear_is_clean(tool, from_stdin):
    tool.changes = {"codex": lambda answer: answer["answers"][0].update(unclear="")}  # it counts as null
    code, result = tool.run(case("#live"), case("cold_read", examples=4), from_stdin=from_stdin)
    assert code == 0 and (result["terms"], result["examples"]) == (2, 6)
    assert result["cost_usd"] == pytest.approx(0.3) and result["cost_unknown"] == [] and result["warnings"] == []
    assert result["definitions"] == [definition_of(term, ROWS[term]) for term in ("#live", "cold_read")]


def test_wrong_answers_are_listed_under_their_term_in_the_order_of_cases(tool):
    tool.wrong = {("codex", "Example 9 of #live"), ("claude", "Example 2 of #live"), ("agy", "Example 2 of #live")}
    live = case("#live", examples=10)
    code, result = tool.run(live, case("cold_read"))
    listed = [example_of(live, 2, wrong=["agy", "claude"]), example_of(live, 9, wrong=["codex"])]
    assert code == 1
    assert result["definitions"] == [definition_of("#live", ROWS["#live"], wrong_answers=3, examples=listed), definition_of("cold_read", ROWS["cold_read"])]


@pytest.mark.parametrize(("wrong", "unclear"), [(["codex"], []), ([], ["agy"])], ids=["a wrong answer", "an unclear example"])
def test_one_wrong_answer_or_one_unclear_example_is_a_finding(tool, wrong, unclear):
    live = case("#live")
    tool.wrong, tool.unclear = ({(reader, "Example 2 of #live") for reader in readers} for readers in (wrong, unclear))
    code, result = tool.run(live)
    listed = [example_of(live, 2, wrong=wrong, unclear=unclear)]
    assert code == 1 and result["definitions"] == [definition_of("#live", ROWS["#live"], wrong_answers=len(wrong), examples=listed)]


def test_each_result_stands_under_its_own_wording(tool):
    one = case("cosmetic_change", wordings=WORDINGS)
    first, second = (shown["example"] for shown in one["examples"])
    tool.wrong = {("claude", first, WORDINGS[0]), ("agy", second, WORDINGS[2])}
    tool.unclear = {("codex", first, WORDINGS[1])}
    code, result = tool.run(one)
    assert code == 1 and (result["terms"], result["examples"]) == (1, 2)
    assert result["definitions"] == [
        definition_of("cosmetic_change", WORDINGS[0], wrong_answers=1, examples=[example_of(one, 1, wrong=["claude"])]),
        definition_of("cosmetic_change", WORDINGS[1], examples=[example_of(one, 1, unclear=["codex"])]),
        definition_of("cosmetic_change", WORDINGS[2], wrong_answers=1, examples=[example_of(one, 2, wrong=["agy"])]),
    ]


@pytest.mark.parametrize("unknown", [{"agy": None}, {}], ids=["null", "no field"])
def test_an_unknown_cost_is_named_and_left_out_of_the_sum(tool, unknown):
    tool.costs = {"claude": 0.1, "codex": 0.2, **unknown}
    code, result = tool.run(case("#live"))
    assert code == 0 and result["cost_usd"] == pytest.approx(0.3) and result["cost_unknown"] == ["agy"]


# Names that aren't well formed


@pytest.mark.parametrize(
    ("one", "row", "listed"),
    [
        pytest.param(case("user", "New.", new=True), {}, ["user"], id="an ordinary word"),
        pytest.param(case("agent-pinfo-consumer", "New.", new=True), {}, ["agent-pinfo-consumer"], id="words joined by hyphens"),
        pytest.param(case("pinfo consumer", "New.", new=True), {}, ["pinfo consumer"], id="a space"),
        pytest.param(case("root__cause", "New.", new=True), {}, ["root__cause"], id="a double underscore inside"),
        pytest.param(case("user"), {"[+SUGGESTED_INS:user]": "[+SUGGESTED_INS:Someone.]"}, ["user"], id="its row is only a pending suggestion"),
        pytest.param(case("user"), {"user": "Someone."}, None, id="an ordinary word whose row is accepted"),
        pytest.param(case("NN_user", "New.", new=True), {}, None, id="NN_ in front"),
        pytest.param(case("#not_user_approved", "New.", new=True), {}, None, id="# in front"),
        pytest.param(case("$raw", "New.", new=True), {}, None, id="$ in front"),
        pytest.param(case("__test", "New.", new=True), {}, None, id="__ in front"),
        pytest.param(case("root_cause", "New.", new=True), {}, None, id="an underscore inside"),
        pytest.param(case("user", "New.", names=["user", "NN_user"]), {}, None, id="one of two names is well formed"),
    ],
)
def test_a_new_term_without_a_well_formed_name_is_listed_and_the_readers_still_run(tool, one, row, listed):
    """In a real run that is a finding, although every answer is right. A dry run lists it too."""
    tool.text = glossary(ROWS | row)
    code, result = tool.run(one)
    assert code == int(bool(listed)) and len(tool.calls) == 3
    found = result["names_not_well_formed"]
    assert [(each["term"], each["names"]) for each in found] == ([(one["term"], listed)] if listed else [])
    assert all("naming__AA" in each["problem"] and each["likely_name"].strip() for each in found)
    assert tool.run(one, options=["--dry_run"])[1]["names_not_well_formed"] == found


# Errors, and what it writes


def new_term(definition="Something new.", **more):
    return case("topic", definition, new=True) | more


def with_first_example(**fields):
    one = case("#live")
    one["examples"][0] |= fields
    return one


ONLY_COVERED = [{"example": "One", "covered": True}, {"example": "Two", "covered": True}]
ONLY_NOT_COVERED = [{"example": "One", "covered": False}]


# mentioned: texts that the reasons must have besides the last case's term, such as the fields to change, where the contract promises that
@pytest.mark.parametrize(
    ("cases", "mentioned"),
    [
        pytest.param([case("#live"), case("#live")], ["examples"], id="a term twice"),
        pytest.param([case("cosmetic_change"), case("#cosmetic_change")], ["examples"], id="a term twice, under two names"),
        pytest.param([case("#live") | {"examples": ONLY_COVERED}], [], id="no example that isn't covered"),
        pytest.param([case("#live") | {"examples": ONLY_NOT_COVERED}], [], id="no example that is covered"),
        pytest.param([new_term(None)], [], id="names without a wording"),
        pytest.param([new_term(names=["subject"])], [], id="a term that isn't in its names"),
        pytest.param([case("topic", "Something new.")], ["names", "definition"], id="no row and no names"),
        pytest.param([case("Term")], ["names", "definition"], id="the head of a table is no row"),
        pytest.param([case("---")], ["names", "definition"], id="the line below the head is no row"),
        pytest.param([case("#live", "Something new.", new=True)], ["names"], id="names for a term with a row"),
        pytest.param([new_term(names=["topic", "#live"])], ["#live"], id="a name that has a row"),
        # cold_read is tested beside each of these cases
        pytest.param([new_term(names=["topic", "cold_read"])], ["cold_read"], id="a name that has a row and a case"),
        pytest.param([new_term(names=["topic", "heron_leg"])], ["heron_leg"], id="a name that has a row in another glossary"),
        pytest.param([new_term(glossary="crab__glossary")], [], id="a glossary that isn't in the list"),
        pytest.param([case("#live", glossary="NN_glossary")], [], id="glossary without names"),
        pytest.param([new_term(names=["topic", "#topic", "#topic"])], [], id="a name twice"),
        pytest.param([case("subject", "New.", names=["subject", "#both"]), new_term(names=["topic", "#both"])], [], id="a name of two terms"),
        pytest.param([new_term(names=["topic", "one, two"])], [], id="a name with a comma"),
        pytest.param([new_term(names=["topic", "one|two"])], [], id="a name with a |"),
        pytest.param([case("#live", "This | that.")], [], id="a wording with a |"),
        pytest.param([case("#live", note="x")], [], id="an unknown field"),
        pytest.param([with_first_example(note="x")], [], id="an unknown field in an example"),
        pytest.param([case("#live", wordings=WORDINGS)], [], id="wordings beside a second term"),
    ],
)
def test_cases_that_break_a_rule_reach_no_reader(tool, three_glossaries, cases, mentioned):
    code, result = tool.run_text(json.dumps([case("cold_read"), *cases]))
    reasons = " ".join(result["reasons"])
    assert code == 2 and tool.calls == [] and [text for text in (cases[-1]["term"], *mentioned) if text not in reasons] == []


@pytest.mark.parametrize(
    "fields",
    [
        {"wordings": WORDINGS, "definition": "It is in use."},
        {"wordings": WORDINGS[:1]},
        {"wordings": [f"Wording {n}." for n in range(6)]},
        {"wordings": ["It is in use.", "It  is in use. "]},
        {"wordings": ["It is in use.", "It is\nin use."]},
        {"wordings": None},
        {"wordings": "It is in use."},
        {"wordings": ["It is in use.", None]},
        {"wordings": ["It is in use.", "  "]},
    ],
    ids=json.dumps,
)
def test_wordings_that_break_a_rule_reach_no_reader(tool, fields):
    code, result = tool.run_text(json.dumps([case("#live") | fields]))
    assert code == 2 and tool.calls == [] and "#live" in " ".join(result["reasons"])


@pytest.mark.parametrize(
    "bad",
    [
        *(case("#live") | {field: value} for field in ("term", "definition") for value in (None, "  ", 5)),
        *(new_term(names=names) for names in (None, "topic", ["topic", None], ["topic", " "])),
        *(new_term(glossary=value) for value in (None, "  ", ["NN_glossary"])),
        *(case("#live") | {"examples": examples} for examples in (None, "One", [None, *case("#live")["examples"]])),
        *(with_first_example(example=value) for value in (None, "  ", 5)),
        *(with_first_example(covered=value) for value in (None, "true", 1)),
    ],
    ids=lambda bad: json.dumps({key: value for key, value in bad.items() if value != case("#live").get(key)}),
)
def test_a_field_without_a_real_value_reaches_no_reader(tool, bad):
    code, result = tool.run_text(json.dumps([case("cold_read"), bad]))
    name = bad["term"] if bad["term"] in ("#live", "topic") else "2"  # without a usable term, its place in the list
    assert code == 2 and tool.calls == [] and name in " ".join(result["reasons"])


@pytest.mark.parametrize("content", [None, "not JSON", '{"term": "#live"}', "[]"], ids=["missing", "not JSON", "not a list", "an empty list"])
def test_cases_that_cannot_be_read_reach_no_reader(tool, content):
    path = tool.folder / "given.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    for options in ([], ["--dry_run"]):
        code, result = tool.start(str(path), *options)
        assert code == 2 and tool.calls == [] and (content in ('{"term": "#live"}', "[]") or str(path) in " ".join(result["reasons"]))


@pytest.mark.parametrize(
    ("answer", "cause"),
    [
        pytest.param(subprocess.CompletedProcess([], 1, "", "not signed in\n"), "not signed in", id="fails"),
        pytest.param(subprocess.CompletedProcess([], 0, "not JSON", ""), "", id="prints no JSON"),
        pytest.param(subprocess.CompletedProcess([], 0, json.dumps({"text": glossary({}, {})}), ""), "tables", id="no term's row"),
        pytest.param(subprocess.TimeoutExpired("nn-gdocs", 120), "", id="too slow"),
    ],
)
def test_without_the_glossary_no_reader_runs(tool, answer, cause):
    tool.nn_gdocs_answer = answer
    code, result = tool.run(new_term())
    assert code == 2 and tool.calls == [] and cause in " ".join(result["reasons"])


@pytest.mark.parametrize("failure", [subprocess.TimeoutExpired("nn-gdocs", 120), None], ids=["too slow", "its ID is missing"])
def test_without_one_of_the_other_glossaries_no_reader_runs(tool, three_glossaries, failure):
    three_glossaries.fail("heron__glossary", failure)
    code, result = tool.run(new_term())
    assert code == 2 and tool.calls == [] and "heron__glossary" in " ".join(result["reasons"])


def test_it_writes_nothing_but_the_readers_system_prompt(tool, monkeypatch):
    work = tool.folder / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    before = {path for path in tool.folder.rglob("*") if path.is_file()} | {tool.folder / "cases.json"}
    tool.plan(case("#live"))
    assert {path for path in tool.folder.rglob("*") if path.is_file()} == before
    tool.run(case("#live"))
    new = {path for path in tool.folder.rglob("*") if path.is_file()} - before
    assert all(path.is_relative_to(tool.home / ".local/state/nn-agents/mini-agent-packs") for path in new)


# As a process, on a copy of the repo, with fake programs

FOLDER = "src/nn/pinfo/prose_review/glossary_definition_check"
AGY_SIGN_IN = ".gemini/antigravity-cli/antigravity-oauth-token-unified"
CLAUDE = """#!{python}
import json, os, re, sys
with open({log!r}, "a") as log:
    print(json.dumps([os.getcwd(), os.listdir()]), file=log)
shown = [(key, json.loads(text)) for key, text in re.findall(r"^(\\d+): (\\{{.*\\}})$", sys.stdin.read(), re.MULTILINE)]
answers = [{{"id": key, "covered": one["example"] in {covered!r}, "unclear": None}} for key, one in shown]
entries = [{{"term": term, "explained": "claude explains " + term, "two_meanings": [], "confused_with": []}} for term in {{one["term"] for _, one in shown}}]
reply = json.dumps({{"output_state": "answered", "entries": entries, "answers": answers}})
print(json.dumps(json.loads({printed!r}) | {{"result": reply}}))
"""
AGY = """#!{python}
import json, os, pathlib
for sign_in in [*pathlib.Path.home().glob({sign_in!r} + "*")] or [None]:
    sign_in.write_text('{{"token": "another"}}')  # fails, and so logs no start, if agy got no sign-in
with open({log!r}, "a") as log:
    print(json.dumps([os.getcwd(), os.listdir()]), file=log)
"""


def write_program(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def run_copy(root, folder, *options):
    """Runs the command as a process. The nn-gdocs under its home is a fake that gives the glossary. Its PATH has only fakes: claude answers
    everything right, agy overwrites the sign-in in its own HOME and prints nothing, and there is no codex. The last value returned holds, by program,
    where each start of it began: the folder and what was in it."""
    home, programs, one = folder / "home", folder / "programs", case("#live")
    logs = {name: folder / f"{name}_starts" for name in ("claude", "agy")}
    covered = [shown["example"] for shown in one["examples"] if shown["covered"]]
    write_program(home / ".local/share/nn-gdocs-venv/bin/nn-gdocs", f"#!/bin/sh\n/bin/cat '{folder}/glossary.json'\n")
    write_program(programs / "claude", CLAUDE.format(python=sys.executable, log=str(logs["claude"]), covered=covered, printed=claude_output("")))
    write_program(programs / "agy", AGY.format(python=sys.executable, log=str(logs["agy"]), sign_in=AGY_SIGN_IN))
    for signed_in in (".codex/auth.json", AGY_SIGN_IN):  # codex and agy fail without them
        (home / signed_in).parent.mkdir(parents=True, exist_ok=True)
        (home / signed_in).write_text("{}", encoding="utf-8")
    (home / f"{AGY_SIGN_IN}-session").touch()  # agy can leave an empty one, which must not stop the others
    (folder / "glossary.json").write_text(json.dumps({"text": glossary(ROWS), "title": "NN Glossary"}), encoding="utf-8")
    (folder / "cases.json").write_text(json.dumps([one]), encoding="utf-8")
    env = {"PATH": str(programs), "HOME": str(home), "PYTHONPATH": str(root / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    cmd = [sys.executable, "-m", "nn.pinfo.prose_review.glossary_definition_check", "--cases", str(folder / "cases.json"), *options]
    done = subprocess.run(cmd, check=False, cwd=root, env=env, capture_output=True, text=True, timeout=60)
    assert "Traceback" not in done.stderr
    starts = {name: [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] for name, log in logs.items() if log.exists()}
    return done.returncode, json.loads(done.stdout), starts


def test_with_the_programs_of_the_readers(repo_copy, tmp_path):
    code, result, starts = run_copy(repo_copy, tmp_path, "--dry_run")
    assert (code, result["output_state"], starts) == (0, "planned", {})
    code, result, starts = run_copy(repo_copy, tmp_path)
    [tested] = result["definitions"]
    assert (code, result["output_state"], tested["answered_by"], tested["explained"]) == (2, "error", ["claude"], {"claude": "claude explains #live"})
    assert tested["wrong_answers"] == 0 and [name for name in ("codex", "agy") if name not in " ".join(result["reasons"])] == []
    claude, agy = ({Path(where) for where, _ in starts[name]} for name in ("claude", "agy"))
    assert claude.isdisjoint(agy) and not any(where.is_relative_to(repo_copy) for where in claude | agy)
    assert [names for started in starts.values() for _, names in started if "AGENTS.md" in names] == []
    sign_in = tmp_path / "home" / AGY_SIGN_IN
    assert {path.name: path.read_bytes() for path in sign_in.parent.iterdir()} == {sign_in.name: b"{}", f"{sign_in.name}-session": b""}


@pytest.mark.parametrize(
    ("name", "content", "options"),
    [
        ("glossary_definition_check_codex__mini_agent_setup.json", None, ["--dry_run"]),
        ("glossary_definition_check_agy__mini_agent_setup.json", b"not JSON", []),
        ("glossary_definition_check_reader__prompt.md", None, []),
        ("glossary_definition_check_reader__prompt.md", b"\xff\xfe\x00", ["--dry_run"]),
    ],
    ids=["no setup", "setup is not JSON", "no system prompt", "system prompt is not UTF-8"],
)
def test_a_missing_or_broken_setup_or_system_prompt_file_reaches_no_reader(repo_copy, tmp_path, name, content, options):
    target = repo_copy / FOLDER / name
    good = target.read_bytes()
    try:
        if content is None:
            target.unlink()
        else:
            target.write_bytes(content)
        code, result, starts = run_copy(repo_copy, tmp_path, *options)
    finally:
        target.write_bytes(good)
    assert (code, result["output_state"], starts) == (2, "error", {})
    assert f"{FOLDER}/{name}" in " ".join(result["reasons"])
