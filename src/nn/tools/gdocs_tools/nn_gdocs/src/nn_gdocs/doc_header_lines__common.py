"""Find a doc's header lines and their tags, and choose between an edit and a suggestion by them."""

from __future__ import annotations

import copy
import itertools
import re
import sys
from collections.abc import Iterable, Iterator
from typing import Any, Literal

from nn_gdocs.doc_body_elements__common import select_tab
from nn_gdocs.doc_text_index import _build_char_index_map_with_links


def _first_horizontal_rule_index(body_content: list[dict[str, Any]]) -> int | None:
    """Return index of the first top-level paragraph containing a ``horizontalRule`` element."""
    for idx, structural in enumerate(body_content):
        para = structural.get("paragraph")
        if not isinstance(para, dict):
            continue
        if any("horizontalRule" in pe for pe in para.get("elements", [])):
            return idx
    return None


_MAX_HEADER_PARAGRAPHS = 5


def _extract_header_elements(body_content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return structural elements forming the doc's top metadata header block.

    Fails closed: a tab has a header block ONLY when it contains a
    ``horizontalRule`` within the first ``_MAX_HEADER_PARAGRAPHS`` non-empty
    top-level paragraphs, with no live heading (``HEADING_*``), table,
    tableOfContents, or mid-doc sectionBreak before that rule. When no
    qualifying rule exists, returns ``[]``.
    """
    hr_idx = _first_horizontal_rule_index(body_content)
    if hr_idx is None:
        return []

    header: list[dict[str, Any]] = []
    non_empty_paras = 0
    for el in body_content[:hr_idx]:
        if "sectionBreak" in el:
            if not header:
                continue
            return []
        if "table" in el or "tableOfContents" in el:
            return []
        para = el.get("paragraph")
        if not isinstance(para, dict):
            return []
        live_text = "".join(
            pe.get("textRun", {}).get("content", "")
            for pe in para.get("elements", [])
            if isinstance(pe.get("textRun"), dict) and not pe["textRun"].get("suggestedDeletionIds") and not pe["textRun"].get("suggestedInsertionIds")
        ).strip()
        style = (para.get("paragraphStyle") or {}).get("namedStyleType", "")
        if live_text and style.startswith("HEADING_"):
            return []
        if live_text:
            non_empty_paras += 1
            if non_empty_paras > _MAX_HEADER_PARAGRAPHS:
                return []
        header.append(el)
    return header


_HEADER_LINE_START_RE = re.compile(r"^(?:Parent|Index|Owner):")
_HEADER_TAG_RE = re.compile(r"(?<![\w-])#[a-z]")
_SYSTEM = r"[^:\n]{1,60}"  # the name of a subsystem or tool, such as "the Pinfo system"
_FIELD_LINE_RE = re.compile(
    r"^(?:Parent|Index|Owner|Exports To|Status|Related|cold_read_frequency|Read to use|Read to change"
    rf"|To use or change {_SYSTEM}, read|To change how {_SYSTEM} itself works \(its rules, code or tests\), also read):",
    re.IGNORECASE,
)
# The tags (NN_glossary) that a header line without a field may consist of. A line with any other word is ordinary text.
_DOC_TAGS = (
    "#not_user_approved",
    "#raw_notes",
    "#placeholder",
    "#aspirational",
    "#live",
    "#archived",
    "#reviewed",
    "#edit",
    "#suggest",
    "#zero_context",
    "#minimal_context",
    "#normal_context",
    "#writers_own_notes",
)
_DATED_TAG = r"#last[-_][a-z_-]+:[ \t]*(?:pending|\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}Z)?)"
_TAG_IN_LINE = rf"(?:(?:{'|'.join(_DOC_TAGS).replace('_', '[-_]')})(?![\w-])|{_DATED_TAG}(?![\w:-]))"
_TAG_LINE_RE = re.compile(rf"^{_TAG_IN_LINE}(?:[\s·|,]+{_TAG_IN_LINE})*[\s·|,]*$")
_TAG_OF_ANY_NAME = rf"(?:{_DATED_TAG}|#[a-z][\w-]*)(?![\w:-])"
_LINE_OF_TAGS_OF_ANY_NAME_RE = re.compile(rf"^{_TAG_OF_ANY_NAME}(?:[\s·|,]+{_TAG_OF_ANY_NAME})*[\s·|,]*$")


def is_tag_line(text: str) -> bool:
    """Whether every word of a line is one of a doc's tags, as in "#live · #suggest": the header of a doc without a parent."""
    return _TAG_LINE_RE.match(text) is not None


def is_field_line(text: str) -> bool:
    """Whether a line belongs to the header when it stands directly below a header line."""
    return _FIELD_LINE_RE.match(text) is not None or is_tag_line(text)


def has_header_line(lines: Iterable[str]) -> bool:
    """Whether one of the first few lines with text starts a header: with "Parent:", "Index:" or "Owner:", with or without a #tag, or with only tags."""
    first = itertools.islice((line.strip() for line in lines if line.strip()), _MAX_HEADER_PARAGRAPHS)
    return any(_HEADER_LINE_START_RE.match(line) or is_tag_line(line) for line in first)


def is_tagged_start_line(text: str) -> bool:
    """Whether a line can start a header by itself: only tags, or a "Parent:", "Index:" or "Owner:" line with a #tag."""
    return is_tag_line(text) or (_HEADER_LINE_START_RE.match(text) is not None and _HEADER_TAG_RE.search(text) is not None)


def _header_line_without_rule(body_content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return ``[paragraph]`` for a ruleless doc's metadata line, or ``[]`` when it has none.

    The line is the first of the first ``_MAX_HEADER_PARAGRAPHS`` non-empty top-level
    paragraphs whose accepted text starts with ``Parent:``, ``Index:`` or ``Owner:`` and carries a
    ``#tag``, or else the first of only tags, in a doc with no horizontal rule in its first paragraphs (a doc with one has
    a header rule, and the rule-based check governs). A table or table of contents before
    the line ends the search. Body prose that
    mentions a tag never matches, because it has other words and doesn't start that way.
    """
    if _has_rule_near_top(body_content):
        # The doc has a header rule; the rule-based check governs, and it failed closed.
        return []
    tag_line: list[dict[str, Any]] = []
    non_empty = 0
    for el in body_content:
        if "sectionBreak" in el:
            continue
        if "paragraph" not in el:
            return tag_line
        text, *_ = _build_char_index_map_with_links([el], skip_suggested_deletions=False, skip_suggested_insertions=True)
        text = text.strip()
        if not text:
            continue
        non_empty += 1
        if non_empty > _MAX_HEADER_PARAGRAPHS:
            return tag_line
        if _HEADER_LINE_START_RE.match(text) and _HEADER_TAG_RE.search(text):
            return [el]
        if not tag_line and is_tag_line(text):
            tag_line = [el]
    return tag_line


ChangeMode = Literal["auto", "edit", "suggest"]
_SUGGEST_TAG_RE = re.compile(r"(?<![\w-])#suggest(?![\w-])")
# Ends the mode_reason when the doc's tag chose suggestions, also when none was made, as in a dry run. Google can join a new
# suggestion, or a part of it, to the one beside it, which may be another agent's.
CHECK_FOR_PAC = (
    "If a change in this call is PAC (NN_glossary), such as a new name or a link, and the doc isn't AGENTS, make it with --mode edit instead. If this "
    "call has suggested it, first withdraw all the suggestions it made for it with delete-suggestion, but if any of them also holds other changes, "
    "leave them all as they are."
)


def resolve_write_mode(raw: dict[str, Any], mode: ChangeMode, tab_id: str | None, tab_id_only: bool) -> tuple[str, str]:
    """Pick EDIT or SUGGEST: an explicit mode wins; "auto" reads the doc's header line for #suggest (else #edit)."""
    if mode == "edit":
        return "EDIT", "mode=edit was passed"
    if mode == "suggest":
        return "SUGGEST", "mode=suggest was passed"
    doc_tab, _ = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)
    text = _tab_header_text(doc_tab)
    if tab_id is not None and not _SUGGEST_TAG_RE.search(text):
        text = _tab_header_text(select_tab(raw)[0])  # the first tab's tag covers the whole doc
    if _SUGGEST_TAG_RE.search(text):
        return "SUGGEST", f"the doc's header carries #suggest. {CHECK_FOR_PAC}"
    return "EDIT", "the doc's header has no #suggest tag, so #edit (the default) applies"


