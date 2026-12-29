"""New names and the reader that checks them against naming__AA (prose_review__contract, section 5)."""

import json
import re
import subprocess

import pytest

from nn.pinfo.prose_review.changed_paragraphs_cold_read.tests.changed_paragraphs_cold_read_fakes__common import (
    NO_ANSWER,
    answered,
    answered_with,
    find_paragraphs,
    finding,
    paragraph,
    small_checkout,
)
from nn.pinfo.prose_review.tests.glossaries_list__common import TERMS, meaning
from nn.pinfo.prose_review.tests.live_glossary__common import REPO, UNUSED_MEANING, checkout_meanings

# Three places, far apart. The name stands only in the one in the middle.
TEXT = [paragraph(number) for number in range(13)]
TEXT[6] = "It has a walrus_tusk here."
FIRST = "p01w1 p01w2"


def name_finding(name="walrus_tusk", problem="It says nothing of its size.", better_name="long_walrus_tooth"):
    return {"name": name, "problem": problem, "better_name": better_name}


@pytest.mark.parametrize(
    ("new", "old", "on_main", "new_names"),
    [
        pytest.param("It has a walrus_tusk.", None, "", ["walrus_tusk"], id="words joined by _"),
        pytest.param("It has a walrus__tusk.", None, "", ["walrus__tusk"], id="words joined by __"),
        pytest.param("It is #walrus.", None, "The walrus", ["#walrus"], id="a # word, and main has the bare word"),
        pytest.param("It is $walrus.", None, "", ["$walrus"], id="a $ word"),
        pytest.param("It is a __walrus.", None, "", ["__walrus"], id="a __ word"),
        pytest.param(
            "It has a walrus_tusk.",
            None,
            "walrus_tusk_length, sea_walrus_tusk, sea__walrus_tusk, walrus_tusks",
            ["walrus_tusk"],
            id="main has only longer names",
        ),
        pytest.param("It has a walrus_tusk.", "The walrus_tusk_length.", "", ["walrus_tusk"], id="OLD has only a longer name"),
        pytest.param("It has a last_fast.", None, "", ["last_fast"], id="the glossary has only a longer name, #last_fast_review"),
        pytest.param("It has a walrus_draft.", None, "", ["walrus_draft"], id="only in a file that isn't committed"),
        pytest.param("It has a walrus_branch.", None, "", ["walrus_branch"], id="only on another branch"),
        pytest.param(r"It has a walrus\_tusk.", None, "", ["walrus_tusk"], id="written with a backslash"),
        pytest.param("It is walrus_tusk-based.", None, "", ["walrus_tusk"], id="before a hyphen"),
        pytest.param("It is the 2nd_walrus.", None, "", ["2nd_walrus"], id="starts with a digit"),
        pytest.param("Run it with --walrus_tusk 3.", None, "", ["walrus_tusk"], id="an option"),
        pytest.param("It has a walrus_tusk.\n\nWALRUS_TUSK is long.", None, "", ["walrus_tusk"], id="twice, the second time in capitals"),
        pytest.param("A sea_lion is #wet.\n\nIt costs $much with a __tail.", None, "", ["sea_lion", "#wet", "$much", "__tail"], id="several"),
        pytest.param("It has a walrus_tusk.\n\nThe walrus_tusk is old.", "The walrus_tusk is old.", "", [], id="in OLD, in a paragraph that stays"),
        pytest.param("The walrus_tusk is new.", r"The walrus\_tusk is old.", "", [], id="in OLD with a backslash"),
        pytest.param("It is a zebra_term.", None, "", [], id="in the live glossary"),
        pytest.param("It is a seal_term.", None, "", [], id="in the live glossary with a backslash"),
        pytest.param("It has a walrus_tusk.", None, "The walrus_tusk.", [], id="on main"),
        pytest.param("It has a walrus_tusk.", None, "walrus_tusk-based", [], id="on main before a hyphen"),
        pytest.param("It has a sea_lion_photo.", None, "", [], id="in the path of a file on main"),
        pytest.param("It has a Walrus_Tusk.", None, "walrus_tusk", [], id="on main in small letters"),
        pytest.param("It has a walrus_tusk.", None, r"walrus\_tusk", [], id="on main with a backslash"),
        pytest.param(r"It has a walrus\_tusk.", None, "walrus_tusk", [], id="with a backslash, and on main without"),
        pytest.param("It has a walrus_tusk.", None, "#walrus_tusk", [], id="on main with #"),
        pytest.param("It has a walrus_tusk.", None, "$walrus_tusk", [], id="on main with $"),
        pytest.param("It has a walrus_tusk.", None, "__walrus_tusk", [], id="on main with __"),
        pytest.param("It is #walrus_tusk.", None, "walrus_tusk", [], id="on main without #"),
        pytest.param("It is a __walrus.", None, "sea__walrus", [], id="__ at the end of a longer name on main"),
        pytest.param("It cost $30 in 2026_12, in #1195, a one-minute job.", None, "", [], id="numbers and hyphens"),
        pytest.param("Parent: walrus_sea · Status: #wet\n\n---\n\nIt is new.", None, "", [], id="in the header"),
        pytest.param("See docs/walrus_tusk and sea.walrus_tooth here.", None, "", [], id="after a / or a dot"),
    ],
)
def test_the_name_reader_runs_only_for_new_names(tool, new, old, on_main, new_names):
    tool.repo = small_checkout(tool.folder / "repo", {"page.md": f"Here is {on_main} on main.", "photos/sea_lion_photo.md": "Nothing."})
    tool.name_answer = lambda brief, start: answered()
    ran = tool.run(new, old)
    assert ran.code == 0 and ran["new_names"] == new_names and len(ran.name_calls) == (1 if new_names else 0)


