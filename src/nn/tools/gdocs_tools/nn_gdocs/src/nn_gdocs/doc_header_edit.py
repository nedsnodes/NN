"""Find a doc's header lines, and decide which changes to them an agent may make directly on a #suggest doc.

On a #suggest doc the text changes only through suggestions the user accepts, but the header (Parent, Index, Owner,
Exports To, Status, Related, cold_read_frequency, the lines that say what to read to use or change a system, and the #tags on those lines) is
metadata that agents keep up to date themselves. The exception is the #edit or #suggest tag, which only the user changes. So a change is direct only
if it lies wholly inside one header line, adds no line break, and leaves a doc that still reads as #suggest with the same header lines.
Anything this module can't place is treated as text, never as header.
"""

from __future__ import annotations

import os
import re
import sys
from bisect import bisect_left
from typing import Any

from nn_gdocs.doc_body_elements__common import select_tab
from nn_gdocs.doc_header_lines__common import find_header_lines, is_field_line, is_tagged_start_line, resolve_write_mode
from nn_gdocs.doc_text_index import _build_char_index_map_with_links
from nn_gdocs.nn_agents_config import is_same_agent

HEADER_DIRECT_REASON = "the doc's header carries #suggest, but the change is wholly inside the header, which agents edit directly"

_EDIT_MODE_TAG_RE = re.compile(r"(?<![\w-])#(?:edit|suggest)(?![\w-])")
_LINE_BREAK_RE = re.compile(r"[\n\r\v\f\u2028\u2029]")

NOTIFIED_LABEL = "Notified of user edits:"
# An entry ends at the next "·", "|" or #tag, or with its line, also at a Shift+Enter.
_TO_ENTRY_END = r"[ \t]*(?P<names>[^·|#\n\v\u2028\u2029]*?)(?=[ \t\xa0]*(?:[·|#\n\v\u2028\u2029]|$))"
_NOTIFIED_RE = re.compile(NOTIFIED_LABEL + _TO_ENTRY_END)
OWNER_RE = re.compile(r"\bOwner:" + _TO_ENTRY_END)

HeaderEdit = tuple[int, int, str]  # start index, end index (the same for an insert), new text


def _accepted_chars(element: dict[str, Any]) -> tuple[str, list[int], list[int]]:
    """The paragraph's text as it reads with every pending suggestion rejected, with each character's start and end index."""
    text, starts, ends, *_ = _build_char_index_map_with_links([element], skip_suggested_deletions=False, skip_suggested_insertions=True)
    return text, starts, ends


def header_lines(body: list[dict[str, Any]], *, may_be_untagged: bool = False) -> list[dict[str, Any]]:
    """Return the paragraphs that are the doc's header lines, or [] when it has none.

    may_be_untagged also takes the lines of a header without any #tag, such as only "Parent: ...". Leave it out to decide what
    may be edited directly: on a #suggest doc, a sentence of the user's may begin with "Owner:".

    They are lines of the header that the #suggest tag is read from (``find_header_lines``), so no other text can pass for one.
    Otherwise the first is a line of only tags, or a "Parent:", "Index:" or "Owner:" line that itself carries a #tag. Only
    paragraphs, such as a title, may come before it.
    """
    found = find_header_lines(body)
    tagged = may_be_untagged and not any(is_tagged_start_line(text) for text, _ in found)
    lines: list[dict[str, Any]] = []
    for text, elements in found:
        tagged = tagged or is_tagged_start_line(text)
        if tagged and (len(elements) > 1 or not _is_plain_paragraph(elements[0])):
            break  # a pending suggestion splits this line, or it shares its paragraph with a rule, so its place isn't certain
        if tagged:
            lines += elements
    if not lines:
        return []
    return lines if is_below_paragraphs_only(body, lines[0]) else []


def is_below_paragraphs_only(body: list[dict[str, Any]], element: dict[str, Any]) -> bool:
    """Whether no table or horizontal line stands above this element of body."""
    above = body[: next(i for i, el in enumerate(body) if el is element)]
    return all("sectionBreak" in el or _is_plain_paragraph(el) for el in above)


