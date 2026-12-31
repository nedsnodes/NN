"""Say what kind of paragraph a doc index is in, and what text and looks stand around it."""

from __future__ import annotations

import itertools
import sys
from dataclasses import dataclass, field
from typing import Any

from nn_gdocs.doc_body_elements__common import CODE_BLOCK_EDGE, _iter_paragraph_elements, select_tab, utf16_len
from nn_gdocs.doc_header_lines__common import find_header_lines
from nn_gdocs.doc_paragraph_marks__common import _HEADING_STYLES, _LIST_LINE_RE, _is_numbered, fence_after, suggested_kind
from nn_gdocs.doc_text_index import _all_positions, build_char_index_map
from nn_gdocs.doc_text_styles__common import _is_monospace_font, is_green_term_style

# Many of these docs hold a file's exact source, or belong to one agent that rewrites them often.
EXACT_SOURCE_TITLE_ENDINGS = ("__prompt", "__instructions", "__messages")


@dataclass(frozen=True)
class ParagraphPlace:
    """Where a body index sits in its paragraph."""

    at_start: bool = False
    at_text_end: bool = False
    has_pending_break: bool = False  # the paragraph's line break is only suggested, or pending deletion
    bulleted: bool = False
    numbered: bool = False  # a list item with a number or letter
    nested: bool = False  # a list item below the top level
    list_level: tuple[str, int] | None = None  # the ID of a list item's list in the doc, and its level there
    below_nested: bool = False  # the paragraph above is such an item
    starts_list: bool = False  # a list item whose paragraph above isn't one, or is a heading
    paragraph_start: int = -1
    paragraph_end: int = -1  # just behind its line break
    named_style: str = ""  # of the paragraph, such as HEADING_2
    pending_named_style: str = ""  # the same once its pending suggestions are accepted
    has_pending_kind: bool = False  # a pending suggestion changes its style or its bullet
    is_only_suggested: bool = False  # all its words are pending insertions
    indents: dict[str, Any] = field(default_factory=dict, hash=False)  # the paragraph's own indentStart and indentFirstLine, if it has any
    in_table: bool = False
    in_code_block: bool = False  # one of Google's own, not a typed fence
    takes_headings: bool = False  # a "# " line written here becomes a heading, unless a code fence is open
    fence: str | None = None  # the typed code fence that is open here
    below: ParagraphPlace | None = None  # at the end of a heading: the start of the paragraph right below it, if new lines can go in front of that

    @property
    def in_heading(self) -> bool:
        return self.named_style in _HEADING_STYLES

    @property
    def kind(self) -> str:
        """The paragraph's kind as paragraph_kind_set names it, or "" for any other, such as a title or a numbered item."""
        if self.bulleted:
            return "" if self.numbered or self.in_heading else "bullet"
        return {"NORMAL_TEXT": "normal_text", **{f"HEADING_{n}": f"h{n}" for n in range(1, 7)}}.get(self.named_style, "")


def with_new_bullet_on_new_line(text: str, place: ParagraphPlace) -> str:
    """Text that goes in at ``place``, below the paragraph that ends there if it starts with a "- " line, which would only be typed text behind other words."""
    is_behind_words = place.at_text_end and not place.at_start and not place.has_pending_break
    keeps_marks = place.in_table or place.in_code_block or place.fence
    return f"\n{text}" if is_behind_words and not keeps_marks and _LIST_LINE_RE.match(text) else text


