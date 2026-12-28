"""Tests of prose_review__contract, section 4, through the command and the fakes that the contract names."""

import copy
import functools
import io
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import run_mini_agent_job
from nn.common.tests.claude_output__common import claude_output
from nn.pinfo.prose_review.glossary_definition_check.glossary_definition_check import main

REPO = next(parent for parent in Path(__file__).resolve().parents if (parent / "pyproject.toml").exists())
GLOSSARY_ID = "1tG8WskFXqxwjaNfmX0qbEeUDJixIcfXAnY7zp1RS-cA"
NO_ANSWER = {"output_state": "error", "reasons": ["claude did not answer"]}
UNPARSED_ANSWER = {"output_state": "unparsed_answer", "reasons": ["the answer is not a JSON object"], "result": "Sorry, no.", "cost_usd": 0.1, "wall_s": 1}
INTRO = "This page is for everyone who writes here."
ROWS = {
    "cold_read": "A review by a reader who sees only the text.",
    "cold_read_tier": "How thorough such a review is.",
    "#live": "The user approved it and it is running.",
    "$cost": "What a job takes in dollars.",
    "__HLD": "A page that says how something works.",
    "deep_check": "A check that starts with a cold_read.",
    "cosmetic_change, #cosmetic_change": "A change to layout only.",
    "unused": "Nothing in these tests calls for this row.",
}


def glossary(rows):
    lines = "".join(f"| {names} | {meaning} |\n" for names, meaning in rows.items())
    return f"Owner: someone\n\n{INTRO}\n\n## Common\n| Term | Meaning |\n| --- | --- |\n{lines}\nThe end.\n"


def case(term, definition=None, *, new=False, examples=2, **more):
    """An object of CASES. The first half of its examples is covered. new gives the term names, as one without a row needs."""
    made = {"term": term, "examples": [{"example": f"Example {n} of {term}", "covered": n * 2 <= examples} for n in range(1, examples + 1)]}
    if definition:
        made["definition"] = definition
    if new:
        made["names"] = [term]
    return made | more


def fillers(count):
    return [case(f"filler{n}", f"The meaning of number {n}.", new=True) for n in range(count)]


def read_examples(brief):
    """The brief's examples by id."""
    return {match[1]: json.loads(match[2]) for match in re.finditer(r"^(\d+): (\{.*\})$", brief, re.MULTILINE)}