def _is_plain_paragraph(element: dict[str, Any]) -> bool:
    return "paragraph" in element and not any("horizontalRule" in pe for pe in element["paragraph"].get("elements", []))


def _header_line_at(lines: list[dict[str, Any]], start: int, end: int) -> int | None:
    """Return which header line holds [start, end) without its closing line break, or None."""
    return next((i for i, el in enumerate(lines) if el["startIndex"] <= start and end <= el["endIndex"] - 1), None)


def is_header_only(body: list[dict[str, Any]], start: int, end: int, new_text: str) -> bool:
    """Return whether a change touches only the header, so it doesn't count as an edit of the doc's text."""
    lines = header_lines(body)
    i = _header_line_at(lines, start, end)
    if i is None:
        return False
    if "\n" not in new_text:
        return True
    # Unless the change starts a header line, its first line continues one.
    added = new_text.split("\n")[0 if start == lines[i]["startIndex"] else 1 :]
    return all(is_field_line(line.strip()) for line in added if line.strip())


def _touches_pending(element: dict[str, Any], start: int, end: int) -> bool:
    for pe in element["paragraph"].get("elements", []):
        run = next((v for v in pe.values() if isinstance(v, dict)), {})
        if any(run.get(k) for k in run if k.startswith("suggested")):
            s, e = pe["startIndex"], pe["endIndex"]
            if (s < start <= e) if start == end else (start < e and s < end):
                return True
    return False


def _keeps_header(body: list[dict[str, Any]], lines: list[dict[str, Any]], new_texts: dict[int, str], *, may_have_breaks: bool = False) -> bool:
    """Return whether the tab's own edit mode stays as it was, with the same header lines and edit-mode tags, once lines get new_texts.

    A line with a soft line break (Shift+Enter) fails, because ordinary text may stand behind it, unless may_have_breaks.
    """
    replaced = {id(lines[i]): text for i, text in new_texts.items()}
    for i, text in new_texts.items():
        before = _accepted_chars(lines[i])[0]
        breaks = _LINE_BREAK_RE.findall(before.removesuffix("\n"))
        if (breaks and not may_have_breaks) or _LINE_BREAK_RE.findall(text) != breaks or _EDIT_MODE_TAG_RE.findall(text) != _EDIT_MODE_TAG_RE.findall(before):
            return False
    after = [
        {**el, "paragraph": {**el["paragraph"], "elements": [{"startIndex": el["startIndex"], "textRun": {"content": replaced[id(el)] + "\n"}}]}}
        if id(el) in replaced
        else el
        for el in body
    ]
    if [el["startIndex"] for el in header_lines(after)] != [el["startIndex"] for el in lines]:
        return False
    # A tab without a tag of its own reads as #edit here and follows the first tab's, so compare instead of requiring #suggest.
    return resolve_write_mode({"body": {"content": after}}, "auto", None, False) == resolve_write_mode({"body": {"content": body}}, "auto", None, False)


def may_edit_header_directly(body: list[dict[str, Any]], edits: list[HeaderEdit], *, may_have_breaks: bool = False) -> bool:
    """Return whether these edits, which don't overlap, may all be made directly on a #suggest doc.

    They are judged together, since two harmless edits of one line can join up and break its #suggest tag.
    """
    lines = header_lines(body)
    by_line: dict[int, list[HeaderEdit]] = {}
    for start, end, new_text in edits:
        i = _header_line_at(lines, start, end)
        if i is None or _touches_pending(lines[i], start, end):
            return False
        by_line.setdefault(i, []).append((start, end, new_text))
    new_texts: dict[int, str] = {}
    for i, line_edits in by_line.items():
        text, starts, _ends = _accepted_chars(lines[i])
        parts, at = [], 0
        for start, end, new_text in sorted(line_edits):
            first, after = bisect_left(starts, start), bisect_left(starts, end)
            parts += [text[at:first], new_text]
            at = after
        new_texts[i] = "".join(parts) + text[at:].rstrip("\n")
    return bool(new_texts) and _keeps_header(body, lines, new_texts, may_have_breaks=may_have_breaks)


