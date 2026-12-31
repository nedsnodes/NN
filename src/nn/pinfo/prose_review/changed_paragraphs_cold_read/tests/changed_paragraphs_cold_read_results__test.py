"""What the readers' answers become: a failed reader is never clean, and no finding is lost (prose_review__contract, section 5)."""

import threading

import pytest

from nn.pinfo.prose_review.changed_paragraphs_cold_read.tests.changed_paragraphs_cold_read_fakes__common import (
    FIELDS,
    NO_ANSWER,
    PLAN_FIELDS,
    answered,
    answered_with,
    finding,
    join,
    paragraph,
)
from nn.pinfo.prose_review.tests.live_glossary__common import LIVE_MEANINGS, checkout_meanings, checkout_texts_in

# Two places, far apart and so long that each has a reader of its own
TWO = [paragraph(number, 300 if number in (1, 6) else 8) for number in range(8)]
FIRST, SECOND = "p01w1 ", "p06w1 "  # each stands only in one reader's brief
UNPARSED_ANSWER = {"output_state": "unparsed_answer", "reasons": ["the answer is not a JSON object"], "result": "Sorry, no.", "cost_usd": 0.1, "wall_s": 1}


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(NO_ANSWER, id="error"),
        pytest.param(UNPARSED_ANSWER, id="unparsed answer"),
        pytest.param(answered_with({"output_state": "error", "findings": []}), id="error in the answer itself"),
        pytest.param(answered_with({}), id="findings is missing"),
        pytest.param(answered_with({"findings": "none"}), id="findings is a text"),
        pytest.param(answered_with({"findings": [finding("p06w1"), {"anchor": "p06w2", "problem": " "}]}), id="a blank problem"),
    ],
)
def test_a_reader_that_fails_twice_is_never_clean(tool, failure):
    tool.answer = lambda brief, start: failure if SECOND in brief else answered()
    ran = tool.run_changes(TWO, [1, 6])
    assert ran.code == 2 and ran["readers"] == 2
    assert sorted(ran.calls.count(brief) for brief in ran.briefs) == [1, 2]
    assert any(ran["reasons"][0] in line for line in ran.err.splitlines())


@pytest.mark.parametrize("failure", [NO_ANSWER, OSError(28, "No space left on device")], ids=["no answer", "OSError"])
def test_the_findings_of_the_others_are_listed_beside_a_failed_reader(tool, failure):
    def answer(brief, start):
        if SECOND not in brief:
            return answered(finding("p01w1 p01w2"), cost=0.3)
        if isinstance(failure, OSError):
            raise failure
        return failure

    tool.answer = answer
    ran = tool.run_changes(TWO, [1, 6])
    assert ran.code == 2 and [found["anchor"] for found in ran["findings"]] == ["p01w1 p01w2"]
    assert len(ran.calls) == 3 and ran["cost_usd"] == pytest.approx(0.3)


@pytest.mark.parametrize(("failures", "code", "found"), [(2, 2, ["p01w1 p01w2"]), (1, 0, [])], ids=["twice", "once, and the others find nothing"])
def test_a_page_reader_that_fails(tool, failures, code, found):
    tool.answer = lambda brief, start: answered(*map(finding, found))
    tool.page_answer = lambda brief, start: NO_ANSWER if start <= failures else answered()
    ran = tool.run_changes(TWO, [1])
    assert ran.code == code and [one["anchor"] for one in ran["findings"]] == found
    assert len(ran.page_calls) == 2 and ran["readers"] == 1


def test_a_reader_that_fails_once_counts_by_its_second_answer(tool):
    first_try = answered_with({"findings": None}) | {"cost_usd": 0.4}
    tool.answer = lambda brief, start: first_try if start == 1 else answered(finding("p01w1 p01w2"), cost=0.1)
    ran = tool.run_changes(TWO, [1])
    assert ran.code == 1 and [found["anchor"] for found in ran["findings"]] == ["p01w1 p01w2"]
    assert len(ran.calls) == 2 and len(ran.briefs) == ran["readers"] == 1 and ran["cost_usd"] == pytest.approx(0.5)