def paragraph_at(
    doc: dict[str, Any],
    index: int,
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
) -> ParagraphPlace:
    """Say where ``index`` sits in its paragraph, and what kind of paragraph and doc that is."""
    doc_tab, _ = select_tab(doc, tab_id=tab_id, id_only=tab_id_only)
    body = doc_tab.get("body", {}).get("content", [])
    above_is_list_item = above_is_nested = False
    for block in body:
        for el in _iter_paragraph_elements([block]):
            bulleted = isinstance(el["paragraph"].get("bullet"), dict)
            level = int(el["paragraph"]["bullet"].get("nestingLevel") or 0) if bulleted else 0
            style = el["paragraph"].get("paragraphStyle") or {}
            named_style = str(style.get("namedStyleType") or "")
            start, end = el.get("startIndex"), el.get("endIndex")
            if not (isinstance(start, int) and isinstance(end, int) and start <= index < end):
                above_is_list_item = bulleted and named_style not in _HEADING_STYLES
                above_is_nested = level > 0
                continue
            in_table = "table" in block
            blocks = _code_block_ranges(body)
            # A code block's closing edge can start the paragraph below the block; that paragraph's text starts after it.
            at_start = index == start or (index == start + 1 and any(last == start for _, last in blocks))
            below = None
            # A line break that is only suggested, or pending deletion, may go, and lines below it would then join the heading.
            line_break = (el["paragraph"].get("elements") or [{}])[-1].get("textRun") or {}
            has_pending_break = bool(line_break.get("suggestedInsertionIds") or line_break.get("suggestedDeletionIds"))
            if named_style in _HEADING_STYLES and index == end - 1 and not has_pending_break and not any(first == end for first, _ in blocks):
                below = paragraph_at(doc, end, tab_id=tab_id, tab_id_only=tab_id_only)
            runs = [run for pe in el["paragraph"].get("elements") or [] if (run := pe.get("textRun") or {}).get("content", "").strip()]
            new_kind = suggested_kind(el["paragraph"])
            return ParagraphPlace(
                at_start=at_start,
                at_text_end=index == end - 1,
                has_pending_break=has_pending_break,
                bulleted=bulleted,
                numbered=bulleted and _is_numbered(el["paragraph"]["bullet"], doc_tab.get("lists") or {}),
                nested=level > 0,
                list_level=(str(el["paragraph"]["bullet"].get("listId") or ""), level) if bulleted else None,
                below_nested=above_is_nested,
                starts_list=bulleted and not above_is_list_item,
                paragraph_start=start,
                paragraph_end=end,
                named_style=named_style,
                has_pending_kind=bool(new_kind),
                is_only_suggested=bool(runs) and all(run.get("suggestedInsertionIds") for run in runs),
                pending_named_style=str(new_kind.get("paragraphStyle", style).get("namedStyleType") or ""),
                indents={name: style[name] for name in ("indentStart", "indentFirstLine") if name in style},
                in_table=in_table,
                in_code_block=(in_code_block := any(first < index <= last for first, last in blocks)),
                takes_headings=not in_table and not _keeps_marks_as_typed(doc) and not in_code_block,
                fence=_open_fence_at(body, index),
                below=below if below and below.paragraph_start == end else None,  # a table or the doc's end can be there instead
            )
    return ParagraphPlace()


@dataclass(frozen=True)
class TextAround:
    """What new text lands in, for deciding whether a name in it is a doc's name or part of a path or of code."""

    before: str = ""  # the text on its left in the same paragraph
    after: str = ""
    fence: str | None = None  # the typed code fence that is open here
    is_code: bool = False  # in one of Google's own code blocks, or takes a monospaced font
    green_run: str | None = (
        None  # the text of the run whose font it takes, if that is in GREEN_TERM_STYLE and none of the run's text stays on its other side; empty in an empty paragraph
    )
    replaces_green_run: bool = False  # it takes the place of exactly that run, which has text
    drops_font: bool = False  # it would take a font from there that it must not have
    in_header: bool = False  # it starts in one of the doc's header lines
    is_whole_text: bool = False  # it is the whole text of the doc or tab, which may hold header lines of its own


@dataclass(frozen=True)
class _FontRun:
    """The text whose font new text takes. A green stretch counts as one, though bold on a part splits it into several runs."""

    text: str  # without what is pending deletion, unless all of it is, and without a line break at its end
    first: int  # where the stretch starts, pending deletions included
    start: int  # where its text starts
    end: int


def _font_run_at(elements: list[dict[str, Any]], font_run: dict[str, Any]) -> _FontRun:
    def is_green(run: dict[str, Any]) -> bool:
        return is_green_term_style((run.get("textRun") or {}).get("textStyle") or {})

    stretches = [list(runs) for green, runs in itertools.groupby(elements, is_green) if green]
    stretch = next((runs for runs in stretches if any(run is font_run for run in runs)), [font_run])
    kept = [run for run in stretch if not (run.get("textRun") or {}).get("suggestedDeletionIds")] or stretch
    texts = [str((run.get("textRun") or {}).get("content") or "") for run in kept]
    # The line break can be a run of its own, after a pending deletion that follows the last text.
    last, last_text = next(((run, text) for run, text in zip(reversed(kept), reversed(texts), strict=True) if text.rstrip("\n")), (kept[-1], ""))
    end = last.get("startIndex", 0) + utf16_len(last_text.rstrip("\n"))
    return _FontRun("".join(texts).rstrip("\n"), stretch[0].get("startIndex", 0), kept[0].get("startIndex", 0), end)