def heading_hides_suggest_tag(raw: dict[str, Any], index: int, *, tab_id: str | None = None, tab_id_only: bool = False) -> bool:
    """Whether a heading written at ``index`` would stop the doc's #suggest tag from counting.

    That is so anywhere above the horizontal rule of a header whose tag counts only because it stands above that rule.
    """

    def is_suggest(doc: dict[str, Any]) -> bool:
        return resolve_write_mode(doc, "auto", tab_id, tab_id_only)[0] == "SUGGEST"

    body = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)[0].get("body", {}).get("content", [])
    rule = _first_horizontal_rule_index(body)
    if rule is None or index > body[rule].get("startIndex", 0) or not is_suggest(raw):
        return False
    changed = copy.deepcopy(raw)
    for el in select_tab(changed, tab_id=tab_id, id_only=tab_id_only)[0]["body"]["content"][:rule]:
        if "paragraph" in el:
            el["paragraph"]["paragraphStyle"] = {**el["paragraph"].get("paragraphStyle", {}), "namedStyleType": "HEADING_1"}
    return not is_suggest(changed)


def _tab_header_text(doc_tab: dict[str, Any]) -> str:
    """Return the accepted text of a tab's header, where its #edit or #suggest tag counts."""
    body = doc_tab.get("body", {}).get("content", [])
    # The header is the block above a horizontal rule near the top (without one, the first tagged header paragraph), and the
    # header lines: a "Parent:", "Index:" or "Owner:" line, or one of only tags, among the first few paragraphs, with the field
    # and tag lines directly below it.
    # Body prose never counts, even near the top, since it may mention #suggest (as an instructions doc's rules or a handoff
    # doc's notes do). Accepted text only, so a pending suggestion can neither add nor hide the tag.
    block, *_ = _build_char_index_map_with_links(header_block_elements(body), skip_suggested_deletions=False, skip_suggested_insertions=True)
    return f"{block}\n{_header_lines_text(body)}\n{_tagged_start_lines(body)}"


