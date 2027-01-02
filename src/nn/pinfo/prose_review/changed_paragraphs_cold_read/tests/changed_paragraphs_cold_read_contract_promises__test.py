"""contract_promise_checker, which reads the changed promises of a contract (prose_review__contract, section 5, Changed promises)."""

import json
import re
import subprocess

import pytest

from nn.pinfo.prose_review.changed_paragraphs_cold_read.tests.changed_paragraphs_cold_read_fakes__common import (
    BASE,
    FIRST,
    NO_ANSWER,
    answered,
    answered_with,
    changed_paragraphs_cold_read_fields,
    find_marked,
    finding,
    join,
    paragraph,
    save_snapshot,
)
from nn.pinfo.prose_review.tests.finding_repeats__common import join_problems
from nn.pinfo.prose_review.tests.live_glossary__common import UNUSED_MEANING

CHECKER, PLACE, PAGE_READER, GENERAL = "contract_promise_checker", "place_reader", "page_reader", "general_prompt_reader"
CONTRACT = ("--title", "walrus__contract")
DOCS = "https://docs.google.com/document/d"
PAGE = ["# Zebra one", *(paragraph(number) for number in range(1, 14))]
CHANGED, DELETED, OLD_WORDS = PAGE[2], "It was here before.", "It had other words."
WITH_CHANGE, WITH_DELETION = [*PAGE[:2], OLD_WORDS, *PAGE[3:]], [*PAGE[:6], DELETED, *PAGE[6:]]  # what the page was before
DESIGN = "The tusk is long because of the ice."
SAME = ["Nobody can tell which letters these are.", "Which letters these are, nobody can tell."]  # the same by the rule of section 1


def promise(anchor, kind, problem="Nobody can test it."):
    return {"anchor": anchor, "kind": kind, "problem": problem}


def design(title):
    return {"output_state": "ok", "title": title, "document_id": f"ID-{title}", "text": f"{DESIGN}\n", "suggestions": []}


def found_by(ran):
    return [(one["anchor"], one["problem"], sorted(one["found_by"])) for one in ran["findings"]]


def test_it_sees_the_whole_contract_what_changed_and_the_design_and_none_of_its_findings_is_lost(tool):
    """The design is the first one that the header links. The last finding quotes words that stand nowhere."""
    links = f"[walrus__AA]({DOCS}/ID1/edit) · [[tusk__HLD]] · [flipper__HLD]({DOCS}/ID2/edit)"
    header = f"Parent: herd__AA · Status: #live\nRead to change: {links}\n\n---\n\n"
    old = [*WITH_CHANGE[:6], DELETED, *WITH_CHANGE[6:]]
    tool.designs = {title: design(title) for title in ("tusk__HLD", "flipper__HLD")}
    tool.answer = lambda brief, start: answered(finding("p02w5 p02w6", "It has no verb."))
    given = [("p12w1 p12w2", "should_go", "Nobody needs it."), ("p99w1", "untestable", "Nobody sees it."), ("p02w1 p02w2", "missing", "The limit?")]
    tool.promise_answer = lambda brief, start: answered(*(promise(*one) for one in given))
    ran = tool.run(header + join(PAGE), header + join(old), *CONTRACT)
    assert ran.code == 1 and ran[CHECKER] is True and ran["readers"] == len(ran.page_calls) == 1 and tool.design_calls == ["tusk__HLD"]
    [brief] = ran.promise_calls
    assert all(text in brief for text in PAGE) and set(find_marked(brief, PAGE)) == {CHANGED}
    assert all(text in brief for text in (OLD_WORDS, DELETED, DESIGN, "walrus__contract", UNUSED_MEANING))
    assert "herd__AA" not in brief and "flipper" not in brief
    assert found_by(ran) == [
        ("p02w1 p02w2", "Promise (missing): The limit?", [CHECKER]),
        ("p02w5 p02w6", "It has no verb.", [PLACE]),
        ("p12w1 p12w2", "Promise (should_go): Nobody needs it.", [CHECKER]),
        ("p99w1", "Promise (untestable): Nobody sees it.", [CHECKER]),
    ]
    assert [one["anchor_found"] for one in ran["findings"]] == [True, True, True, False]
    logged = {one["quote"]: one["severity"] for one in tool.run_line()["findings"] if one["found_by"] == [CHECKER]}
    assert logged == {anchor: kind for anchor, kind, _ in given}


