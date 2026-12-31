"""Build the Docs API requests that insert or append text, or replace every occurrence of a text."""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from typing import Any

from nn_gdocs.build_text_requests__common import (
    _build_inline_link_style_requests,
    _build_text_requests,
    _code_look_requests,
    _font_requests,
    _text_style_requests,
    _validate_not_protected_boundary,
    build_list_paragraph_requests,
)
from nn_gdocs.doc_body_elements__common import TextRange, _tab_body, select_tab, utf16_len
from nn_gdocs.doc_name_links import InlineLinkSpan, NameFinder, NamesFound, find_no_names
from nn_gdocs.doc_paragraph_marks__common import split_heading_marks, split_list_markers
from nn_gdocs.doc_paragraph_place__common import ParagraphPlace, paragraph_at
from nn_gdocs.doc_text_index import body_end_index
from nn_gdocs.doc_text_styles__common import code_look_at, styles_taken_at
from nn_gdocs.numbered_lines import SettledText, split_number_marks
from nn_gdocs.parse_new_text__common import _PLAIN_PLACE, _normalize_docs_text, heading_lines_after_write, parse_inline_links, parse_new_text
from nn_gdocs.write_mode__common import WriteMode


def build_insert_after_requests(
    anchor: TextRange,
    text: str,
    *,
    write_mode: WriteMode,
    required_revision_id: str | None = None,
    at_paragraph_start: bool = False,
    at_paragraph_end: bool = False,
    place: ParagraphPlace = _PLAIN_PLACE,
    find_names: NameFinder = find_no_names,
    ends_list: bool = False,
    code_look: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a batchUpdate payload inserting ``text`` immediately after ``anchor``.

    Line-start ``- `` lines become real bullets; ``at_paragraph_start`` says
    ``anchor.end_index`` starts a paragraph and ``at_paragraph_end`` that it is that
    paragraph's closing newline. ``place`` is ``anchor.end_index`` in the doc; without it, ``# `` lines stay as typed.
    With ``ends_list``, new lines without a mark below a list item are normal text, not more items.
    ``code_look`` is the font and color of the code that the text belongs to, if there is any.
    """
    if not text:
        raise ValueError("Inserted text must not be empty.")
    _validate_not_protected_boundary(anchor, operation="insert after")
    plain_text, inline_links, list_lines, headings, numbers = parse_new_text(text, place, at_start=at_paragraph_start)
    if not plain_text:
        raise ValueError("Inserted text must not be empty after normalizing control characters.")
    in_headings = heading_lines_after_write(
        plain_text, list_lines=list_lines | numbers.lines, headings=headings, place=place, last_line_ends_paragraph=at_paragraph_end
    )
    names = find_names(plain_text, inline_links, in_headings)
    text_styles = _build_inline_link_style_requests(
        base_index=anchor.end_index,
        plain_text=plain_text,
        inline_links=inline_links,
        tab_id=anchor.tab_id,
        uniform_link=None,
        uniform_link_url=None,
        ends_in_link=bool(anchor.ends_in_link or anchor.link or anchor.link_url),
        preserve_link=False,
        names=names,
    )
    requests = _build_text_requests(
        plain_text,
        text_styles,
        base_index=anchor.end_index,
        write_mode=write_mode,
        place=place,
        list_lines=list_lines,
        headings=headings,
        numbers=numbers,
        last_line_ends_paragraph=at_paragraph_end,
        ends_list=ends_list,
        tab_id=anchor.tab_id,
        code_styles=_code_look_requests(anchor.end_index, plain_text, names, code_look, anchor.tab_id),
    )
    write_control: dict[str, Any] = {"writeMode": write_mode}
    if required_revision_id:
        write_control["requiredRevisionId"] = required_revision_id
    return {
        "requests": requests,
        "writeControl": write_control,
    }


def build_insertion(
    raw: dict[str, Any],
    settled: SettledText,
    anchor: TextRange,
    *,
    write_mode: WriteMode,
    find_names_at: Callable[[int], NameFinder],
    ends_list: bool = False,
    place: ParagraphPlace | None = None,
    replaces_code: bool = False,
    tab_id: str | None = None,
    tab_id_only: bool = False,
) -> list[dict[str, Any]]:
    """The requests that insert ``settled`` text after ``anchor``, and those of its lines that join a list beside it at that list's item.

    ``place`` is the anchor's end, if another change gives that paragraph another kind. With ``replaces_code``, the text and other changes
    replace the code there together."""
    requests: list[dict[str, Any]] = []
    for index, text in settled.pieces(anchor.end_index):
        is_moved = index != anchor.end_index
        old = paragraph_at(raw, index, tab_id=tab_id, tab_id_only=tab_id_only)
        here = old if is_moved or place is None else place
        # What is only added beside code stays as Google makes it, except above code that another change makes a heading, which would clear its font.
        is_code = replaces_code or here.at_start and here.in_heading and not old.in_heading
        code_look = code_look_at(_tab_body(raw, tab_id, tab_id_only), index if here.at_start else index - 1) if is_code else None
        requests += build_insert_after_requests(
            TextRange(index, index, tab_id=anchor.tab_id, ends_in_link=True) if is_moved else anchor,
            text,
            write_mode=write_mode,
            at_paragraph_start=here.at_start,
            at_paragraph_end=here.at_text_end,
            place=here,
            find_names=find_names_at(index),
            ends_list=ends_list,
            code_look=code_look,
        )["requests"]
        if is_moved and (taken := styles_taken_at(_tab_body(raw, tab_id, tab_id_only), index)):
            # The words of that item say nothing about the new one. The line break that now ends the item above keeps its style, which its number has too.
            plain = parse_new_text(text, here, at_start=here.at_start).plain
            span = (int(plain.startswith("\n")), utf16_len(plain), {})
            requests += _text_style_requests(index, plain, [span], ",".join(taken), anchor.tab_id)
    if not requests:
        raise ValueError("Inserted text must not be empty.")
    return requests


def split_append(
    raw: dict[str, Any], settled: SettledText, *, write_mode: WriteMode, find_names_at: Callable[[int], NameFinder], tab_id: str | None, tab_id_only: bool
) -> tuple[list[dict[str, Any]], str]:
    """The requests for those first lines of an append that join the list above the doc's empty last paragraph, at its last item, and the rest of the text."""
    if not settled.head or not settled.above:
        return [], settled.text
    lines = settled.text.split("\n")
    joining = SettledText("\n".join(lines[: settled.head]), above=settled.above, head=settled.head)
    end, resolved_tab = body_end_index(raw, tab_id=tab_id, tab_id_only=tab_id_only)
    anchor = TextRange(end, end, tab_id=resolved_tab)
    requests = build_insertion(raw, joining, anchor, write_mode=write_mode, find_names_at=find_names_at, tab_id=tab_id, tab_id_only=tab_id_only)
    return requests, settled.rest_of(lines)


def build_append_requests(
    text: str,
    *,
    write_mode: WriteMode,
    tab_id: str | None = None,
    insert_index: int | None = None,
    required_revision_id: str | None = None,
    ends_in_link: bool = False,
    at_paragraph_start: bool = False,
    ends_in_list_item: bool = False,
    place: ParagraphPlace = _PLAIN_PLACE,
    find_names: NameFinder = find_no_names,
    at_item_above: Sequence[dict[str, Any]] = (),
) -> dict[str, Any]:
    """Build a batchUpdate payload appending ``text`` (with optional inline ``[label](url)`` links).

    Line-start ``- `` lines become real bullets. ``ends_in_list_item`` says the body's
    last paragraph is a real list item, so the appended paragraphs would inherit its
    bullet; they are cleared. ``at_paragraph_start`` says ``insert_index`` starts a paragraph. ``place`` is
    ``insert_index`` in the doc; without it, ``# `` lines stay as typed. ``at_item_above`` are the requests that ``split_append`` made
    for the lines in front of ``text``, which can then be empty.
    """
    write_control: dict[str, Any] = {"writeMode": write_mode}
    if required_revision_id:
        write_control["requiredRevisionId"] = required_revision_id
    if at_item_above and not text:
        return {"requests": [*at_item_above], "writeControl": write_control}
    if not text:
        raise ValueError("Appended text must not be empty.")
    plain_text, inline_links, list_lines, headings, numbers = parse_new_text(text, place, at_start=at_paragraph_start)
    if not plain_text:
        raise ValueError("Appended text must not be empty after normalizing control characters.")

    ends_pending_kind = write_mode == "SUGGEST" and place.has_pending_kind and "\n" in plain_text
    needs_paragraphs = bool(
        ends_pending_kind or list_lines or headings or numbers.lines or numbers.is_rest or ((ends_in_list_item or place.in_heading) and "\n" in plain_text)
    )
    in_headings = heading_lines_after_write(plain_text, list_lines=list_lines | numbers.lines, headings=headings, place=place, last_line_ends_paragraph=True)
    names = find_names(plain_text, inline_links, in_headings)
    if at_item_above or inline_links or names or needs_paragraphs or (ends_in_link and insert_index is not None):
        if insert_index is None:
            raise ValueError("insert_index is required when building append requests with links, list lines or headings.")
        text_styles = _build_inline_link_style_requests(
            base_index=insert_index,
            plain_text=plain_text,
            inline_links=inline_links,
            tab_id=tab_id,
            uniform_link_url=None,
            ends_in_link=ends_in_link,
            preserve_link=False,
            names=names,
        )
        requests = _build_text_requests(
            plain_text,
            text_styles,
            base_index=insert_index,
            write_mode=write_mode,
            place=place,
            list_lines=list_lines,
            headings=headings,
            numbers=numbers,
            last_line_ends_paragraph=True,
            clear_inherited_bullets=ends_in_list_item,
            ends_pending_kind=ends_pending_kind,
            tab_id=tab_id,
        )
        return {"requests": [*requests, *at_item_above], "writeControl": write_control}

    end_loc: dict[str, Any] = {}
    if tab_id:
        end_loc["tabId"] = tab_id
    return {
        "requests": [{"insertText": {"endOfSegmentLocation": end_loc, "text": plain_text}}],
        "writeControl": write_control,
    }


def _body_start_after_first_hr(
    raw_doc: dict[str, Any],
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
) -> int:
    """Return index right after the first horizontalRule paragraph (or 1 if none)."""
    doc_tab, _ = select_tab(raw_doc, tab_id=tab_id, id_only=tab_id_only)
    for el in doc_tab.get("body", {}).get("content", []):
        para = el.get("paragraph")
        if not isinstance(para, dict):
            continue
        if any("horizontalRule" in pe for pe in para.get("elements", [])):
            end = el.get("endIndex")
            if isinstance(end, int) and end >= 1:
                return end
    return 1


def build_replace_all_requests(
    text: str,
    *,
    body_end: int,
    body_start: int = 1,
    tab_id: str | None = None,
    required_revision_id: str | None = None,
    find_names: NameFinder = find_no_names,
) -> dict[str, Any]:
    """Build a writeMode=EDIT batchUpdate payload replacing body content from ``body_start`` to ``body_end``.

    Strips Markdown heading prefixes (``#``..``######`` outside code fences) into
    native ``HEADING_1``..``HEADING_6`` paragraph styles, turns line-start ``- `` lines
    into real bullets with 6 pt below and the numbered lines that ``settle_whole_text`` marked into numbered lists, and converts inline ``[label](https://...)``
    spans into clickable hyperlinks. Intended for agent working docs (such as
    handoff docs) that are rewritten each round. Note: nested (indented)
    list lines stay literal text, Markdown tables are not converted, and
    comments anchored in the replaced body become orphaned.
    """
    if body_start < 1:
        raise ValueError(f"body_start must be >= 1, got {body_start}")
    normalized = _normalize_docs_text(text, keeps_line_marks=True).rstrip("\n")
    if not normalized.strip():
        raise ValueError("Replacement text must not be empty.")
    normalized, headings = split_heading_marks(normalized)
    normalized, list_lines = split_list_markers(normalized, headings=headings)
    normalized, numbers = split_number_marks(normalized)

    plain_lines: list[str] = []
    heading_ranges: list[tuple[int, int, str]] = []
    link_spans: list[InlineLinkSpan] = []
    cursor = 0

    for line_no, content_line in enumerate(normalized.split("\n")):
        plain_line, line_links = parse_inline_links(content_line)
        plain_lines.append(plain_line)
        line_u16 = utf16_len(plain_line)
        for span in line_links:
            link_spans.append(InlineLinkSpan(cursor + span.utf16_start, cursor + span.utf16_end, span.url))
        if line_no in headings:
            heading_ranges.append((body_start + cursor, body_start + cursor + line_u16 + 1, f"HEADING_{headings[line_no]}"))
        cursor += line_u16 + 1

    full_plain = "\n".join(plain_lines)
    if not full_plain.strip():
        raise ValueError("Replacement text must not be empty after normalizing control characters.")
    full_u16 = utf16_len(full_plain)
    names = find_names(full_plain, link_spans, headings)
    link_spans += names.links

    def _range(start: int, end: int) -> dict[str, Any]:
        rng: dict[str, Any] = {"startIndex": start, "endIndex": end}
        if tab_id:
            rng["tabId"] = tab_id
        return rng

    requests: list[dict[str, Any]] = []
    if body_end > body_start:
        requests.append({"deleteContentRange": {"range": _range(body_start, body_end)}})

    loc: dict[str, Any] = {"index": body_start}
    if tab_id:
        loc["tabId"] = tab_id
    requests.append({"insertText": {"location": loc, "text": full_plain}})

    # Reset stale headings, bullets, list spacing and indents, and link styling from the previous body before applying new ones.
    # The bullets go first, because deleting one leaves its indent behind.
    requests.append({"deleteParagraphBullets": {"range": _range(body_start, body_start + full_u16 + 1)}})
    requests.append(
        {
            "updateParagraphStyle": {
                "range": _range(body_start, body_start + full_u16 + 1),
                "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
                "fields": "namedStyleType,spaceBelow,indentStart,indentFirstLine",
            }
        }
    )
    requests.append(
        {
            "updateTextStyle": {
                "range": _range(body_start, body_start + full_u16),
                "textStyle": {},
                "fields": "link",
            }
        }
    )
    # The old body's font and color go too, also from the last line break, which Google includes in a range that reaches it.
    # This comes before the links are set, because clearing a color would also take a link's blue.
    clear_range = _range(body_start, body_start + full_u16)
    requests.append({"updateTextStyle": {"range": clear_range, "textStyle": {}, "fields": "foregroundColor,weightedFontFamily"}})
    requests.extend(_font_requests(body_start, full_plain, NamesFound(green=names.green), tab_id))
    for h_start, h_end, style in heading_ranges:
        requests.append(
            {
                "updateParagraphStyle": {
                    "range": _range(h_start, h_end),
                    "paragraphStyle": {"namedStyleType": style},
                    "fields": "namedStyleType",
                }
            }
        )
    for span in link_spans:
        requests.append(
            {
                "updateTextStyle": {
                    "range": _range(body_start + span.utf16_start, body_start + span.utf16_end),
                    "textStyle": {"link": {"url": span.url}},
                    "fields": "link",
                }
            }
        )
    requests.extend(
        build_list_paragraph_requests(
            base_index=body_start,
            plain_text=full_plain,
            list_lines=list_lines,
            last_line_ends_paragraph=True,
            numbers=numbers,
            tab_id=tab_id,
        )
    )

    write_control: dict[str, Any] = {"writeMode": "EDIT"}
    if required_revision_id:
        write_control["requiredRevisionId"] = required_revision_id
    return {"requests": requests, "writeControl": write_control}


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