def _header_lines_text(body: list[dict[str, Any]]) -> str:
    """Return the accepted text of the header lines, or "" when there are none."""
    return "\n".join(text for text, _ in find_header_lines(body))


def _tagged_start_lines(body: list[dict[str, Any]]) -> str:
    """Return the first "Parent:", "Index:" or "Owner:" line that itself has a #tag, and the lines of only tags above it, all among the first few lines.

    Here a tag may have any name, so that a new or misspelled one beside #suggest can't make agents edit the doc directly.
    They count for the tag even below a line that ``find_header_lines`` doesn't know, such as "Builds:" or a title. A rule or a
    table below any earlier header line ends the search.
    """
    found: list[str] = []
    started = False
    non_empty = 0
    for text, _ in _accepted_lines(body):
        if text is None:
            if started:
                break
            continue
        non_empty += 1
        if non_empty > _MAX_HEADER_PARAGRAPHS:
            break
        if is_tagged_start_line(text) or _LINE_OF_TAGS_OF_ANY_NAME_RE.match(text):
            found.append(text)
        if _HEADER_LINE_START_RE.match(text) and found and found[-1] == text:
            break
        started = started or _HEADER_LINE_START_RE.match(text) is not None or is_tag_line(text)
    return "\n".join(found)


def find_header_lines(body: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    """Return the header lines, each as its accepted text and the paragraphs that hold it, or [] when there are none.

    They start with a "Parent:", "Index:" or "Owner:" line, or with a line of only tags, and go on through the field and tag
    lines directly below it. When several groups of lines fit, the first with both a "Parent:", "Index:" or "Owner:" line and a
    #tag is the header, else the first group: a line of only tags further down may be the tag of a part of the doc.
    Only the first few lines with accepted text are searched for the start, so pending insertions above it can't hide it.
    Any other text ends the header, and so does a horizontal rule, below which only a doc without a header line above it can
    have its header.
    """
    first: list[tuple[str, list[dict[str, Any]]]] = []
    lines: list[tuple[str, list[dict[str, Any]]]] = []
    non_empty = 0

    def has_field() -> bool:
        return any(_HEADER_LINE_START_RE.match(text) for text, _ in lines)

    def is_whole() -> bool:
        return has_field() and any(_HEADER_TAG_RE.search(text) for text, _ in lines)

    for text, elements in _accepted_lines(body):
        if text is not None:
            non_empty += 1
            if lines and is_field_line(text):
                lines.append((text, elements))
                continue
        if is_whole() or (text is None and (first or lines)) or non_empty > _MAX_HEADER_PARAGRAPHS:
            break
        first = first or lines
        lines = [(text, elements)] if text is not None and (_HEADER_LINE_START_RE.match(text) or is_tag_line(text)) else []
    return lines if is_whole() else first or lines


def _accepted_lines(body: list[dict[str, Any]]) -> Iterator[tuple[str | None, list[dict[str, Any]]]]:
    """Yield each non-empty line of accepted text with the paragraphs that hold it, and None for anything else, such as a rule or a table.

    A line break, a rule or a table that is only a pending insertion ends no line, so a pending suggestion can't hide a tag. A paragraph
    whose text is all pending holds nothing of a line.
    """
    text = ""
    held: list[dict[str, Any]] = []
    for el in body:
        if any(isinstance(el.get(kind), dict) and el[kind].get("suggestedInsertionIds") for kind in ("table", "tableOfContents", "sectionBreak")):
            continue
        parts = (el.get("paragraph") or {}).get("elements") or []
        rule = next((i for i, pe in enumerate(parts) if "horizontalRule" in pe and not pe["horizontalRule"].get("suggestedInsertionIds")), None)
        if "paragraph" in el:
            before_rule = {**el, "paragraph": {**el["paragraph"], "elements": parts[:rule]}}
            part = _build_char_index_map_with_links([before_rule], skip_suggested_deletions=False, skip_suggested_insertions=True)[0]
            text += part
            if part.strip():
                held.append(el)
            last_run = (parts[-1].get("textRun") if parts else None) or {}
            if rule is None and last_run.get("suggestedInsertionIds") and str(last_run.get("content") or "").endswith("\n"):
                continue
        if text.strip():
            yield text.strip(), held
        text, held = "", []
        if rule is not None or "paragraph" not in el:
            yield None, [el]
    if text.strip():
        yield text.strip(), held


def _has_rule_near_top(body_content: list[dict[str, Any]]) -> bool:
    """Return whether a horizontal rule comes within the first ``_MAX_HEADER_PARAGRAPHS`` + 1 non-empty paragraphs."""
    non_empty = 0
    for el in body_content:
        para = el.get("paragraph")
        if not isinstance(para, dict):
            continue
        elements = para.get("elements", [])
        if any("horizontalRule" in pe for pe in elements):
            return True
        if "".join(pe.get("textRun", {}).get("content", "") for pe in elements).strip():
            non_empty += 1
            if non_empty > _MAX_HEADER_PARAGRAPHS:
                return False
    return False


def header_block_elements(body_content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the doc's header: the block before its header rule, else its ruleless metadata line."""
    return _extract_header_elements(body_content) or _header_line_without_rule(body_content)


def header_lines_in_text(lines: list[str], *, in_header: bool = False) -> range:
    """The numbers of the header lines, such as "Owner: ...", at the start of a doc's new text; a title may stand above them.

    When several groups of lines fit, it chooses as ``find_header_lines`` does.

    ``in_header`` says that the first line goes on a header line that is already in the doc, so that lines below it count too.
    Markdown's emphasis marks around a line or before a field's name, as in "**Owner:** ...", don't count.
    """

    plain = [line.strip().strip("*_") for line in lines]

    def group_from(start: int) -> range:
        end = start + 1
        while end < len(lines) and (not lines[end].strip() or is_field_line(plain[end])):
            end += 1
        return range(max(start, 0), end)

    def is_whole(group: range) -> bool:
        return any(_HEADER_LINE_START_RE.match(plain[n]) for n in group) and any(_HEADER_TAG_RE.search(plain[n]) for n in group)

    if in_header:
        return group_from(-1)
    first: range | None = None
    for n in [n for n, line in enumerate(lines) if line.strip()][:_MAX_HEADER_PARAGRAPHS]:
        if first and lines[n].strip() == "---":
            break
        if is_field_line(plain[n]):
            group = group_from(n)
            if is_whole(group):
                return group
            first = first or group
    return first or range(0)


def loses_header_lines(body: list[dict[str, Any]], text: str) -> bool:
    """Whether a tab with ``body`` would lose its header lines, or all #tags or the #suggest in them, if it held only ``text``."""
    new_body: list[dict[str, Any]] = [{"paragraph": {"elements": [{"startIndex": 0, "textRun": {"content": f"{line}\n"}}]}} for line in text.splitlines()]

    old_lines, new_lines = (f"{_header_lines_text(content)}\n{_tagged_start_lines(content)}" for content in (body, new_body))
    loses_tag = any(tag.search(old_lines) and not tag.search(new_lines) for tag in (_HEADER_TAG_RE, _SUGGEST_TAG_RE))
    return loses_tag or bool(find_header_lines(body) and not find_header_lines(new_body))


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