@pytest.mark.parametrize("options", [[], ["--no_hurry"]], ids=["by hand, with general_prompt_reader", "with the judge, and the page reader"])
def test_a_finding_that_another_reader_has_too_is_joined_with_it(tool, options):
    tool.designs = {"walrus__HLD": design("walrus__HLD")}
    tool.promise_answer = lambda brief, start: answered(promise("p02w1 p02w2", "wrong", SAME[0]))
    if options:
        tool.page_answer = lambda brief, start: answered(finding("p09w1 p09w2", "It says the opposite."))
        tool.judge_answer = lambda brief, start: join_problems(brief, [[SAME[0], "It says the opposite."]])
        expected = ("p09w1 p09w2", "It says the opposite.", sorted([CHECKER, PAGE_READER]))
    else:
        tool.general_first = 1
        tool.general_answer = lambda brief, start: answered(finding("p02w1 p02w2", SAME[1]))
        expected = ("p02w1 p02w2", f"Promise (wrong): {SAME[0]}", sorted([CHECKER, GENERAL]))
    ran = tool.run(join(PAGE), join(WITH_CHANGE), *CONTRACT, *options)
    assert ran.code == 1 and found_by(ran) == [expected]


def test_after_a_mere_deletion_only_it_and_the_page_reader_read_the_contract(tool):
    tool.designs = {"walrus__HLD": design("walrus__HLD")}
    tool.promise_answer = lambda brief, start: answered(promise("p06w1 p06w2", "missing"))
    ran = tool.run(join(PAGE), join(WITH_DELETION), *CONTRACT)
    assert ran.code == 1 and ran[CHECKER] is True and (len(ran.promise_calls), len(ran.page_calls), ran.calls) == (1, 1, [])
    assert DELETED in ran.promise_calls[0] and [one["anchor"] for one in ran["findings"]] == ["p06w1 p06w2"]


@pytest.mark.parametrize(
    ("title", "old"),
    [
        pytest.param("walrus__HLD", WITH_CHANGE, id="no contract"),
        pytest.param("walrus__contract", None, id="no OLD"),
        pytest.param("walrus__contract", [PAGE[0], *PAGE[2:], PAGE[1]], id="a paragraph only moved"),
    ],
)
def test_when_it_does_not_run(tool, title, old):
    ran = tool.run(join(PAGE), old and join(old), "--title", title)
    assert ran.code == 0 and ran[CHECKER] is False and ran.promise_calls == tool.design_calls == []


@pytest.mark.parametrize(
    ("links", "read", "answer"),
    [
        pytest.param(f"[tusk__HLD]({DOCS}/ID1/edit)", "tusk__HLD", design("tusk__HLD"), id="linked in the header"),
        pytest.param(f"[[tusk__HLD]] · [flipper__HLD]({DOCS}/ID2/edit)", "tusk__HLD", design("tusk__HLD"), id="a title in the header, before a link"),
        pytest.param(f"[tusk__AA]({DOCS}/ID1/edit)", "walrus__HLD", design("walrus__HLD"), id="by the contract's title"),
        pytest.param(f"[tusk__AA]({DOCS}/ID1/edit)", "walrus__HLD", None, id="no doc has that title"),
        pytest.param(f"[tusk__HLD]({DOCS}/ID1/edit)", "tusk__HLD", subprocess.TimeoutExpired("nn-gdocs", 60), id="its read takes too long"),
    ],
)
def test_which_design_it_gets(tool, links, read, answer):
    """Without one it reads the contract all the same, and warnings and stderr say so."""

    def page(paragraphs, links):
        header = f"Parent: herd__AA · Status: #live\nRead to change: {links}"
        return header, f"{header}\n\n---\n\n{join(paragraphs)}"

    tool.header, tool.read_text = page(FIRST, links)
    words = re.sub(r"\[+(\w+)\]+(\(\S+\))?", r"\1", links)  # as check_cold_read gives the header
    tool.doc |= {"title": "walrus__contract", "text": page(FIRST, words)[1]}
    save_snapshot(tool, text=page(BASE, words)[1])
    tool.designs = {read: answer} if answer else {}
    tool.design_fails = not isinstance(answer, dict)
    tool.promise_answer = lambda brief, start: answered(promise("The first change", "missing"))
    ran = tool.run_doc()
    assert ran.code == 1 and found_by(ran) == [("The first change", "Promise (missing): Nobody can test it.", [CHECKER])] and tool.design_calls == [read]
    [brief] = ran.promise_calls
    assert (DESIGN in brief) == (not tool.design_fails)
    if tool.design_fails:
        assert read in " ".join(ran["warnings"]) and read in ran.err