@pytest.mark.parametrize(
    ("failure", "with_doc"),
    [(None, False), (subprocess.TimeoutExpired("nn-gdocs", 5), False), (None, True)],
    ids=["all reads work", "one read is too slow", "--doc"],
)
def test_a_name_in_any_glossary_is_not_new_and_the_reader_gets_the_one_of_the_owner(tool, three_glossaries, monkeypatch, failure, with_doc):
    """With --doc, the owner is the one that nn-gdocs gives, not the agent that runs the command. The page reader gets that glossary too."""
    if failure:
        three_glossaries.fail("heron__glossary", failure)  # its file has the name too
    tool.name_answer = lambda brief, start: answered()
    text = "It has a heron_leg and a crab_claw.\n"
    if with_doc:
        monkeypatch.setenv("NN_AGENT_NAME", "heron_manager")
        tool.owner, tool.doc["text"] = "walrus_manager", f"It stays.\n\n{text}"
        tool.snapshot.parent.mkdir(parents=True)
        tool.snapshot.write_text(json.dumps({"doc_id": "DOC9", "title": "Sea page", "read_at": "2026-12-24T19:00:00+00:00", "text": "It stays.\n"}))
        ran = tool.run_doc()
    else:
        ran = tool.run(f"Owner: walrus_manager · Status: draft\n\n---\n\n{text}")
    assert ran.code == 0 and ran["new_names"] == ["crab_claw"]
    [brief], [context] = ran.calls, tool.contexts
    assert len(ran.page_calls) == int(with_doc)
    for given in (context + brief, *ran.page_calls):
        assert UNUSED_MEANING in given and meaning("walrus_whisker") in given
        assert [term for terms in TERMS["heron__glossary"] for term in terms for source in ("Live", "File") if meaning(term, source) in given] == []
    assert ("heron__glossary" in " ".join(ran.result.get("warnings", []))) == bool(failure)


def test_what_the_name_reader_gets(tool):
    """The two places are so long that each has another reader of its own."""
    long = [paragraph(number, 300 if number in (1, 6) else 8) for number in range(8)]
    long[6] += " It has a walrus_tusk."
    tool.name_answer = lambda brief, start: answered()
    ran = tool.run_changes(long, [1, 6], "--title", "The sea guide")
    [brief] = ran.name_calls
    given = tool.name_contexts[0] + brief
    rules = [line for line in (REPO / "src/nn/pinfo/naming__AA.md").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert rules and all(line in given for line in rules) and "The sea guide" in given
    first, second = ran.place_texts
    assert second in brief and long[1] not in given and first not in given
    assert brief.replace(second, "").count("walrus_tusk") >= 1  # the list of the new names
    assert UNUSED_MEANING not in given and [meaning for meaning in checkout_meanings() if meaning in given] == []
    assert ran.code == 0 and ran.counts == (2, 2, 2)
    assert sorted((first in other, second in other) for other in ran.calls) == [(False, True), (True, False)]


def test_one_name_reader_gets_all_new_names_and_every_place_that_has_one(tool):
    text, names = list(TEXT), ["sea_lion", "#wet", "$much", "walrus_tusk"]
    text[1], text[6], text[11] = "A sea_lion is #wet.", paragraph(6), "It costs $much with a walrus_tusk."
    tool.name_answer = lambda brief, start: answered()
    ran = tool.run_changes(text, [1, 11])
    [brief] = ran.name_calls
    places = ran.place_texts
    assert ran.code == 0 and ran["new_names"] == names and len(places) == 2 and all(place in brief for place in places)
    for place in places:
        brief = brief.replace(place, "")
    assert all(name in brief for name in names)  # in the list of the new names


def test_the_name_reader_gets_only_the_part_of_a_split_place_that_has_the_name(tool):
    """The part's first paragraph is also the last one that the first part shows, so the name stands below it."""
    text = [paragraph(number, {1: 300, 2: 200}.get(number, 8)) for number in range(6)]
    text[3] += " It has a walrus_tusk."
    tool.name_answer = lambda brief, start: answered()
    ran = tool.run_changes(text, [1, 2, 3])
    assert ran.code == 0 and ran.counts == (3, 1, 2)
    [brief], [first, second] = ran.name_calls, ran.place_texts
    assert second in brief and first not in brief
    assert find_paragraphs(brief, text) == [1, 2, 3, 4]


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(NO_ANSWER, id="error"),
        pytest.param(answered_with({"output_state": "error", "findings": []}), id="error in the answer itself"),
        pytest.param(answered_with({}), id="findings is missing"),
        pytest.param(answered_with({"findings": "none"}), id="findings is a text"),
        pytest.param(answered(name_finding(), name_finding(name="sea_lion")), id="a name that isn't new"),
        pytest.param(answered(name_finding(problem=" ")), id="a blank problem"),
        pytest.param(answered(name_finding(better_name=" ")), id="a blank better_name"),
        pytest.param(answered_with({"findings": [{"name": "walrus_tusk", "problem": "It is short."}]}), id="no better_name"),
    ],
)
def test_a_name_reader_that_fails_twice_is_never_clean(tool, failure):
    tool.answer = lambda brief, start: answered(finding(FIRST))
    tool.name_answer = lambda brief, start: failure
    ran = tool.run_changes(TEXT, [1, 6])
    assert ran.code == 2 and len(ran.name_calls) == 2
    assert [found["anchor"] for found in ran["findings"]] == [FIRST]