class Tool:
    """Runs the command with fakes. By default the three readers of a batch answer everything right. changes holds what the first, second or third
    reader of each batch does instead: a function that changes its answers, or the record that it gives."""

    def __init__(self, tmp_path, capsys):
        self.folder, self.home, self.capsys = tmp_path, tmp_path / "home", capsys
        self.home.mkdir()
        self.text = glossary(ROWS)
        self.nn_gdocs_answer = None  # instead of the glossary: what the process gives, or an exception
        self.changes = {}
        self.right = {}
        self.briefs, self.packs = [], []
        self.running = self.most_running = 0
        self.wait_s = 0
        self.lock = threading.Lock()

    def nn_gdocs(self, cmd, **kwargs):
        assert [str(word) for word in cmd] == [str(self.home / ".local/share/nn-gdocs-venv/bin/nn-gdocs"), "--account", "claude", "read", GLOSSARY_ID]
        assert kwargs["timeout"] == 120
        if isinstance(self.nn_gdocs_answer, Exception):
            raise self.nn_gdocs_answer
        return self.nn_gdocs_answer or subprocess.CompletedProcess(cmd, 0, json.dumps({"text": self.text, "title": "NN Glossary"}), "")

    def job_runner(self, setup, pack, brief, *, cwd, pack_dir):
        with self.lock:
            place = self.briefs.count(brief) + 1
            self.briefs.append(brief)
            self.packs.append(pack.text)
            self.running += 1
            self.most_running = max(self.most_running, self.running)
        time.sleep(self.wait_s)
        with self.lock:
            self.running -= 1
        given = read_examples(brief)
        answers = [{"id": key, "covered": self.right[shown["term"], shown["example"]], "unclear": None} for key, shown in given.items()]
        change = self.changes.get(place)
        if isinstance(change, dict):
            return copy.deepcopy(change)
        answer = {"output_state": "answered", "answers": answers}
        if change:
            change(answer)
        return {"output_state": "answered", "answer": answer, "result": json.dumps(answer), "cost_usd": 0.1, "wall_s": 1}

    def start(self, *argv, stdin=""):
        self.briefs, self.packs = [], []
        return main(list(argv), stdin=io.StringIO(stdin), home=self.home, runner=self.nn_gdocs, job_runner=self.job_runner)

    def read_output(self, code, dry_run=False):
        shown = self.capsys.readouterr()
        assert "Traceback" not in shown.err
        result = json.loads(shown.out)
        assert result["output_state"] == {0: "planned" if dry_run else "clean", 1: "findings_listed", 2: "error"}[code], result
        if code == 2:
            assert result["reasons"] and all(isinstance(reason, str) and reason for reason in result["reasons"])
        return code, result

    def run(self, *cases, options=()):
        self.right = {(one["term"], shown["example"]): shown["covered"] for one in cases for shown in one["examples"]}
        path = self.folder / "cases.json"
        path.write_text(json.dumps(cases), encoding="utf-8")
        return self.read_output(self.start("--cases", str(path), *options), dry_run="--dry_run" in options)

    def plan(self, *cases):
        """The briefs of a dry run."""
        code, result = self.run(*cases, options=["--dry_run"])
        assert code == 0 and self.briefs == []
        return result["briefs"]

    def rows_in(self, brief, rows=None):
        """The names of the glossary's rows that a brief has. Each must be there once, as a definition."""
        found = {names: meaning for names, meaning in (rows or ROWS).items() if meaning in brief}
        for names, meaning in found.items():
            assert brief.count(meaning) == 1 and f"- {names}: {meaning}" in brief.splitlines()
        return set(found)


@pytest.fixture
def tool(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "elsewhere"))  # so that a mistake can't reach the real one
    return Tool(tmp_path, capsys)


def answer_first_wrong(answer):
    answer["answers"][0]["covered"] = not answer["answers"][0]["covered"]


# A lost answer is never a pass


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(NO_ANSWER, id="no answer"),
        pytest.param(UNPARSED_ANSWER, id="unparsed answer"),
        pytest.param(lambda answer: answer["answers"].pop(), id="leaves out an id"),
        pytest.param(lambda answer: answer["answers"].append(answer["answers"][0]), id="repeats an id"),
        pytest.param(lambda answer: answer["answers"].append(answer["answers"][0] | {"id": "99"}), id="invents an id"),
        pytest.param(lambda answer: answer["answers"][0].update(id=1), id="an id is a number"),
        pytest.param(lambda answer: answer["answers"][0].pop("unclear"), id="unclear is missing"),
        pytest.param(lambda answer: answer["answers"][0].update(unclear=False), id="unclear is no text"),
        pytest.param(lambda answer: answer["answers"][0].update(covered="yes"), id="covered is a text"),
        pytest.param(lambda answer: answer["answers"][0].pop("covered"), id="covered is missing"),
        pytest.param(lambda answer: answer.update(answers="all covered"), id="answers is a text"),
        pytest.param(lambda answer: answer.pop("answers"), id="answers is missing"),
        pytest.param(lambda answer: answer["answers"][0].update(note="x"), id="an unknown field in an entry"),
        pytest.param(lambda answer: answer.update(note="x"), id="an unknown field"),
        pytest.param(lambda answer: answer.update(output_state="unsure"), id="another output_state"),
    ],
)
def test_a_lost_answer_is_never_a_pass(tool, change):
    tool.changes = {2: change}
    code, result = tool.run(case("#live"))
    assert code == 2 and len(tool.briefs) == 3 and result["findings"] == []


