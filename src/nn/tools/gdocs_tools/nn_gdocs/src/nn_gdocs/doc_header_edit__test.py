"""Tests for what counts as a doc's header, and which header changes an agent may make directly on a #suggest doc."""

from __future__ import annotations

from typing import Any

import pytest

from nn_gdocs.doc_header_edit import header_lines, is_header_only, may_accept_in_header, may_edit_header_directly, suggestion_is_header_only

Run = tuple[str, dict[str, Any]]


def _body(*paragraphs: str | list[Run]) -> list[dict[str, Any]]:
    """Build body content; "<hr>" is a horizontal rule and "# x" a title styled as a heading."""
    content: list[dict[str, Any]] = [{"endIndex": 1, "sectionBreak": {}}]
    idx = 1
    for para in paragraphs:
        start, elements = idx, []
        style = "HEADING_1" if isinstance(para, str) and para.startswith("# ") else "NORMAL_TEXT"
        if para == "<hr>":
            elements.append({"startIndex": idx, "endIndex": idx + 1, "horizontalRule": {}})
            idx += 1
            para = "\n"
        for text, extra in [(para, {})] if isinstance(para, str) else para:
            elements.append({"startIndex": idx, "endIndex": idx + len(text), "textRun": {"content": text, **extra}})
            idx += len(text)
        content.append({"startIndex": start, "endIndex": idx, "paragraph": {"paragraphStyle": {"namedStyleType": style}, "elements": elements}})
    return content


def _text(body: list[dict[str, Any]]) -> str:
    return "".join(pe.get("textRun", {}).get("content", "\x01") for el in body[1:] for pe in el["paragraph"]["elements"])


def _edit(body: list[dict[str, Any]], find: str, new: str) -> tuple[int, int, str]:
    start = _text(body).index(find) + 1
    return start, start + len(find), new


PARENT = "Parent: NN__AA · Exports To: docs/x.md · Owner: old · Status: #raw · #suggest · #last-edit: 2026-01-01\n"


@pytest.mark.parametrize(
    ("paragraphs", "expected"),
    [
        ((PARENT, "Related: a · b\n", "<hr>", "Status: body\n"), 2),
        (("# My Doc\n", PARENT, "\n", "Related: a\n", "\n", "<hr>", "Text\n"), 2),
        ((PARENT, "Text\n", "Related: a\n"), 1),
        (("Parent: NN__AA · #suggest\n", "Owner: a · Status: #raw\n", "Reference (Obsolete): b\n", "<hr>"), 2),
        (("Owner: a · #suggest\n", "Exports to: docs/README.md\n", "<hr>"), 2),
        (("Text\n", "More\n"), 0),
        (("Parent: no tag here\n", "<hr>"), 0),
        (("Text\n", "<hr>", PARENT), 0),
        (("1\n", "2\n", "3\n", "4\n", "5\n", PARENT), 0),
    ],
)
def test_header_lines(paragraphs: tuple[str, ...], expected: int) -> None:
    assert len(header_lines(_body(*paragraphs))) == expected


def test_a_table_ends_the_search_for_a_header() -> None:
    table = {"startIndex": 1, "endIndex": 5, "table": {"tableRows": []}}
    assert header_lines([table, *_body(PARENT)[1:]]) == []


@pytest.mark.parametrize(
    ("find", "new", "allowed"),
    [
        ("old", "new", True),
        ("Status: #raw", "Status: #live", True),
        ("2026-01-01", "2026-02-02", True),
        ("Related: a", "Related: a · b", True),
        (" · Status: #raw", "", True),
        ("Body", "New", False),
        ("My Doc", "Our Doc", False),
        ("#suggest", "#edit", False),
        ("#suggest", "", False),
        ("#suggest", "#suggest · #edit", False),
        ("#suggest", "#suggested", False),
        ("Status: #raw · #sugg", "Status: #raw · #sugg", True),  # rewrites the same letters, so the tag is unchanged
        ("#raw", "#edit", False),
        ("old", "new\nBody", False),
        ("old", "new\vBody", False),
        ("Parent", "Child", False),
        ("Related", "Notes", False),
        ("01\nRel", "01 Rel", False),
    ],
)
def test_may_edit_header_directly(find: str, new: str, allowed: bool) -> None:
    body = _body("# My Doc\n", PARENT, "Related: a\n", "<hr>", "Body text\n")
    assert may_edit_header_directly(body, [_edit(body, find, new)]) is allowed