def _mentions(node: Any, suggestion_id: str) -> bool:
    if isinstance(node, dict):
        return suggestion_id in node or any(_mentions(v, suggestion_id) for v in node.values())
    if isinstance(node, list):
        return any(_mentions(v, suggestion_id) for v in node)
    return node == suggestion_id


def _header_runs(line: dict[str, Any]) -> list[dict[str, Any]]:
    return [pe["textRun"] for pe in line["paragraph"].get("elements", []) if isinstance(pe.get("textRun"), dict)]


def suggestion_is_header_only(raw: dict[str, Any], body: list[dict[str, Any]], suggestion_id: str) -> bool:
    """Return whether every part of a pending suggestion, in every tab, is text or text style in the header lines of body.

    Any other place Google records the ID, such as a paragraph style, a list, a table or another tab, makes this False.
    """
    runs = [run for line in header_lines(body) for run in _header_runs(line)]
    mine = {id(run) for run in runs if _mentions(run, suggestion_id)}

    def outside(node: Any) -> bool:
        if id(node) in mine:
            return False
        if isinstance(node, dict):
            return suggestion_id in node or any(outside(v) for v in node.values())
        if isinstance(node, list):
            return any(outside(v) for v in node)
        return bool(node == suggestion_id)

    # The threads name every suggestion and hold no position.
    return bool(mine) and not outside({k: v for k, v in raw.items() if k not in ("suggestions", "comments")})


def may_accept_in_header(body: list[dict[str, Any]], suggestion_ids: list[str]) -> bool:
    """Return whether accepting these header-only suggestions together leaves the same header lines and edit-mode tag."""
    accepted = set(suggestion_ids)
    lines = header_lines(body)
    new_texts: dict[int, str] = {}
    for i, line in enumerate(lines):
        kept = []
        for run in _header_runs(line):
            inserted, deleted = set(run.get("suggestedInsertionIds") or ()), set(run.get("suggestedDeletionIds") or ())
            if (inserted | deleted) & accepted and "\n" in run.get("content", ""):
                return False  # it would split a header line in two or join one to the next
            if inserted <= accepted and not deleted & accepted:
                kept.append(str(run.get("content", "")))
        new_texts[i] = "".join(kept).rstrip("\n")
    return bool(new_texts) and _keeps_header(body, lines, new_texts)


class HeaderEntryError(ValueError):
    """An entry, a value or a tag in the header can't be changed directly."""


def _first_tab_body(raw: dict[str, Any]) -> list[dict[str, Any]]:
    body: list[dict[str, Any]] = select_tab(raw)[0].get("body", {}).get("content", [])
    return body


def first_tab_text(raw: dict[str, Any], start: int, end: int) -> str:
    """The first tab's text between two of Google's positions, as it reads with every pending suggestion rejected."""
    text, starts, _ends = _accepted_chars(
        {"paragraph": {"elements": [pe for el in _first_tab_body(raw) for pe in (el.get("paragraph") or {}).get("elements", [])]}}
    )
    return "".join(char for char, at in zip(text, starts, strict=True) if start <= at < end)


def _split_names(names: str) -> list[str]:
    return [name.strip() for name in names.split(",") if name.strip()]


def notified_agents(raw: dict[str, Any]) -> list[str] | None:
    """The agents that the entry Notified of user edits names, as the first tab's header reads with all suggestions rejected; None without the entry."""
    entries = [m["names"] for text, _ in find_header_lines(_first_tab_body(raw)) for m in _NOTIFIED_RE.finditer(text)]
    return list(dict.fromkeys(name for names in entries for name in _split_names(names))) if entries else None


