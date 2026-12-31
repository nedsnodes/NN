"""The source checker of changed_paragraphs_cold_read, which --sources starts (prose_review__contract, section 5, Source check)."""

import pytest

from nn.pinfo.prose_review.changed_paragraphs_cold_read.tests.changed_paragraphs_cold_read_fakes__common import (
    NO_ANSWER,
    answered,
    answered_with,
    finding,
    join,
    paragraph,
)

CHECKER, PLACE = "source_checker", "place_reader"
HEADER = "Parent: walrus__AA · Owner: walrus_manager · Status: #live\n\n---\n\n"
OLD_ONE, NEW_ONE = paragraph(1), paragraph(2)
KINDS = ["limit_left_out", "contradicted", "more_than_the_source", "not_supported"]


def of_source(claim, kind="contradicted", **more):
    return {"claim": claim, "kind": kind, "problem": f"The source says otherwise of {claim}.", "better": f"Better than {claim}."} | more


def in_log(ran, tool, reader):
    """The findings of this reader in the log of reviews, by their IDs."""
    line = tool.run_line()
    assert reader in {one["reader"] for one in line["readers"]} and line["run_id"] == ran.review_run_id
    return {found["id"]: found for found in line["findings"] if found["found_by"] == [reader]}


def test_the_source_checker_sees_all_and_none_of_its_findings_is_lost(tool):
    """One claim stands in the paragraph that hasn't changed, and one nowhere. The order isn't that of the text."""
    long_one = "\n".join(f"Row {number} of the long table holds nothing new." for number in range(6_500)) + "\nThe last row is about the narwhal."
    texts = [long_one, "The other file is about the beluga.\n"]
    assert 290_000 < len(long_one) < 310_000
    sources = [tool.write(f"source_{number}.txt", text) for number, text in enumerate(texts)]
    given = [of_source(claim, kind) for claim, kind in zip(("p02w3 p02w4", "p99w1", "p01w2 p01w3", "p02w1"), KINDS, strict=True)]
    tool.source_answer = lambda brief, start: answered(*given)
    ran = tool.run(HEADER + join([OLD_ONE, NEW_ONE]), HEADER + join([OLD_ONE, "It was different."]), "--sources", *sources)
    assert (ran.code, ran["output_state"], ran["findings"], ran["source_checker"], ran["readers"]) == (1, "findings_listed", [], True, 1)
    found = ran["source_findings"]
    assert [{field: one[field] for field in given[0]} for one in found] == given
    assert [one["claim_found"] for one in found] == [True, False, True, True] and all(one["found_by"] == [CHECKER] for one in found)
    logged = in_log(ran, tool, CHECKER)
    assert [(logged[one["id"]]["severity"], logged[one["id"]]["quote"]) for one in found] == [(one["kind"], one["claim"]) for one in given]
    [brief] = ran.source_calls
    before_text, _, text = brief.partition("===== THE TEXT =====\n")
    for number, (path, source) in enumerate(zip(sources, texts, strict=True), 1):
        assert before_text.partition(f"===== SOURCE {number}: {path} =====\n")[2].startswith(source.strip())
    assert [line for line in text.splitlines() if "p01w" in line or "p02w" in line] == [OLD_ONE, NEW_ONE] and "walrus__AA" not in brief


@pytest.mark.parametrize("finds", [True, False])
def test_the_source_checker_runs_also_if_no_paragraph_changed(tool, finds):
    text = join([OLD_ONE, NEW_ONE])
    tool.source_answer = lambda brief, start: answered(*[of_source("p01w1")] * finds)
    ran = tool.run(text, text, "--sources", tool.write("source.txt", "It is about the beluga."))
    assert (ran.code, ran["output_state"], len(ran["source_findings"])) == ((1, "findings_listed", 1) if finds else (0, "clean", 0))
    assert len(ran.source_calls) == 1 and ran.calls == ran.general_calls == [] and ran["readers"] == 0