def test_the_findings_of_the_readers_that_answered_are_listed_beside_a_lost_answer(tool):
    def is_large(answer):
        return len(answer["answers"]) == 16

    def first(answer):
        answer["answers"][0 if is_large(answer) else 1].update(unclear="Reader 1 is unsure.")
        second(answer)

    def second(answer):
        wrong = answer["answers"][0 if is_large(answer) else 1]
        wrong["covered"] = not wrong["covered"]

    def third(answer):
        if not is_large(answer):
            answer["answers"].pop()

    tool.changes = {1: first, 2: second, 3: third}
    code, result = tool.run(*fillers(9))
    large, small = sorted({brief: read_examples(brief) for brief in tool.briefs}.values(), key=len, reverse=True)
    expected = [
        {**shown, "covered": tool.right[shown["term"], shown["example"]], "wrong": 2, "answers": answers, "unclear": ["Reader 1 is unsure."]}
        for shown, answers in ((large["1"], 3), (small["2"], 2))
    ]
    assert code == 2 and sorted(result["findings"], key=str) == sorted(expected, key=str)
    assert result["cost_usd"] == pytest.approx(0.6)
    [reason] = result["reasons"]  # it names the terms of the failed batch, and says to run the same cases again and then whom to tell
    assert set(re.findall(r"filler\d", reason)) == {small["1"]["term"]} and "prose_review_system_manager" in reason
    assert re.search(r"\bagain\b.*\bsame cases\b", reason)


def test_without_any_answer_the_exit_is_2(tool):
    tool.changes = dict.fromkeys((1, 2, 3), NO_ANSWER)
    assert tool.run(case("#live"))[0] == 2


# What a reader gets


def test_the_readers_never_get_the_right_answers(tool):
    cases = [case("#live", examples=6), case("topic", "Something new to test.", new=True)]
    turned_around = copy.deepcopy(cases)
    for shown in (shown for one in turned_around for shown in one["examples"]):
        shown["covered"] = not shown["covered"]
    assert tool.plan(*cases) == tool.plan(*turned_around)


def test_the_readers_get_nothing_else_of_the_glossary_or_of_nn(tool):
    assert tool.run(case("#live"))[0] == 0
    [brief] = set(tool.briefs)
    assert tool.rows_in(brief) == {"#live"}
    others = [INTRO, *(line for line in (REPO / "AGENTS.md").read_text(encoding="utf-8").splitlines() if len(line) > 30)]
    assert [text for text in others for given in (brief, *tool.packs) if text in given] == []


@pytest.mark.parametrize("word", ["one_of", "ordered_one_of", "any_of"])
def test_a_group_comes_whole(tool, word):
    group = {
        "state": f"How far a page is. {word}: #raw, #done, full (read by two people). Default: #raw.",
        "#raw": "Nobody has read it yet.",
        "done, #done": "Everybody has read it.",
        "#late": f"It should have been read. {word} state.",
    }
    tool.text = glossary(ROWS | group)
    for one in (case("topic", f"Something to read. {word} state.", new=True), case("state"), case("#late"), case("#raw"), case("#done")):
        [brief] = tool.plan(one)
        assert tool.rows_in(brief, ROWS | group) == set(group)
    new = "It has no reader so far."
    briefs = tool.plan(case("topic", f"Something to read. {word} state.", new=True), *fillers(7), case("#raw", new))
    assert len(briefs) == 2
    for brief in briefs:  # topic is in the first one, and #raw in the second
        assert brief.splitlines().count(f"- #raw: {new}") == 1 and tool.rows_in(brief, group) == set(group) - {"#raw"}


STATE_GROUP = {
    "state": "How far a page is. one_of: #raw, #done.",
    "#raw": "Nobody has read it yet.",
    "#done": "Everybody has read it.",
    "#late": "It should have been read. one_of state.",
}


@pytest.mark.parametrize(
    ("one", "rows"),
    [
        (case("topic", "Something to read. `one_of` `state`.", new=True), set(STATE_GROUP)),
        (case("state", "How far it is. `one_of`: `#raw`, `cold_read`."), {"#raw", "#late", "cold_read"}),
    ],
    ids=["a member", "a group"],
)
def test_backticks_in_a_new_wording_do_not_matter_for_its_group(tool, one, rows):
    tool.text = glossary(ROWS | STATE_GROUP)
    [brief] = tool.plan(one)
    assert tool.rows_in(brief, ROWS | STATE_GROUP) == rows


