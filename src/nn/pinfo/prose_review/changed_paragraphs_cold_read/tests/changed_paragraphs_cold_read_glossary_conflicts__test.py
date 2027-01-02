"""The glossary conflict check of the changed entries of a glossary (prose_review__contract, section 5)."""

import json
import re
import subprocess
import time

import pytest

from nn.pinfo.prose_review.changed_paragraphs_cold_read.tests.changed_paragraphs_cold_read_fakes__common import (
    NO_ANSWER,
    answered,
    answered_with,
    compared,
    finding,
)
from nn.pinfo.prose_review.tests.glossaries_list__common import TERMS, meaning, small_glossary, tables
from nn.pinfo.prose_review.tests.live_glossary__common import UNUSED_MEANING

pytestmark = pytest.mark.usefixtures("three_glossaries")
NAME = "walrus__glossary"
FIRST_TABLE, SECOND_TABLE = tables(NAME)
OLD = small_glossary(FIRST_TABLE, SECOND_TABLE)  # as the live walrus__glossary still is
# The first entry has a new meaning, and the second one is new. Each has a link of another kind. walrus_pool, in the second table, is unchanged.
NEW = small_glossary(
    {
        "`walrus\\_whisker`, #walrus_whisker": "It is long and stiff, says [[walrus_manager]].",
        "`$walrus\\_tusk`": "It is a big [tooth](https://example.com/tooth).",
    },
    SECOND_TABLE,
)
CHANGED = ["walrus_whisker", "$walrus_tusk"]


def entries_in(brief):
    """The entries that the check gets, by ID."""
    return {match[1]: json.loads(match[2]) for match in re.finditer(r"^(e\d+): (\{.*\})$", brief, re.MULTILINE)}


def id_of(brief, name):
    [found] = [key for key, entry in entries_in(brief).items() if name in [re.sub(r"[`\\]", "", one) for one in entry["names"]]]
    return found


def ids_to_compare(brief):
    [sentence] = re.findall(r"\bCompare\b[^.]*\.", brief)
    return sorted(re.findall(r"\be\d+\b", sentence))


def conflict(brief, one, other, verdict="same_thing"):
    pair = [id_of(brief, name) for name in (one, other)]
    return {"pair": pair, "verdict": verdict, "what_goes_wrong": f"{one} is taken for {other}.", "fix": f"Drop {other}."}


def plain(glossary):
    """The glossary as check_cold_read gives it: each cell is a line of its own, a heading has no mark, a link is its words, and a suggestion is
    accepted."""
    text = re.sub(r"\[\+SUGGESTED_INS:([^\]]*)\]", r"\1", glossary).replace("**", "")
    text = re.sub(r"\[(\w+)\]\(\S+?\)", r"\1", text).replace("[[", "").replace("]]", "")
    rows = [line.removeprefix("## ") for line in text.split("\n") if not line.startswith("| ---")]
    return "\n".join("\n".join(cell.strip() for cell in line.strip("|").split("|")) if line.startswith("|") else line for line in rows)


def check_doc(tool, glossary, is_kept_elsewhere=False):
    """Runs the command for walrus__glossary as a Google Doc whose last read saw OLD. Returns also what is then saved as read."""
    tool.doc |= {"title": NAME, "text": plain(glossary)}
    if is_kept_elsewhere:  # read then gives Markdown, in which backticks are marks too
        tool.doc["text"] = tool.doc["text"].replace("`", "")
        tool.text_from = f"/home/walrus/NN-pages/{NAME}.md"
    tool.read_text = glossary
    tool.snapshot.parent.mkdir(parents=True)
    tool.snapshot.write_text(json.dumps({"doc_id": "DOC9", "title": NAME, "read_at": "2026-12-24T19:00:00+00:00", "text": plain(OLD)}))
    return tool.run_doc(), json.loads(tool.snapshot.read_text(encoding="utf-8")).get("text_at_changed_paragraphs_cold_read")