def test_the_findings_on_the_sources_stand_apart_from_the_others(tool):
    """The general_prompt_reader answers and finds nothing, so nobody else named what the place_reader found."""
    tool.general_first = 1
    tool.answer = lambda brief, start: answered(finding("p01w1"))
    tool.source_answer = lambda brief, start: answered(of_source("p01w1"))
    ran = tool.run(join([OLD_ONE]), None, "--sources", tool.write("source.txt", "It is about the beluga."))
    assert ran.code == 1 and [one["anchor"] for one in ran["findings"]] == [one["claim"] for one in ran["source_findings"]] == ["p01w1"]
    [of_place] = in_log(ran, tool, PLACE).values()
    assert of_place["repeats_judged"] is True and [of_place["id"]] == ran.finding_ids and ran["source_findings"][0]["id"] not in ran.finding_ids


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(NO_ANSWER, id="error"),
        pytest.param(answered_with({}), id="findings is missing"),
        pytest.param(answered(of_source("p01w1"), of_source("p01w2", "wrong")), id="another kind"),
        pytest.param(answered(of_source("p01w1"), of_source("p01w2", better=" ")), id="a blank better"),
    ],
)
def test_a_source_checker_that_fails_twice_is_never_clean(tool, failure):
    tool.answer = lambda brief, start: answered(finding("p01w1"))
    tool.source_answer = lambda brief, start: failure
    ran = tool.run(join([OLD_ONE]), None, "--sources", tool.write("source.txt", "It is about the beluga."))
    assert (ran.code, ran["output_state"], len(ran.source_calls)) == (2, "error", 2)
    assert [one["anchor"] for one in ran["findings"]] == ["p01w1"] and "source_findings" not in ran.result


@pytest.mark.parametrize(
    ("place_fails", "source_failures", "is_only_reader", "code"),
    [
        pytest.param(True, 0, False, 2, id="only another reader fails"),
        pytest.param(False, 2, True, 2, id="the only reader fails twice"),
        pytest.param(False, 1, False, 1, id="it fails once"),
    ],
)
def test_what_a_failed_reader_leaves_of_the_findings_on_the_sources(tool, place_fails, source_failures, is_only_reader, code):
    text = join([OLD_ONE])
    tool.answer = lambda brief, start: NO_ANSWER if place_fails else answered()
    tool.source_answer = lambda brief, start: NO_ANSWER if start <= source_failures else answered(of_source("p01w1"))
    ran = tool.run(text, text if is_only_reader else None, "--sources", tool.write("source.txt", "It is about the beluga."))
    assert ran.code == code and len(ran.source_calls) == max(source_failures, 1 + (source_failures == 1))
    assert [one["claim"] for one in ran.result.get("source_findings", [])] == ([] if source_failures == 2 else ["p01w1"])


@pytest.mark.parametrize("content", [None, b"\xff\xfe\x00", b" \n\n"], ids=["missing", "not UTF-8", "blank"])
def test_a_source_that_can_not_be_read_stops_the_read(tool, content):
    good, bad = tool.write("good.txt", "It is about the beluga."), tool.folder / "bad_one.txt"
    if content is not None:
        bad.write_bytes(content)
    ran = tool.run(join([OLD_ONE]), None, "--sources", good, bad)
    assert (ran.code, ran["output_state"], ran.calls, ran.source_calls) == (2, "error", [], []) and "bad_one.txt" in " ".join(ran["reasons"])


def test_sources_that_are_too_long_together_stop_the_read(tool):
    """None is cut short."""
    sources = [tool.write(f"source_{number}.txt", "beluga " * 28_572 + "whale") for number in range(2)]
    assert all(path.stat().st_size > 200_000 for path in sources)
    ran = tool.run(join([OLD_ONE]), None, "--sources", *sources)
    assert (ran.code, ran["output_state"], ran.calls, ran.source_calls) == (2, "error", [], [])