@pytest.mark.parametrize(
    ("failure", "failures"),
    [
        pytest.param(NO_ANSWER, 2, id="error"),
        pytest.param(answered_with({}), 2, id="findings is missing"),
        pytest.param(answered(promise("p02w1", "missing"), promise("p02w2", "unclear")), 2, id="another kind"),
        pytest.param(answered(promise("p02w1", "missing"), finding("p02w2")), 2, id="no kind"),
        pytest.param(answered(promise("p02w1", "missing"), promise("p02w2", "wrong", " ")), 2, id="a blank problem"),
        pytest.param(NO_ANSWER, 1, id="only once"),
    ],
)
def test_changed_promises_that_nobody_checked_are_never_clean(tool, failure, failures):
    tool.designs = {"walrus__HLD": design("walrus__HLD")}
    tool.answer = lambda brief, start: answered(finding("p02w5"))
    tool.promise_answer = lambda brief, start: failure if start <= failures else answered(promise("p02w9", "missing"))
    ran = tool.run(join(PAGE), join(WITH_CHANGE), *CONTRACT)
    assert (ran.code, ran["output_state"], len(ran.promise_calls)) == ((2, "error", 2) if failures == 2 else (1, "findings_listed", 2))
    assert [one["anchor"] for one in ran["findings"]] == (["p02w5"] if failures == 2 else ["p02w5", "p02w9"])


FINDS = answered(promise("The first change", "missing"))


@pytest.mark.parametrize(
    ("title", "state", "unread", "answer", "code", "is_read"),
    [
        pytest.param("walrus__contract", "changed", 11, answered(), 0, True, id="over 100 words"),
        pytest.param("walrus__contract", "changed", 11, FINDS, 1, True, id="over 100 words, and a finding"),
        pytest.param("walrus__contract", "changed", 11, NO_ANSWER, 2, True, id="over 100 words, and it fails"),
        pytest.param("walrus__contract", "changed_a_little", 11, NO_ANSWER, 2, True, id="a few words, and it fails"),
        pytest.param("walrus__contract", "changed", 10, FINDS, 1, False, id="over 100 words, of which 10 are unread"),
        pytest.param("walrus__contract", "never", None, FINDS, 1, False, id="never read"),
        pytest.param("walrus__HLD", "changed", 11, FINDS, 1, False, id="over 100 words, but no contract"),
    ],
)
def test_the_changed_paragraphs_of_a_contract_are_read_also_after_over_100_changed_words(tool, monkeypatch, title, state, unread, answer, code, is_read):
    """The text of the last whole read stays, so the doc stays due for the next one. If the promises weren't checked, nothing counts as read."""
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s2")
    words = {"changed": 101, "changed_a_little": 60, "never": None}[state]
    tool.doc |= {"title": title, "output_state": state, "text": join(FIRST), "words_changed": words, "words_unread": unread, "reasons": ["why"]}
    before = save_snapshot(tool, text=join([*BASE[:5], paragraph(40, 101)]), **changed_paragraphs_cold_read_fields(BASE, session="s0"))
    if state == "never":
        tool.snapshot.unlink()
    bytes_before = tool.snapshot.read_bytes() if tool.snapshot.exists() else None
    tool.designs = {"walrus__HLD": design("walrus__HLD")}
    tool.promise_answer = lambda brief, start: answer
    ran = tool.run_doc()
    assert (ran.code, ran["output_state"]) == (code, ["clean", "findings_listed", "error"][code] if is_read else "whole_read_due")
    assert (len(ran.calls), len(ran.page_calls), len(ran.promise_calls)) == ((1, 1, 1 + (code == 2)) if is_read else (0, 0, 0))
    if not is_read or code == 2:
        assert (tool.snapshot.read_bytes() if tool.snapshot.exists() else None) == bytes_before
        return
    assert ran.marked(FIRST) == [FIRST[2]]
    after = json.loads(tool.snapshot.read_text(encoding="utf-8"))
    assert after == before | changed_paragraphs_cold_read_fields(FIRST, after["changed_paragraphs_cold_read_at"], "s2")