@pytest.mark.parametrize(
    ("member", "group", "rows_with_member", "rows_with_group"),
    [
        pytest.param(case("#raw"), case("state", "How far it is. one_of: #done."), {"#raw"}, {"#done", "#late"}, id="the group leaves it out"),
        pytest.param(case("#late", "Nobody read it in time."), case("state"), set(), {"state", "#raw", "#done"}, id="it no longer names the group"),
    ],
)
def test_new_wordings_decide_who_is_a_member(tool, member, group, rows_with_member, rows_with_group):
    tool.text = glossary(ROWS | STATE_GROUP)
    first, second = tool.plan(member, *fillers(7), group)
    assert tool.rows_in(first, STATE_GROUP) == rows_with_member and "- state:" not in first
    assert tool.rows_in(second, STATE_GROUP) == rows_with_group and f"- {member['term']}:" not in second


@pytest.mark.parametrize("used", ["#raw", "#late"], ids=["listed by the group", "naming the group"])
def test_a_term_that_a_wording_only_uses_does_not_bring_its_group(tool, used):
    tool.text = glossary(ROWS | STATE_GROUP)
    [brief] = tool.plan(case("topic", f"A page that is {used} now.", new=True))
    assert tool.rows_in(brief, ROWS | STATE_GROUP) == {used}


def test_a_new_term_is_a_member_of_the_group_that_its_wording_names(tool):
    tool.text = glossary(ROWS | {"state": "How far a page is. one_of: #raw.", "#raw": "Nobody has read it yet."})
    briefs = tool.plan(case("state"), *fillers(7), case("#kept", "It is no longer changed. one_of state.", new=True))
    assert len(briefs) == 2
    for brief in briefs:  # the group is in the first one, and its new member's own wording in the second
        lines = brief.splitlines()
        assert lines.count("- #kept: It is no longer changed. one_of state.") == 1 and lines.count("- #raw: Nobody has read it yet.") == 1


@pytest.mark.parametrize(
    ("wording", "rows"),
    [
        ("Start with a cold_read of it.", {"cold_read"}),
        ("Start with a cold read of it.", {"cold_read"}),
        ("Start with two cold reads of it.", {"cold_read"}),
        ("Start with a cold-read of it.", {"cold_read"}),
        ("Start with two cold_reads of it.", {"cold_read"}),
        ("A page that is #live now.", {"#live"}),
        ("A page that is live now.", set()),
        ("Look at the $cost of it.", {"$cost"}),
        ("Look at the cost of it.", set()),
        ("Look at the __HLD of it.", {"__HLD"}),
        ("Look at the HLD of it.", set()),
        ("Start with a deep_check of it.", {"deep_check"}),
        ("Start with a `cold_read` of a `#live` page.", {"cold_read", "#live"}),
        ("Start with a Cold_Read of it.", set()),
        ("Look at the cold_read_tier of it.", {"cold_read_tier"}),
        ("Look at the cold read tier of it.", {"cold_read_tier"}),
        ("Look at the cold-read-tier of it.", {"cold_read_tier"}),
        ("Look at the cold_read_list of it.", set()),
        ("Find a cold reader for it.", set()),
        ("A cosmetic change to a page that is #live.", {"cosmetic_change, #cosmetic_change", "#live"}),
    ],
)
def test_the_rows_that_a_wording_uses_come_along(tool, wording, rows):
    [brief] = tool.plan(case("topic", wording, new=True))
    assert f"- topic: {wording}" in brief.splitlines() and tool.rows_in(brief) == rows


def test_a_row_that_two_terms_use_is_there_once(tool):
    [brief] = tool.plan(case("one", "A cold_read.", new=True), case("two", "No cold_read.", new=True), case("deep_check"))
    assert tool.rows_in(brief) == {"cold_read", "deep_check"}