def doc_owner(raw: dict[str, Any]) -> str | None:
    """The first name after Owner: in the first tab's header, or None."""
    for text, _ in find_header_lines(_first_tab_body(raw)):
        if (owner := OWNER_RE.search(text)) and (names := re.split(r"[,\s]+", owner["names"])) and names[0]:
            return names[0]
    return None


def _own_header_lines(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """The first tab's header lines that nn-gdocs may change by itself. On a #suggest doc, an untagged one may be a sentence of the user's."""
    return header_lines(_first_tab_body(raw), may_be_untagged=resolve_write_mode(raw, "auto", None, False)[0] == "EDIT")


def _edit_in_line(line: dict[str, Any], first: int, last: int, new_text: str) -> HeaderEdit:
    """The edit that puts new_text in place of the line's characters first to last."""
    text, starts, ends = _accepted_chars(line)
    start, end = (starts[first], ends[last - 1]) if first < last else (starts[first],) * 2
    if first < last and ends[first : last - 1] != starts[first + 1 : last]:
        raise HeaderEntryError("a pending suggestion, a smart chip or a picture stands in the part of the header to change; settle or move it first")
    _check_place_in_line(line, text, start, end)
    return start, end, new_text


def _check_place_in_line(line: dict[str, Any], text: str, start: int, end: int) -> None:
    if _LINE_BREAK_RE.search(text.removesuffix("\n")):
        raise HeaderEntryError(
            "the header line to change has a line break (Shift+Enter) in it, and ordinary text may stand behind that; make it two paragraphs first"
        )
    is_behind_new_text = any(pe.get("endIndex") == start and (pe.get("textRun") or {}).get("suggestedInsertionIds") for pe in line["paragraph"]["elements"])
    if _touches_pending(line, start, end) or _inserted_at(line, end) or is_behind_new_text:
        raise HeaderEntryError("a pending suggestion touches the part of the header to change; settle it first")


def plan_header_value(raw: dict[str, Any], field: str, pattern: re.Pattern[str], new_text: str, *, first_name_only: bool = False) -> HeaderEdit:
    """The edit that gives the field that pattern finds a new value: its last group, or only the first name in it. field is its name, for a message."""
    found = [(line, m) for line in _own_header_lines(raw) for m in pattern.finditer(_accepted_chars(line)[0])]
    if len(found) != 1:
        raise HeaderEntryError(
            f"the header has the field to change, {field}, twice; make one of the two first"
            if found
            else f"the field to change, {field}, isn't in a header line that can be edited directly. If a pending suggestion splits a header line, have it accepted or "
            "rejected first. Otherwise move the field, with its old value, into a line that can be edited directly: one above any table or horizontal line "
            "that starts with Parent:, Index: or Owner: and has a #tag. If there is only a line of #tags, put the field at its start. Then run the same "
            "command again. Don't type the new value by hand: the value in Drive would stay unwritten."
        )
    line, m = found[0]
    first, last = m.span(m.lastindex or 0)
    if first_name_only:
        last = first + len(re.split(r"[,\s]", m.string[first:last])[0])
    return _edit_in_line(line, first, last, new_text)


_STATUS_TAG_RE = re.compile(r"(?<![\w-])#(?:not_user_approved|raw|placeholder|live|aspirational)(?![\w-])")


def plan_status_tag(raw: dict[str, Any], tag: str | None) -> list[HeaderEdit]:
    """The edits that put #live or #aspirational (tag, without the #) in the header, in place of the doc's status tag if it has one, or that take such a tag away.

    A new tag stands in front of #edit or #suggest, or else at the end of the first header line. When a tag goes, #not_user_approved takes its place behind "Status:", or
    where the line would be empty.
    """
    lines = _own_header_lines(raw)
    found = [(line, m) for line in lines for m in _STATUS_TAG_RE.finditer(_accepted_chars(line)[0])]
    if sum(len(_STATUS_TAG_RE.findall(text)) for text, _ in find_header_lines(_first_tab_body(raw))) != len(found):
        raise HeaderEntryError(
            "the tag that says whether the doc is approved can't be changed directly, because a pending suggestion splits a header line; settle it first"
        )
    if len(found) > 1:
        raise HeaderEntryError(
            "the header has more than one of the tags #not_user_approved, #placeholder, #live and #aspirational; leave only the doc's own first"
        )
    if tag is None:
        if not found or found[0][1][0] in ("#not_user_approved", "#raw", "#placeholder"):
            return []
        line, m = found[0]
        first, last = _entry_span(m.string, m)
        _text, starts, ends = _accepted_chars(line)
        # A smart chip between the tag and the end of its span stays, with what is beyond it.
        first = next((i for i in range(m.start(), first, -1) if ends[i - 1] != starts[i]), first)
        last = next((i for i in range(m.end(), last) if ends[i - 1] != starts[i]), last)
        is_needed = "Status:" in m.string or not (m.string[:first] + m.string[last:]).strip()
        return [_edit_in_line(line, *m.span(), "#not_user_approved") if is_needed else _edit_in_line(line, first, last, "")]
    if found:
        line, m = found[0]
        return [] if m[0] == f"#{tag}" else [_edit_in_line(line, *m.span(), f"#{tag}")]
    if not lines:
        raise HeaderEntryError('the doc has no header line that can be edited directly, such as "Parent: ...", so there is no place for the tag')
    for line in lines:
        if m := _EDIT_MODE_TAG_RE.search(_accepted_chars(line)[0]):
            return [_edit_in_line(line, m.start(), m.start(), f"#{tag} · ")]
    text, _starts, ends = _accepted_chars(lines[0])
    at = ends[len(text.rstrip()) - 1]
    if any(pe["startIndex"] >= at and "textRun" not in pe for pe in lines[0]["paragraph"]["elements"]):
        at = lines[0]["endIndex"] - 1  # behind a smart chip or a picture
    _check_place_in_line(lines[0], text, at, at)
    return [(at, at, f" · #{tag}")]


def check_header_edits(raw: dict[str, Any], edits: list[HeaderEdit], *, may_have_breaks: bool = False) -> None:
    """Raise HeaderEntryError unless these edits may all be made directly. may_have_breaks allows a line with a soft line break in it."""
    if edits and not raw.get("revisionId"):
        raise HeaderEntryError(
            "Google gave no revision ID, as for an account that may not edit the doc. If you "
            "have an --account of your own that may edit it, run the same command again with that one. Otherwise ask the doc's owner to run it."
        )
    is_suggest = resolve_write_mode(raw, "auto", None, False)[0] == "SUGGEST"
    if edits and is_suggest and not may_edit_header_directly(_first_tab_body(raw), edits, may_have_breaks=may_have_breaks):
        raise HeaderEntryError("on this #suggest doc, the change can't be made directly in the header")


def is_calling_agent_settled(raw: dict[str, Any]) -> bool:
    """Whether the agent that NN_AGENT_NAME names needn't be noted in Drive: there is none, by the header it hears of decisions already, or raw is a test doc.

    An Owner in the header is the one in Drive, because the command that sets it there changes both.
    """
    name = os.environ.get("NN_AGENT_NAME", "").strip()
    told = [*(notified_agents(raw) or []), doc_owner(raw) or ""]
    return not name or str(raw.get("title") or "").startswith("NN Test") or any(is_same_agent(name, other) for other in told)


def _entry_span(text: str, entry: re.Match[str]) -> tuple[int, int]:
    """Where the whole entry stands in its line, with the · in front of it, or else the one after it."""
    if before := re.search(r"[ \t\xa0]*·[ \t\xa0]*$", text[: entry.start()]):
        return before.start(), entry.end()
    after = re.match(r"[ \t\xa0]*·[ \t\xa0]*", text[entry.end() :])
    return entry.start(), entry.end() + (after.end() if after else 0)


def plan_notified_removal(raw: dict[str, Any], *, remove: str = "") -> list[HeaderEdit]:
    """The edits of the first tab that take this agent, or without a name the whole entry, out of the entry Notified of user edits.

    There are none when it isn't there. Raises HeaderEntryError when the entry can't be changed directly.
    """
    names = notified_agents(raw)
    if names is None or (remove and not any(is_same_agent(name, remove) for name in names)):
        return []
    body = _first_tab_body(raw)
    if sum(len(_NOTIFIED_RE.findall(text)) for text, _ in find_header_lines(body)) > 1:
        raise HeaderEntryError("the header has the entry twice; make one of the two first")
    found = next(((line, m) for line in header_lines(body) if (m := _NOTIFIED_RE.search(_accepted_chars(line)[0]))), None)
    if found is None:
        raise HeaderEntryError("the entry isn't in a header line that can be edited directly, or a pending suggestion splits that line")
    line, entry = found
    text, starts, ends = _accepted_chars(line)

    def cut(first: int, last: int) -> HeaderEdit:
        if ends[first : last - 1] != starts[first + 1 : last]:
            raise HeaderEntryError("a smart chip or a picture stands in the part to remove; move it out of the entry first")
        return (starts[first], ends[last - 1], "")

    end = ends[entry.end() - 1]
    if _inserted_at(line, end) or _touches_pending(line, starts[entry.start()], end):
        raise HeaderEntryError("a pending suggestion touches the entry; settle it first")
    if remove and any(not is_same_agent(name, remove) for name in names):
        spans = [m.span() for m in re.finditer(r"[^,\s](?:[^,]*[^,\s])?", entry["names"])]
        offset = entry.start("names")
        keeps = [not is_same_agent(entry["names"][s:e], remove) for s, e in spans]
        first = keeps.index(True)
        edits = [cut(offset + spans[0][0], offset + spans[first][0])] if first else []
        edits += [cut(offset + spans[k - 1][1], offset + spans[k][1]) for k in range(first + 1, len(spans)) if not keeps[k]]
    else:
        edits = [cut(*_entry_span(text, entry))]
    if not may_edit_header_directly(body, edits, may_have_breaks=True):
        raise HeaderEntryError(
            f"the change isn't wholly inside a header line, or a pending suggestion touches the place. If the line with {NOTIFIED_LABEL!r} has a pending "
            "suggestion, have it accepted or rejected. Otherwise put the whole entry in one header line, with · between it and what stands before and "
            "after it; only for this may you edit the entry by hand. Then run the same command again."
        )
    return edits


def _inserted_at(line: dict[str, Any], index: int) -> bool:
    return any(pe.get("startIndex") == index and (pe.get("textRun") or {}).get("suggestedInsertionIds") for pe in line["paragraph"].get("elements", []))


def drop_notified_entry(raw: dict[str, Any]) -> None:
    """Take the entry Notified of user edits out of the first tab's header in raw."""
    body = _first_tab_body(raw)
    if not any(NOTIFIED_LABEL in "".join(str(run.get("content") or "") for run in _header_runs(el)) for el in body if "paragraph" in el):
        return
    for _, lines in find_header_lines(body):
        for line in lines:
            text, starts, _ends = _accepted_chars(line)
            cut = {starts[i] for m in _NOTIFIED_RE.finditer(text) for i in range(*_entry_span(text, m))}
            for pe in line["paragraph"].get("elements", []) if cut else ():
                if run := pe.get("textRun"):
                    kept, index = [], pe.get("startIndex", 0)
                    for char in run.get("content", ""):
                        kept += [] if index in cut else [char]
                        index += 2 if ord(char) > 0xFFFF else 1
                    run["content"] = "".join(kept)


def without_notified_entry(line: str) -> str:
    """The text of a header line without the entry Notified of user edits, which nn-gdocs changes by itself."""
    if entry := _NOTIFIED_RE.search(line):
        start, end = _entry_span(line, entry)
        line = line[:start] + line[end:]
    return line


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
