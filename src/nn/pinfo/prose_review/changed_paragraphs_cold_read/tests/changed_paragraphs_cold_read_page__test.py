"""The page reader, and the quick read of a Google Doc with --doc (prose_review__contract, section 5)."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from nn.pinfo.prose_review.changed_paragraphs_cold_read.tests.changed_paragraphs_cold_read_fakes__common import NO_ANSWER, answered, finding, join, paragraph

# The page reader

HEADER = "Parent: walrus__AA · Owner: walrus_manager · Status: #live\n\n---\n\n"
PAGE = [paragraph(number) for number in range(14)]
PAGE[4], PAGE[10] = "# Zebra one", "## Zebra two"
DELETED = "It was here before."


def test_the_page_reader_sees_the_whole_page_and_its_findings_stand_beside_the_others(tool):
    """Its first finding is about the deletion: no other reader gets the paragraph that no longer fits."""
    old = [*PAGE[:6], DELETED, *PAGE[6:]]
    old[2], old[9] = "It had other words.", "It was different too."  # paragraphs 2 and 8 of PAGE
    tool.answer = lambda brief, start: answered(finding("p08w1 p08w2"))
    tool.page_answer = lambda brief, start: answered(finding("p12w1 p12w2"), finding("p02w1 p02w2"))
    ran = tool.run(HEADER + join(PAGE), HEADER + join(old))
    [given] = ran.page_calls
    assert join(PAGE).strip() in given and DELETED in given and "walrus__AA" not in given
    assert all(given.count(PAGE[number]) >= 2 for number in (2, 8))  # in the page, and as what changed
    assert [brief for brief in ran.calls if PAGE[12] in brief or DELETED in brief] == []
    assert ran.code == 1 and ran.counts == (2, 2, 1)
    found = [(one["anchor"], one["anchor_found"], one["section"]) for one in ran["findings"]]
    assert found == [("p02w1 p02w2", True, None), ("p08w1 p08w2", True, "Zebra one"), ("p12w1 p12w2", True, "Zebra two")]


@pytest.mark.parametrize(
    ("new", "old", "options"),
    [
        pytest.param(join(PAGE), None, [], id="no OLD"),
        pytest.param(join(PAGE[:2]), "It had other words.\n", [], id="every paragraph changed"),
        pytest.param(join([*PAGE[1:], PAGE[0]]), join(PAGE), [], id="a paragraph only moved"),
        pytest.param(f"## One\n\n{join(PAGE[:2])}", f"## One\n\n{join(['It had other words.', PAGE[1]])}", ["--title", "sea__messages"], id="messages"),
    ],
)
def test_when_no_page_reader_runs(tool, new, old, options):
    assert tool.run(new, old, *options).page_calls == []


# --doc

BASE = [paragraph(number) for number in range(12)]
FIRST = [*BASE[:2], "The first change is here.", *BASE[3:]]
BOTH = [*FIRST[:8], "The second change is here.", *FIRST[9:]]


def save_snapshot(tool, **more):
    """The doc's cold_read_snapshot, after a full read by another session and then a fast one."""
    record = {"doc_id": "DOC9", "title": "Sea page", "read_at": "2026-12-24T19:00:00+00:00", "revision_id": "R1", "text": join(BASE), "session_id": "s0"}
    record |= {"readers": ["defect_hunt"], "models": ["some-model"], "context": "minimal", "findings": [{"anchor": "p01w1", "problem": "Why?"}]}
    record |= {"full_read_text": "An older text.", "full_read_at": "2026-12-20T19:00:00+00:00", "full_read_fingerprint": "v1:a", "full_read_session_id": "s0"}
    record |= more
    tool.snapshot.parent.mkdir(parents=True, exist_ok=True)
    tool.snapshot.write_text(json.dumps(record), encoding="utf-8")
    return record


def quick_read(text, at="2026-12-25T19:00:00+00:00", session="s1"):
    return {"quick_read_text": join(text), "quick_read_at": at, "quick_read_session_id": session}


FIXED = quick_read(FIRST) | {"quick_read_fixes_included": True}
FINDS, FAILS = answered(finding("p01w1 p01w2")), NO_ANSWER