@pytest.mark.parametrize("terms_between", [0, 7], ids=["in its own batch", "in another batch"])
def test_a_new_wording_stands_wherever_its_term_is_used(tool, terms_between):
    briefs = tool.plan(case("deep_check"), *fillers(terms_between), case("cold_read", "A review by a stranger."))
    assert len(briefs) == (2 if terms_between else 1) and set().union(*(tool.rows_in(brief) for brief in briefs)) == {"deep_check"}
    for brief in briefs:
        assert brief.splitlines().count("- cold_read: A review by a stranger.") == 1


def test_every_name_of_a_new_term_counts(tool):
    first, second = tool.plan(
        case("one", "A page that is #kept.", new=True), *fillers(7), case("kept_page", "It stays as it is.", names=["kept_page", "#kept"])
    )
    [line] = [line for line in second.splitlines() if line.startswith("- ") and line.endswith(": It stays as it is.")]
    assert "kept_page" in line and "#kept" in line and line in first.splitlines()


# How the glossary is read


def test_how_the_glossary_is_read(tool):
    rows = {
        "small_change, #small_change": "A change to [[some_page]] only.",
        "edited": "It is [-SUGGESTED_DEL:never ]read[+SUGGESTED_INS: often] and kept.",
        "linked": "Read[+SUGGESTED_INS: [[other_page]] and then] this.",
    }
    rows["with_links"] = "Read [the page](https://example.com/a), [+SUGGESTED_LINK:[that one](https://example.com/b)] or [-SUGGESTED_LINK:this one]."
    rows["[-SUGGESTED_DEL:old_page]"] = "It is gone from here."
    rows["kept_page,\x0b#kept\x0b__kept"] = "It stays\x0bas it is."
    tool.text = glossary(ROWS | rows) + "\n## More\n| Term | Meaning |\n| --- | --- |\n| second_table | It stands further down. |\n"
    [brief] = tool.plan(
        case("#small_change"), case("edited"), case("linked"), case("with_links"), case("topic", "Every term in a second table of an old_page.", new=True)
    )
    lines = [
        line for line in brief.splitlines() if line.startswith(("- small", "- edited", "- linked", "- with_links", "- second", "- topic", "- Term", "- ---"))
    ]
    assert sorted(lines) == [
        "- edited: It is read often and kept.",
        "- linked: Read other_page and then this.",
        "- second_table: It stands further down.",
        "- small_change, #small_change: A change to some_page only.",
        "- topic: Every term in a second table of an old_page.",
        "- with_links: Read the page, that one or this one.",
    ]
    assert "It is gone from here." not in brief
    for name in ("kept_page", "#kept", "__kept"):
        [brief] = tool.plan(case(name))
        shown = " ".join(brief.split())  # how a brief shows a line break inside a cell isn't promised
        assert [part for part in ("kept_page", "#kept", "__kept", "It stays as it is.") if part not in shown] == []


# Batches and examples


@pytest.mark.parametrize(("terms", "batches"), [(8, 1), (9, 2)])
def test_a_batch_has_up_to_8_terms_and_3_readers(tool, terms, batches):
    code, result = tool.run(*fillers(terms))
    assert code == 0 and result["terms"] == terms and result["examples"] == 2 * terms
    assert [tool.briefs.count(brief) for brief in set(tool.briefs)] == [3] * batches
    for brief in set(tool.briefs):
        given = read_examples(brief)
        assert list(given) == [str(number) for number in range(1, len(given) + 1)]
    assert len({shown["example"] for brief in tool.briefs for shown in read_examples(brief).values()}) == 2 * terms


def test_the_examples_are_shuffled_in_the_same_way_each_time(tool):
    one = case("#live", examples=10)
    [brief] = tool.plan(one)
    assert tool.plan(one) == [brief]
    shown = [shown["example"] for shown in read_examples(brief).values()]
    given = [shown["example"] for shown in one["examples"]]
    assert shown != given and sorted(shown) == sorted(given)