@pytest.mark.parametrize(
    ("name", "content", "options"),
    [
        ("new.md", None, ["--dry_run"]),
        ("new.md", b"\xff\xfe\x00", []),
        ("new.md", b" \n\n", ["--dry_run"]),
        ("old.md", None, []),
        ("old.md", b"\xff\xfe\x00", ["--dry_run"]),
    ],
    ids=["no NEW", "NEW is not UTF-8", "NEW is blank", "no OLD", "OLD is not UTF-8"],
)
def test_a_file_that_cannot_be_read_is_an_error(tool, name, content, options):
    paths = {"new.md": tool.write("new.md", join(TWO)), "old.md": tool.write("old.md", join(TWO))}
    if content is None:
        paths[name].unlink()
    else:
        paths[name].write_bytes(content)
    ran = tool.start("--file", paths["new.md"], "--old_file", paths["old.md"], *options)
    assert ran.code == 2 and ran.calls == []


# Findings


def test_findings_are_in_the_order_of_the_text_and_none_is_lost(tool):
    """The last of three readers finishes first, which it can only do if they run at the same time. The second one's place holds a heading in its middle, and it gives five findings, the last one first."""
    paragraphs = [paragraph(number, 180 if number in (1, 7, 9, 14) else 8) for number in range(17)]
    paragraphs[4], paragraphs[8] = "# Zebra one", "## Zebra **two**"
    in_order = {1: ["p01w5 p01w6"], 7: ["p07w1 p07w2", "p07w9", "p07w20", "p09w3", "p09w50 p09w51"], 14: ["p14w7"]}
    last_is_done, in_time = threading.Event(), []

    def answer(brief, start):
        [mine] = [number for number in in_order if paragraphs[number] in brief]
        if mine == 14:
            last_is_done.set()
        else:
            in_time.append(last_is_done.wait(5))
        return answered(*(finding(anchor, f"About {anchor}.") for anchor in reversed(in_order[mine])))

    tool.answer = answer
    ran = tool.run_changes(paragraphs, [1, 7, 9, 14])
    anchors = [anchor for group in in_order.values() for anchor in group]
    assert ran.code == 1 and ran.counts == (4, 3, 3) and in_time == [True, True]
    assert [(found["anchor"], found["problem"]) for found in ran["findings"]] == [(anchor, f"About {anchor}.") for anchor in anchors]
    assert [found["section"] for found in ran["findings"]][:4] == [None, *["Zebra one"] * 3]
    assert all(found["anchor_found"] is True for found in ran["findings"])
    below = {found["section"].replace("*", "") for found in ran["findings"][4:]}
    assert below == {"Zebra two"}


NOT_FOUND = [("p99w1", False, "Zebra one"), (None, False, "Zebra one")]


def run_with_lost_places(tool, changed, *found):
    """The first reader gives two findings whose place isn't in the text, and after them those found. The second gives one that is found."""
    tool.answer = lambda brief, start: answered(finding("p99w1"), finding(None), *map(finding, found)) if FIRST in brief else answered(finding("p06w1"))
    ran = tool.run_changes(["# Zebra one", *TWO[1:]], changed)
    assert ran.code == 1
    return [(one["anchor"], one["anchor_found"], one["section"]) for one in ran["findings"]]


def test_findings_without_a_place_in_the_text_stay_after_the_others_of_their_reader(tool):
    first, *lost, last = run_with_lost_places(tool, [1, 6], "p01w9")
    assert (first, last) == (("p01w9", True, "Zebra one"), ("p06w1", True, "Zebra one"))
    assert sorted(lost, key=str) == NOT_FOUND


def test_findings_without_a_place_in_the_text_count_also_when_there_are_no_others(tool):
    assert sorted(run_with_lost_places(tool, [1]), key=str) == NOT_FOUND