def text_around(body: list[dict[str, Any]], start: int, end: int) -> TextAround:
    """What a replacement for the text from ``start`` to ``end`` lands in; for an insertion the two are the same.

    The new text goes in at ``end``, before the old text is deleted, so it takes the font of the old text's last character.
    """
    paragraphs = [el for el in _iter_paragraph_elements(body) if isinstance(el.get("startIndex"), int)]
    first = next((el for el in paragraphs if el["startIndex"] <= start < el["endIndex"]), None)
    last = next((el for el in paragraphs if el["startIndex"] <= end < el["endIndex"]), None)
    if first is None or last is None:
        return TextAround()
    text, _, ends, *_ = build_char_index_map([first])
    before = "".join(ch for ch, char_end in zip(text, ends, strict=True) if char_end <= start)
    text, starts, *_ = build_char_index_map([last])
    after = "".join(ch for ch, char_start in zip(text, starts, strict=True) if char_start >= end).rstrip("\n")
    font_index = end - 1 if end > last["startIndex"] else end
    font_run: dict[str, Any] = next(
        (run for run in last["paragraph"].get("elements") or [] if run.get("startIndex", 0) <= font_index < run.get("endIndex", 0)), {}
    )
    run_style = (font_run.get("textRun") or {}).get("textStyle") or {}
    in_code_block = any(edge < index <= last_edge for edge, last_edge in _code_block_ranges(body) for index in (start, end))
    fence = _open_fence_at(body, start)
    run = _font_run_at(last["paragraph"].get("elements") or [], font_run)
    beside_run = end <= run.start or (end >= run.end and (start == end or start <= run.start))
    is_green = beside_run and not in_code_block and fence is None and is_green_term_style(run_style)
    return TextAround(
        before=before,
        after=after,
        fence=fence,
        is_code=in_code_block or _is_monospace_font((run_style.get("weightedFontFamily") or {}).get("fontFamily")),
        green_run=run.text if is_green else None,
        replaces_green_run=is_green and bool(run.text) and run.first <= start <= run.start and end >= max(run.end, start + 1),
        in_header=any(first is el for _, elements in find_header_lines(body) for el in elements),
        is_whole_text=not any(
            str((run.get("textRun") or {}).get("content") or "").strip() for el in paragraphs for run in el["paragraph"].get("elements") or []
        ),
    )


def _keeps_marks_as_typed(doc: dict[str, Any]) -> bool:
    """Whether the doc's title marks it as a possible plain-text master, whose text is a file's exact source."""
    return str(doc.get("title") or "").strip().endswith(EXACT_SOURCE_TITLE_ENDINGS)


def _paragraph_text(element: dict[str, Any]) -> str:
    return "".join(str((run.get("textRun") or {}).get("content") or "") for run in (element.get("paragraph") or {}).get("elements") or [])


def _code_block_ranges(body: list[dict[str, Any]]) -> list[tuple[int, int]]:
    """The indices of each of Google's own code blocks' two edge characters, which pair up in order.

    The closing one may start the paragraph that follows the block, so only its own index says where the block ends.
    """
    edges = [
        int(run["startIndex"]) + utf16_len(content[:pos])
        for el in body
        for run in (el.get("paragraph") or {}).get("elements") or []
        for content in [str((run.get("textRun") or {}).get("content") or "")]
        for pos in _all_positions(content, CODE_BLOCK_EDGE)
    ]
    return list(zip(edges[::2], edges[1::2], strict=False))


def _open_fence_at(body: list[dict[str, Any]], index: int) -> str | None:
    """The typed code fence that is open at ``index``, if any; the text before ``index`` in its own paragraph counts.

    Fence marks inside Google's own code blocks are that block's text.
    """
    fence: str | None = None
    blocks = _code_block_ranges(body)
    for el in body:
        start = el.get("startIndex", 0)
        if "paragraph" not in el or start >= index or any(first <= start < last for first, last in blocks):
            continue
        if el["endIndex"] <= index or index - start >= len("```"):
            fence = fence_after(_paragraph_text(el).replace(CODE_BLOCK_EDGE, ""), fence)
    return fence


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