def test_at_most_ten_readers_run_at_the_same_time(tool):
    tool.wait_s = 0.05
    assert tool.run(*fillers(4 * 8))[0] == 0
    assert len(tool.briefs) == 12 and 1 < tool.most_running <= 10


# Results


def test_all_answers_right_and_nothing_unclear_is_clean(tool):
    code, result = tool.run(case("#live"), case("cold_read", examples=4))
    assert code == 0 and result["findings"] == [] and (result["terms"], result["examples"]) == (2, 6)
    assert result["cost_usd"] == pytest.approx(0.3)


def test_a_wrong_answer_is_a_finding(tool):
    tool.changes = {2: answer_first_wrong}
    code, result = tool.run(case("#live", examples=4))
    first = read_examples(tool.briefs[0])["1"]
    assert code == 1
    assert result["findings"] == [{**first, "covered": tool.right["#live", first["example"]], "wrong": 1, "answers": 3, "unclear": []}]


def test_an_unclear_example_is_a_finding_even_if_every_answer_is_right(tool):
    tool.changes = {place: lambda answer, place=place: answer["answers"][1].update(unclear=f"Reader {place} is unsure.") for place in (1, 3)}
    code, result = tool.run(case("#live"))
    [finding] = result["findings"]
    assert code == 1 and finding["example"] == read_examples(tool.briefs[0])["2"]["example"]
    assert (finding["wrong"], finding["answers"], sorted(finding["unclear"])) == (0, 3, ["Reader 1 is unsure.", "Reader 3 is unsure."])


def test_an_empty_unclear_counts_as_null(tool):
    tool.changes = {2: lambda answer: answer["answers"][0].update(unclear="")}
    code, result = tool.run(case("#live"))
    assert code == 0 and result["findings"] == []


def test_the_output_of_a_dry_run(tool):
    code, result = tool.run(case("#live"), case("cold_read", examples=4), options=["--dry_run"])
    assert code == 0 and result["dry_run"] is True and (result["terms"], result["examples"], len(result["briefs"])) == (2, 6, 1)


# With the real program that starts a reader


@pytest.mark.parametrize("too_slow", [False, True])
def test_a_reader_is_a_run_of_claude(tool, too_slow):
    module = "nn.pinfo.prose_review.glossary_definition_check.glossary_definition_check"
    setup = json.loads((REPO / "src" / module.replace(".", "/")).with_name("glossary_definition_check__mini_agent_setup.json").read_text(encoding="utf-8"))
    commands = []

    def claude(cmd, **kwargs):
        with tool.lock:
            commands.append(cmd)
            is_first = len(commands) == 1
        assert kwargs["timeout"] == setup["timeout_s"]
        assert cmd[cmd.index("--tools") + 1] == "" and list(Path(kwargs["cwd"]).iterdir()) == []  # so it can read no file of NN
        prompt = Path(cmd[cmd.index("--system-prompt-file") + 1])
        assert prompt.is_relative_to(tool.home / ".local/state/nn-agents/mini-agent-packs") and prompt.read_text(encoding="utf-8").strip()
        if too_slow and is_first:
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        answers = [
            {"id": key, "covered": tool.right[shown["term"], shown["example"]], "unclear": None} for key, shown in read_examples(kwargs["input"]).items()
        ]
        reply = json.dumps({"output_state": "answered", "answers": answers})
        return subprocess.CompletedProcess(cmd, 0, claude_output(reply, total_cost_usd=0.1), "")

    tool.job_runner = functools.partial(run_mini_agent_job, runner=claude)
    code, result = tool.run(case("#live"))
    assert code == (2 if too_slow else 0) and result["findings"] == []
    assert len(commands) == 3 and all(cmd[0] == "claude" and "haiku" in cmd[cmd.index("--model") + 1] for cmd in commands)


# Errors, and what it writes


def test_cases_from_stdin(tool):
    cases = [case("#live")]
    tool.right = {(cases[0]["term"], shown["example"]): shown["covered"] for shown in cases[0]["examples"]}
    code, result = tool.read_output(tool.start("--cases", "-", stdin=json.dumps(cases)))
    assert code == 0 and result["terms"] == 1 and len(tool.briefs) == 3