@pytest.mark.parametrize("anchor", ["p01w1   p01w2\np01w3", '"p01w1 p01w2..."', "“p01w300.”"], ids=["spaces", "quotation marks and dots", "curly ones"])
def test_an_anchor_may_differ_in_spaces_and_at_its_ends(tool, anchor):
    tool.answer = lambda brief, start: answered(finding(anchor))
    [found] = tool.run_changes(TWO, [1])["findings"]
    assert found["anchor_found"] is True


def test_an_anchor_is_looked_for_with_its_last_dot_first(tool):
    tool.answer = lambda brief, start: answered(finding("a step in a state machine."))
    text = ["# Zebra one", "It is a step in a state machine that runs.", "## Zebra two", "This is a step in a state machine."]
    [found] = tool.run_changes(text, [1, 3])["findings"]
    assert found["anchor_found"] is True and found["section"] == "Zebra two"


def test_an_anchor_may_hold_the_mark_of_a_changed_paragraph(tool):
    tool.answer = lambda brief, start: answered(finding(next(line for line in brief.splitlines() if FIRST in line)))
    [found] = tool.run_changes(TWO, [1])["findings"]
    assert found["anchor_found"] is True and found["anchor"] != TWO[1]


# One ordinary run


def test_an_ordinary_run_and_its_dry_run(tool):
    new, old = join([f"{TWO[0]} It has a walrus_tusk.", *TWO[1:]]), join(["It was different.", *TWO[1:]])
    tool.answer = lambda brief, start: answered(finding("p00w1"))
    tool.general_first = 1
    tool.name_answer = lambda brief, start: answered()
    planned = tool.run(new, old, "--dry_run", on_stdin=True)
    assert planned.code == 0 and planned["dry_run"] is True and planned.calls == planned.logs == []
    ran = tool.run(new, old, on_stdin=True)
    [given] = [context + brief for context, brief in zip(tool.contexts, ran.calls, strict=True)]
    assert all(meaning in given for meaning in LIVE_MEANINGS.values()) and checkout_texts_in(given) == [] and "glossary" not in ran.err.lower()
    assert ran.code == 1 and set(ran.result) == FIELDS and ran["title"] == "new" and ran.counts == (1, 1, 1)
    assert ran["new_names"] == ["walrus_tusk"] and len(ran.name_calls) == 1
    assert ran["findings"] == [{"section": None, "anchor": "p00w1", "problem": finding("")["problem"], "anchor_found": True, "found_by": ["place_reader"]}]
    assert set(planned.result) == PLAN_FIELDS | {"dry_run"}
    assert all(planned[field] == ran[field] for field in PLAN_FIELDS - {"output_state", "general_prompt_readers"})
    assert planned["general_prompt_readers"]["started"] == ran["general_prompt_readers"]["started"] == 1
    [log] = ran.logs
    log["findings"] = [{field: value for field, value in found.items() if field != "id"} for found in log["findings"]]
    assert {field: log[field] for field in FIELDS} == ran.result and set(log) - {"review_run_id"} == FIELDS | {"time_utc", "place_texts"}
    assert (tool.folder / "new.md").read_text(encoding="utf-8") == new
    tool.glossary_failure = OSError(2, "No such file or directory")
    without_live = tool.run(new, old, on_stdin=True)
    [given] = [context + brief for context, brief in zip(tool.contexts, without_live.calls, strict=True)]
    assert without_live.code == 1 and all(meaning in given for meaning in checkout_meanings()) and "Live: " not in given
    assert "glossary" in without_live.err.lower() and "glossary" in " ".join(without_live["warnings"]).lower()


def test_a_log_that_cannot_be_written_changes_nothing_else(tool):
    tool.answer = lambda brief, start: answered(finding("p01w1"))
    logged = tool.run_changes(TWO, [1])
    for path in tool.log_folder.iterdir():
        path.unlink()
    tool.log_folder.rmdir()
    tool.log_folder.write_text("in the way", encoding="utf-8")
    ran = tool.run_changes(TWO, [1])
    assert ran.code == logged.code == 1 and ran["findings"] == logged["findings"]
    assert "log" in ran.err and "log" not in logged.err and "log" in " ".join(ran["warnings"])