def test_a_header_edit_that_touches_a_pending_suggestion_is_not_direct() -> None:
    body = _body([("Owner: ", {}), ("old", {"suggestedDeletionIds": ["s1"]}), ("new", {"suggestedInsertionIds": ["s1"]}), (" · #suggest\n", {})])
    assert not may_edit_header_directly(body, [_edit(body, "old", "x")])
    assert not may_edit_header_directly(body, [_edit(body, "new", "x")])
    after_new = _edit(body, "new", "")[1]
    assert not may_edit_header_directly(body, [(after_new, after_new, ", more")])  # it would build on text that may be rejected


def test_several_edits_are_judged_together() -> None:
    body = _body("# T\n", "Parent: x · Owner: old · #suggest\n", "Related: a\n")
    assert may_edit_header_directly(body, [_edit(body, "old", "newer"), _edit(body, "x", ""), _edit(body, "Related: a", "Related: b")])
    assert not may_edit_header_directly(body, [_edit(body, "old ·", "old"), _edit(body, " #suggest", "#suggest")])
    assert not may_edit_header_directly(body, [])


def test_is_header_only_counts_added_field_lines_but_not_added_text() -> None:
    body = _body(PARENT, "<hr>", "Body\n")
    end = body[1]["endIndex"] - 1
    assert is_header_only(body, end, end, "\nRelated: a")
    assert not is_header_only(body, end, end, "\nSome text")
    assert is_header_only(body, end, end, " · #live") and is_header_only(body, 1, 1, "Index: a · ")
    assert is_header_only(body, 1, 1, "Owner: a\n") and not is_header_only(body, 1, 1, "An intro.\n")
    assert not is_header_only(body, *_edit(body, "Body", "B"))


INS, DEL = "suggestedInsertionIds", "suggestedDeletionIds"


def _accepts(body: list[dict[str, Any]], *ids: str, **raw_extra: Any) -> bool:
    raw = {"tabs": [{"documentTab": {"body": {"content": body}}}], "suggestions": [{"suggestionId": i} for i in ids], **raw_extra}
    return all(suggestion_is_header_only(raw, body, i) for i in ids) and may_accept_in_header(body, list(ids))


def test_accepts_a_header_replacement_with_a_link_style() -> None:
    new = {INS: ["s1"], "suggestedTextStyleChanges": {"s1": {"textStyle": {"link": {"url": "u"}}}}}
    body = _body([("Parent: ", new), ("Index: ", {DEL: ["s1"]}), ("x · #suggest\n", {})], "<hr>", "Body\n")
    assert _accepts(body, "s1")


@pytest.mark.parametrize(
    "line",
    [
        [("Owner: a · ", {}), ("#suggest", {DEL: ["s1"]}), ("#edit", {INS: ["s1"]}), ("\n", {})],
        [("Owner: a · #suggest", {}), (" · #edit", {INS: ["s1"]}), ("\n", {})],
        [("Owner: a · #suggest", {}), ("\nBody", {INS: ["s1"]}), ("\n", {})],
        [("Owner: a · #suggest", {}), ("\n", {DEL: ["s1"]})],
        [("Owner: a · #suggest", {}), ("\n", {INS: ["s1"]})],
        [("Owner", {DEL: ["s1"]}), ("Boss", {INS: ["s1"]}), (": a · #suggest\n", {})],
    ],
)
def test_refuses_a_header_suggestion_that_changes_the_tag_or_the_lines(line: list[Run]) -> None:
    assert not _accepts(_body(line, "<hr>", "Body\n"), "s1")


def test_refuses_a_suggestion_with_any_part_outside_the_headers_text() -> None:
    owner: list[Run] = [("Owner: ", {}), ("new", {INS: ["s1"]}), (" · #suggest\n", {})]
    assert _accepts(_body(owner, "<hr>", "Body\n"), "s1")
    assert not _accepts(_body(owner, "<hr>", [("Body", {DEL: ["s1"]}), ("\n", {})]), "s1")
    assert not _accepts(_body(owner, "<hr>", [("Body", {"suggestedTextStyleChanges": {"s1": {}}}), ("\n", {})]), "s1")
    assert not _accepts(_body(owner, "<hr>", "Body\n"), "s1", lists={"l1": {"suggestedInsertionId": "s1"}})
    styled = _body(owner, "<hr>", "Body\n")
    styled[1]["paragraph"]["suggestedParagraphStyleChanges"] = {"s1": {}}
    assert not _accepts(styled, "s1")
    assert not _accepts(_body(owner, "<hr>", "Body\n"), "s2")