def test_the_changed_entries_are_compared_with_all_glossaries_and_each_conflict_is_a_finding(tool):
    """The conflict between the two changed entries is listed once, at the first of them, although the check names it second."""
    tool.answer = lambda brief, start: answered(finding("long and stiff"))
    pairs = [
        ("walrus_whisker", "heron_leg", "easily_confused"),
        ("$walrus_tusk", "walrus_whisker", "two_meanings"),
        ("$walrus_tusk", "zebra_term", "contradiction"),
    ]
    tool.conflict_answer = lambda brief, start: compared(*(conflict(brief, *pair) for pair in pairs), cost=0.5)
    ran = tool.run(NEW, OLD, "--title", NAME)
    [brief] = ran.conflict_calls
    assert ids_to_compare(brief) == sorted(id_of(brief, name) for name in CHANGED)
    assert all(words in entries_in(brief)[id_of(brief, name)]["meaning"] for name, words in zip(CHANGED, ("It is long and stiff", "tooth"), strict=True))
    assert meaning("walrus_whisker") not in brief and all(text in brief for text in (UNUSED_MEANING, meaning("walrus_pool"), meaning("heron_nest")))
    assert all(meaning(terms[0]) in brief for terms in TERMS["heron__glossary"]) and meaning("heron_nest", "File") not in brief
    assert ran.code == 1 and ran["readers"] == 1 and ran["glossary_conflict_check"] is True and ran["cost_usd"] == pytest.approx(0.6)
    assert [(one["anchor"], one["anchor_found"]) for one in ran["findings"]] == [(text, True) for text in ("long and stiff", *CHANGED[:1] * 2, CHANGED[1])]
    assert {one["section"] for one in ran["findings"]} == {"Common"}
    problems = [one["problem"] for one in ran["findings"][1:]]
    others = [("heron_leg", "heron__glossary"), ("$walrus_tusk", NAME), ("zebra_term", "NN_glossary")]
    for (one, other, verdict), named in zip(pairs, others, strict=True):
        [problem] = [problem for problem in problems if f"{one} is taken for {other}." in problem]
        assert all(part in problem for part in (verdict, *named, f"Drop {other}."))
    assert [f"{one} is taken for {other}." in problems[2] for one, other, _ in pairs] == [False, False, True]


@pytest.mark.parametrize(
    ("text", "is_kept_elsewhere"),
    [
        pytest.param("It is long[+SUGGESTED_INS: and stiff].", False, id="with its suggestion accepted"),
        pytest.param("It is `long` **and** stiff.", True, id="with marks, on a page kept elsewhere"),
    ],
)
def test_the_changed_entry_of_a_doc_is_compared(tool, text, is_kept_elsewhere):
    tool.conflict_answer = lambda brief, start: compared(conflict(brief, "walrus_whisker", "heron_leg"))
    ran, saved = check_doc(tool, small_glossary({"walrus_whisker": text}, SECOND_TABLE), is_kept_elsewhere)
    [brief] = ran.conflict_calls
    assert ids_to_compare(brief) == [id_of(brief, "walrus_whisker")] and "SUGGESTED_" not in brief
    given = entries_in(brief)[id_of(brief, "walrus_whisker")]["meaning"]
    assert (re.sub(r"[`*]", "", given) if is_kept_elsewhere else given) == "It is long and stiff."  # whether the marks stay isn't promised
    assert ran.code == 1 and [one["anchor"] for one in ran["findings"]] == ["walrus_whisker"] and saved == tool.doc["text"]


def test_a_check_that_finds_no_conflict_is_clean(tool):
    ran = tool.run(NEW, OLD, "--title", NAME)
    assert ran.code == 0 and ran["findings"] == [] and ran["glossary_conflict_check"] is True and len(ran.conflict_calls) == 1


def test_a_conflict_is_kept_when_a_reader_fails(tool):
    tool.answer = lambda brief, start: NO_ANSWER
    tool.conflict_answer = lambda brief, start: compared(conflict(brief, "walrus_whisker", "heron_leg"))
    ran = tool.run(NEW, OLD, "--title", NAME)
    assert ran.code == 2 and [one["anchor"] for one in ran["findings"]] == ["walrus_whisker"]


TWO_ROWS = {**FIRST_TABLE, "walrus_tusk": "It is a big tooth."}