def test_a_name_reader_that_fails_once_counts_by_its_second_answer(tool):
    first_try = answered(name_finding(problem=" "), cost=0.4)
    tool.name_answer = lambda brief, start: first_try if start == 1 else answered(name_finding(), cost=0.2)
    ran = tool.run_changes(TEXT, [1, 6])
    assert ran.code == 1 and [found["anchor"] for found in ran["findings"]] == ["walrus_tusk"]
    assert len(ran.name_calls) == 2 and ran["readers"] == 1 and ran["cost_usd"] == pytest.approx(0.7)


@pytest.mark.parametrize("written", ["#walrus_tusk", r"#walrus\_tusk"], ids=["plain", "with a backslash"])
def test_a_finding_stands_where_a_changed_paragraph_has_the_name(tool, written):
    """An unchanged paragraph of the same place, under the heading before, has a longer name that starts with this one."""
    text = ["# Zebra one", "It is new.", "Here is #walrus_tusk_length.", "## Zebra two", f"It is a {written}."]
    tool.name_answer = lambda brief, start: answered(name_finding(name="WALRUS_TUSK"))
    ran = tool.run_changes(text, [1, 3, 4])
    assert ran.code == 1 and ran.counts == (3, 1, 1) and ran["new_names"] == ["#walrus_tusk"]
    [found] = ran["findings"]
    problem = found.pop("problem")
    assert found == {"section": "Zebra two", "anchor": "#walrus_tusk", "anchor_found": True}
    assert all(part in problem for part in ("It says nothing of its size.", "long_walrus_tooth", "naming__AA"))


def test_findings_on_names_and_the_others_are_in_the_order_of_the_text(tool):
    """The new names stand in two places, and the name reader gets both in one brief."""
    text = [paragraph(number) for number in range(17)]
    text[6], text[11] = "A walrus_tusk is on the #sea_lion.", "A __tail costs $much."
    last = "p15w1 p15w2"
    names = ["walrus_tusk", "#sea_lion", "__tail", "$much"]
    tool.answer = lambda brief, start: answered(finding(last), finding(FIRST))
    tool.name_answer = lambda brief, start: answered(*(name_finding(name, f"About {name}.") for name in reversed(names)))
    ran = tool.run_changes(text, [1, 6, 11, 15])
    assert ran.code == 1 and ran.counts == (4, 4, 1) and ran["new_names"] == names
    [brief], [other] = ran.name_calls, ran.calls
    assert [(place in brief, place in other) for place in ran.place_texts] == [(False, True), (True, True), (True, True), (False, True)]
    listed = brief.replace(ran.place_texts[1], "").replace(ran.place_texts[2], "")
    assert all(name in listed for name in names)
    assert [found["anchor"] for found in ran["findings"]] == [FIRST, *names, last]
    assert all(f"About {name}." in found["problem"] for name, found in zip(names, ran["findings"][1:5], strict=True))


NO_ORIGIN_MAIN = subprocess.CompletedProcess(["git"], 128, "", "fatal: unable to resolve revision: origin/main")


@pytest.mark.parametrize(
    "failure", [OSError(2, "No such file or directory"), subprocess.TimeoutExpired(["git"], 5), NO_ORIGIN_MAIN], ids=["OSError", "timeout", "exit 128"]
)
def test_when_git_cannot_search_no_name_counts_as_new(tool, failure):
    """In the last case, main gets no repo, so the fake checks that git is called for the checkout that holds the code."""
    tool.git_failure = failure
    if failure is NO_ORIGIN_MAIN:
        tool.repo = None
    tool.answer = lambda brief, start: answered(finding(FIRST))
    ran = tool.run_changes(TEXT, [1, 6])
    assert ran.code == 1 and ran["new_names"] == [] and [found["anchor"] for found in ran["findings"]] == [FIRST]
    assert any(cmd[0] == "git" for cmd in tool.runner_calls)
    assert all(re.search(r"\bgit\b|origin/main", said, re.IGNORECASE) for said in (ran.err, " ".join(ran["warnings"])))