@pytest.mark.parametrize(
    ("new", "earlier", "answers", "options", "code", "changed", "page_starts", "saved"),
    [
        pytest.param(FIRST, {}, {}, [], 0, FIRST[2:3], 1, True, id="changed since the whole read"),
        pytest.param(BOTH, FIXED, {}, [], 0, BOTH[8:9], 1, True, id="changed since the last quick read"),
        pytest.param(FIRST, {}, {"answer": FINDS}, [], 1, FIRST[2:3], 1, True, id="a finding"),
        pytest.param([*BASE[1:], BASE[0]], {}, {}, [], 0, [], 0, True, id="only moved"),
        pytest.param(BASE[1:], {}, {}, [], 0, [], 1, True, id="only deleted"),
        pytest.param(BASE[1:], {}, {"page_answer": FINDS}, [], 1, [], 1, True, id="only deleted, and a finding"),
        pytest.param(FIRST, {}, {"answer": FAILS}, [], 2, FIRST[2:3], 1, False, id="a reader fails"),
        pytest.param(BASE[1:], {}, {"page_answer": FAILS}, [], 2, [], 2, False, id="the page reader, the only one, fails"),
        pytest.param(FIRST, {}, {}, ["--dry_run"], 0, [], 0, False, id="a dry run"),
    ],
)
def test_what_a_quick_read_of_a_doc_reads_and_saves(tool, monkeypatch, new, earlier, answers, options, code, changed, page_starts, saved):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s2")
    tool.doc["text"] = join(new)
    before, bytes_before = save_snapshot(tool, **earlier), tool.snapshot.read_bytes()
    for name, given in answers.items():
        setattr(tool, name, lambda brief, start, given=given: given)
    started = datetime.now(UTC)
    ran = tool.run_doc(*options)
    assert ran.code == code and ran["output_state"] == {0: "clean", 1: "findings_listed", 2: "error"}[code] and ran["title"] == "Sea page"
    assert bool(ran.calls) == bool(changed) and (ran.marked(new) if ran.calls else []) == changed and len(ran.page_calls) == page_starts
    if new == BASE[1:]:
        assert ran["changed_paragraphs"] == 0 and all(BASE[0] in given for given in ran.page_calls)
    if not saved:
        assert tool.snapshot.read_bytes() == bytes_before
        return
    after = json.loads(tool.snapshot.read_text(encoding="utf-8"))
    read_at = datetime.fromisoformat(after["quick_read_at"])
    assert started - timedelta(seconds=1) <= read_at <= datetime.now(UTC)
    others = {field: value for field, value in before.items() if field != "quick_read_fixes_included"}
    assert after == others | quick_read(new, after["quick_read_at"], "s2")


@pytest.mark.parametrize(
    ("state", "code", "output_state"),
    [("never", 1, "whole_read_due"), ("changed", 1, "whole_read_due"), ("exempt", 0, "exempt"), ("current", 0, "current"), ("unknown", 2, "error")],
)
def test_a_doc_that_needs_no_quick_read_reaches_no_reader(tool, state, code, output_state):
    tool.doc |= {"output_state": state, "text": join(FIRST), "reasons": ["why"]}
    save_snapshot(tool)
    before = tool.snapshot.read_bytes()
    if state == "never":
        tool.snapshot.unlink()
    ran = tool.run_doc()
    assert (ran.code, ran["output_state"], ran.calls, ran.page_calls) == (code, output_state, [], [])
    assert (tool.snapshot.read_bytes() if tool.snapshot.exists() else None) == (None if state == "never" else before)
    reasons = " ".join(ran.result.get("reasons", []))
    assert code != 1 or ("run_cold_read" in reasons and "DOC9" in reasons)


@pytest.mark.parametrize("meanwhile", ["an edit", "a whole read", "a quick read"])
def test_what_others_do_during_a_quick_read_is_kept(tool, meanwhile):
    """After an edit, only the text from before it counts as read."""
    tool.doc["text"] = join(FIRST)
    save_snapshot(tool)
    left = []

    def answer(brief, start):
        now = datetime.now(UTC).isoformat()
        if meanwhile == "an edit":
            tool.doc["text"] = join(BOTH)
        elif meanwhile == "a whole read":
            save_snapshot(tool, text=join(BOTH), read_at=now, session_id="s3", revision_id="R3")
        else:
            save_snapshot(tool, **quick_read(BOTH, now, "s3"))
        left.append(tool.snapshot.read_bytes())
        return answered()

    tool.answer = answer
    assert tool.run_doc().code == 0
    if meanwhile == "an edit":
        assert json.loads(tool.snapshot.read_text(encoding="utf-8"))["quick_read_text"] == join(FIRST)
    else:
        assert tool.snapshot.read_bytes() == left[0]