@pytest.mark.parametrize(
    ("new", "old", "options", "runs"),
    [
        pytest.param(NEW, OLD, ["--title", "Sea page"], False, id="the title is that of no glossary"),
        pytest.param(OLD.replace("The end.", "It ends here."), OLD, ["--title", NAME], False, id="a change outside the tables"),
        pytest.param(
            small_glossary(dict(reversed(TWO_ROWS.items())), SECOND_TABLE),
            small_glossary(TWO_ROWS, SECOND_TABLE),
            ["--title", NAME],
            False,
            id="a row only moved",
        ),
        pytest.param(OLD, small_glossary(TWO_ROWS, SECOND_TABLE), ["--title", NAME], False, id="a row only deleted"),
        pytest.param(NEW, OLD, ["--title", NAME, "--dry_run"], True, id="a dry run"),
    ],
)
def test_when_nothing_is_compared(tool, new, old, options, runs):
    """A dry run says that the check would run."""
    ran = tool.run(new, old, *options)
    assert ran.code == 0 and ran.conflict_calls == [] and ran["glossary_conflict_check"] is runs


def test_a_check_that_fails_once_is_started_again_with_the_time_that_is_left(tool):
    def answer(brief, start):
        if start == 1:
            time.sleep(1)
            return NO_ANSWER | {"cost_usd": 0.4}
        return compared(conflict(brief, "walrus_whisker", "heron_leg"), cost=0.2)

    tool.conflict_answer = answer
    ran = tool.run(NEW, OLD, "--title", NAME)
    assert ran.code == 1 and [one["anchor"] for one in ran["findings"]] == ["walrus_whisker"] and ran["cost_usd"] == pytest.approx(0.7)
    first, second = tool.conflict_timeouts
    assert first <= 60 and second <= 59


def unknown_entry(brief):
    return compared(conflict(brief, "walrus_whisker", "heron_leg") | {"pair": [id_of(brief, "walrus_whisker"), "e999"]})


@pytest.mark.parametrize(
    ("failure", "reader_finds", "with_doc"),
    [
        pytest.param(NO_ANSWER, False, True, id="error, with --doc"),
        pytest.param(answered_with({}), True, False, id="no conflicts in the answer, and a reader's finding"),
        pytest.param(unknown_entry, False, False, id="an entry that isn't in the brief"),
        pytest.param(OSError(28, "No space left on device"), True, False, id="OSError, and a reader's finding"),
    ],
)
def test_a_check_without_a_usable_answer_changes_nothing_but_says_what_was_not_compared(tool, failure, reader_finds, with_doc):
    """The command that it gives has each changed entry's name, also after a shell has read it."""

    def answer(brief, start):
        if isinstance(failure, OSError):
            raise failure
        return failure(brief) if callable(failure) else failure

    tool.conflict_answer, tool.conflict_check_fails = answer, True
    if reader_finds:
        tool.answer = lambda brief, start: answered(finding("long and stiff"))
    if with_doc:
        ran, saved = check_doc(tool, re.sub(r"[`\\]", "", NEW))
        assert saved == tool.doc["text"]
    else:
        ran = tool.run(NEW, OLD, "--title", NAME)
    tries = len(ran.conflict_calls)
    assert tries == 2 or (tries == 1 and isinstance(failure, OSError))  # a second try after an OSError isn't promised
    assert ran.code == int(reader_finds) and ran["glossary_conflict_check"] is True
    assert [one["anchor"] for one in ran["findings"]] == ["long and stiff"] * reader_finds
    for said in (ran.err, "\n".join(ran["warnings"])):
        assert failure is not NO_ANSWER or NO_ANSWER["reasons"][0] in said
        [terms] = re.findall(r"glossary_conflict_check (?:--file \S+ )*((?:--term (?:'[^']*'|\"[^\"]*\"|\S+) ?)+)", said)
        split = subprocess.run(["bash", "-c", f"printf '%s\\n' {terms}"], capture_output=True, text=True, check=True).stdout.split()
        assert split[::2] == ["--term"] * 2 and split[1].lstrip("#") == CHANGED[0] and split[3] == CHANGED[1]  # any name of an entry will do
