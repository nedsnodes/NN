"""New names and the reader that checks them against naming__AA (prose_review__contract, section 5)."""

import re
import subprocess

import pytest

from nn.pinfo.prose_review.changed_paragraphs_cold_read.tests.changed_paragraphs_cold_read_fakes__common import (
    NO_ANSWER,
    answered,
    answered_with,
    finding,
    paragraph,
    small_checkout,
)
from nn.pinfo.prose_review.tests.live_glossary__common import REPO, UNUSED_MEANING, checkout_meanings

# Three places, far apart. The name stands only in the one in the middle.
TEXT = [paragraph(number) for number in range(13)]
TEXT[6] = "It has a walrus_tusk here."
FIRST, LAST = "p01w1 p01w2", "p11w1 p11w2"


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
        pytest.param("It has a walrus_tusk.", None, "walrus_tusk_length", ["walrus_tusk"], id="main has only a longer name"),
        pytest.param("It has a walrus_tusk.", "The walrus_tusk_length.", "", ["walrus_tusk"], id="OLD has only a longer name"),
        pytest.param("It has a last_fast.", None, "", ["last_fast"], id="the glossary has only a longer name, #last_fast_review"),
        pytest.param("It has a walrus_draft.", None, "", ["walrus_draft"], id="only in a file that isn't committed"),
        pytest.param("It has a walrus_branch.", None, "", ["walrus_branch"], id="only on another branch"),
        pytest.param("Run it with --walrus_tusk 3.", None, "", ["walrus_tusk"], id="an option"),
        pytest.param("It has a walrus_tusk.\n\nWALRUS_TUSK is long.", None, "", ["walrus_tusk"], id="twice, the second time in capitals"),
        pytest.param("A sea_lion is #wet.\n\nIt costs $much with a __tail.", None, "", ["sea_lion", "#wet", "$much", "__tail"], id="several"),
        pytest.param("It has a walrus_tusk.\n\nThe walrus_tusk is old.", "The walrus_tusk is old.", "", [], id="in OLD, in a paragraph that stays"),
        pytest.param("It is a zebra_term.", None, "", [], id="in the live glossary"),
        pytest.param("It has a walrus_tusk.", None, "The walrus_tusk.", [], id="on main"),
        pytest.param("It has a sea_lion_photo.", None, "", [], id="in the path of a file on main"),
        pytest.param("It has a Walrus_Tusk.", None, "walrus_tusk", [], id="on main in small letters"),
        pytest.param("It has a walrus_tusk.", None, "#walrus_tusk", [], id="on main with #"),
        pytest.param("It is #walrus_tusk.", None, "walrus_tusk", [], id="on main without #"),
        pytest.param("It is a __walrus.", None, "sea__walrus", [], id="__ at the end of a longer name on main"),
        pytest.param("It costs $30 in #1195, a one-minute job.", None, "", [], id="numbers and hyphens"),
        pytest.param("Parent: walrus_sea · Status: #wet\n\n---\n\nIt is new.", None, "", [], id="in the header"),
        pytest.param("See docs/walrus_tusk and sea.walrus_tooth here.", None, "", [], id="after a / or a dot"),
    ],
)
def test_the_name_reader_runs_only_for_new_names(tool, new, old, on_main, new_names):
    tool.repo = small_checkout(tool.folder / "repo", {"page.md": f"Here is {on_main} on main.", "photos/sea_lion_photo.md": "Nothing."})
    tool.name_answer = lambda brief, start: answered()
    ran = tool.run(new, old)
    assert ran.code == 0 and ran["new_names"] == new_names and len(ran.name_calls) == (1 if new_names else 0)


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


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(NO_ANSWER, id="error"),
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


def test_a_finding_stands_where_a_changed_paragraph_has_the_name(tool):
    """An unchanged paragraph of the same place, under the heading before, has a longer name that starts with this one."""
    text = ["# Zebra one", "It is new.", "Here is #walrus_tusk_length.", "## Zebra two", "It is a #walrus_tusk."]
    tool.name_answer = lambda brief, start: answered(name_finding(name="WALRUS_TUSK"))
    ran = tool.run_changes(text, [1, 3, 4])
    assert ran.code == 1 and ran.counts == (3, 1, 1) and ran["new_names"] == ["#walrus_tusk"]
    [found] = ran["findings"]
    problem = found.pop("problem")
    assert found == {"section": "Zebra two", "anchor": "#walrus_tusk", "anchor_found": True}
    assert all(part in problem for part in ("It says nothing of its size.", "long_walrus_tooth", "naming__AA"))


def test_findings_on_names_and_the_others_are_in_the_order_of_the_text(tool):
    tool.answer = lambda brief, start: answered(finding(LAST), finding(FIRST))
    tool.name_answer = lambda brief, start: answered(name_finding())
    ran = tool.run_changes(TEXT, [1, 6, 11])
    assert ran.code == 1 and ran.counts == (3, 3, 1)
    assert [found["anchor"] for found in ran["findings"]] == [FIRST, "walrus_tusk", LAST]


@pytest.mark.parametrize(
    "failure", [OSError(2, "No such file or directory"), subprocess.TimeoutExpired(["git"], 5), None], ids=["OSError", "timeout", "exit 128"]
)
def test_when_git_cannot_search_no_name_counts_as_new(tool, failure):
    """Without a failure to raise, the checkout has no origin/main, so the real git ends with exit code 128."""
    tool.git_failure, tool.git_can_search = failure, False
    tool.repo = small_checkout(tool.folder / "repo", {"page.md": "Nothing."})
    subprocess.run(["git", "-C", str(tool.repo), "update-ref", "-d", "refs/remotes/origin/main"], check=True)
    tool.answer = lambda brief, start: answered(finding(FIRST))
    ran = tool.run_changes(TEXT, [1, 6])
    assert ran.code == 1 and ran["new_names"] == [] and [found["anchor"] for found in ran["findings"]] == [FIRST]
    assert any(cmd[0] == "git" for cmd in tool.runner_calls)
    assert all(re.search(r"\bgit\b|origin/main", said, re.IGNORECASE) for said in (ran.err, " ".join(ran["warnings"])))