ONLY_COVERED = [{"example": "One", "covered": True}, {"example": "Two", "covered": True}]
ONLY_NOT_COVERED = [{"example": "One", "covered": False}]


# fields: what the reason must mention to tell the agent what to do, for the mistakes for which the contract promises that
@pytest.mark.parametrize(
    ("cases", "fields"),
    [
        pytest.param([case("#live"), case("#live")], ("examples",), id="a term twice"),
        pytest.param([case("cosmetic_change"), case("#cosmetic_change")], ("examples",), id="a term twice, under two names"),
        pytest.param([case("#live") | {"examples": ONLY_COVERED}], (), id="no example that isn't covered"),
        pytest.param([case("#live") | {"examples": ONLY_NOT_COVERED}], (), id="no example that is covered"),
        pytest.param([case("topic", new=True)], (), id="names without a definition"),
        pytest.param([case("topic", "Something new.")], ("names", "definition"), id="no row and no names"),
        pytest.param([case("topic", "Something new.", names=["subject"])], (), id="a term that isn't in its names"),
        pytest.param([case("#live", "Something new.", new=True)], ("names",), id="names for a term with a row"),
        pytest.param([case("#live", "Something new.", names=["#live", "$cost"])], ("names",), id="names for a term with a row, one of another row"),
        pytest.param([case("topic", "Something new.", names=["topic", "#live"])], ("names", "#live"), id="a name that has a row"),
        # Every run has a case of cold_read, too.
        pytest.param([case("topic", "Something new.", names=["topic", "cold_read"])], ("names", "cold_read"), id="a name that has a row and a case"),
        pytest.param([case("#live", note="x")], (), id="an unknown field"),
        pytest.param([case("#live") | {"examples": [shown | {"note": "x"} for shown in case("#live")["examples"]]}], (), id="an unknown field in an example"),
    ],
)
def test_cases_that_break_a_rule_reach_no_reader(tool, cases, fields):
    for options in ([], ["--dry_run"]):
        code, result = tool.run(case("cold_read"), *cases, options=options)
        [reason] = result["reasons"]
        assert code == 2 and tool.briefs == [] and cases[-1]["term"] in reason and all(field in reason for field in fields)


def with_first_example(**fields):
    one = case("#live")
    one["examples"][0] |= fields
    return one


@pytest.mark.parametrize(
    "bad",
    [
        *(case("#live") | {field: value} for field in ("term", "definition") for value in (None, "  ", 5)),
        *(case("topic", "Something new.") | {"names": names} for names in (None, "topic", ["topic", None], ["topic", " "])),
        *(case("#live") | {"examples": examples} for examples in (None, "One", [None, *case("#live")["examples"]])),
        *(with_first_example(example=value) for value in (None, "  ", 5)),
        *(with_first_example(covered=value) for value in (None, "true", 1)),
    ],
    ids=lambda bad: json.dumps({key: value for key, value in bad.items() if value != case("#live").get(key)}),
)
def test_a_field_without_a_real_value_reaches_no_reader(tool, bad):
    for options in ([], ["--dry_run"]):
        code, result = tool.read_output(tool.start("--cases", "-", *options, stdin=json.dumps([case("cold_read"), bad])))
        assert code == 2 and tool.briefs == []
        assert bad["term"] not in ("#live", "topic") or bad["term"] in " ".join(result["reasons"])


@pytest.mark.parametrize("content", [None, "not JSON", '{"term": "#live"}', "[]"], ids=["missing", "not JSON", "not a list", "an empty list"])
def test_cases_that_cannot_be_read_reach_no_reader(tool, content):
    path = tool.folder / "given.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    for options in ([], ["--dry_run"]):
        code, result = tool.read_output(tool.start("--cases", str(path), *options))
        assert code == 2 and tool.briefs == [] and (content in ('{"term": "#live"}', "[]") or str(path) in " ".join(result["reasons"]))


@pytest.mark.parametrize(
    "answer",
    [
        subprocess.CompletedProcess([], 1, "", "not signed in\n"),
        subprocess.CompletedProcess([], 0, "not JSON", ""),
        subprocess.CompletedProcess([], 0, json.dumps({"text": glossary({})}), ""),
        subprocess.TimeoutExpired("nn-gdocs", 120),
        FileNotFoundError("nn-gdocs"),
    ],
    ids=["fails", "prints no JSON", "no term's row", "too slow", "not installed"],
)
def test_without_the_glossary_no_reader_runs(tool, answer):
    tool.nn_gdocs_answer = answer
    for options in ([], ["--dry_run"]):
        code, result = tool.run(case("topic", "Something new.", new=True), options=options)
        assert code == 2 and tool.briefs == []
        if isinstance(answer, subprocess.CompletedProcess):
            assert (answer.stderr.strip() or "tables" * ("text" in answer.stdout)) in " ".join(result["reasons"])


@pytest.mark.parametrize(
    "argv", [(), ("--cases",), ("--cases", "-", "--dry-run-now"), ("--cases", "-", "--dry")], ids=["no cases", "no value", "unknown option", "shortened option"]
)
def test_bad_arguments_print_usage(tool, argv):
    try:
        code = tool.start(*argv)
    except SystemExit as stopped:  # argparse stops this way
        code = stopped.code
    shown = tool.capsys.readouterr()
    assert code == 2 and shown.out == "" and "usage" in shown.err.lower() and tool.briefs == []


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


# On a copy of the repo, whose setup file or system prompt file is missing or broken

FOLDER = "src/nn/pinfo/prose_review/glossary_definition_check"


def write_program(path, script):
    path.parent.mkdir(parents=True)
    path.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
    path.chmod(0o755)


def run_copy(root, folder, *options):
    """Runs the command as a process. The nn-gdocs under its home is a fake that gives the glossary, and the only claude on its PATH is one that fails."""
    home, programs = folder / "home", folder / "programs"
    write_program(home / ".local/share/nn-gdocs-venv/bin/nn-gdocs", f"cat '{folder}/glossary.json'")
    write_program(programs / "claude", f"touch '{folder}/claude_ran'\nexit 1")
    (folder / "glossary.json").write_text(json.dumps({"text": glossary(ROWS), "title": "NN Glossary"}), encoding="utf-8")
    (folder / "cases.json").write_text(json.dumps([case("#live")]), encoding="utf-8")
    env = {"PATH": f"{programs}:/usr/bin:/bin", "HOME": str(home), "PYTHONPATH": str(root / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    cmd = [sys.executable, "-m", "nn.pinfo.prose_review.glossary_definition_check", "--cases", str(folder / "cases.json"), *options]
    done = subprocess.run(cmd, check=False, cwd=root, env=env, capture_output=True, text=True, timeout=60)
    assert "Traceback" not in done.stderr
    return done.returncode, json.loads(done.stdout), (folder / "claude_ran").exists()


@pytest.mark.parametrize(("options", "code", "state", "claude_runs"), [([], 2, "error", True), (["--dry_run"], 0, "planned", False)])
def test_with_all_its_files_the_command_gets_as_far_as_the_readers(repo_copy, tmp_path, options, code, state, claude_runs):
    got, result, claude_ran = run_copy(repo_copy, tmp_path, *options)
    assert (got, result["output_state"], claude_ran) == (code, state, claude_runs)


@pytest.mark.parametrize(
    ("name", "content", "options"),
    [
        ("glossary_definition_check__mini_agent_setup.json", None, ["--dry_run"]),
        ("glossary_definition_check__mini_agent_setup.json", b"not JSON", []),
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
        code, result, claude_ran = run_copy(repo_copy, tmp_path, *options)
    finally:
        target.write_bytes(good)
    assert (code, result["output_state"], claude_ran) == (2, "error", False)
    assert f"{FOLDER}/{name}" in " ".join(result["reasons"])
