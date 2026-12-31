"""Plan the replacement of a text in a Google doc, and build its Docs API requests."""

from __future__ import annotations

import functools
import itertools
import json
import re
import sys
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

from nn_gdocs.build_insertion__common import build_insertion
from nn_gdocs.build_text_requests__common import (
    _api_range,
    _build_inline_link_style_requests,
    _build_text_requests,
    _code_look_requests,
    _index_after,
    _numbered_list_request,
    _text_style_requests,
    _validate_not_protected_boundary,
    build_link_request,
    build_paragraph_kind_requests,
)
from nn_gdocs.doc_body_elements__common import TextRange, _tab_body, utf16_len
from nn_gdocs.doc_name_links import CodeFontVerdict, DocNameLinker, NameFinder, find_no_names
from nn_gdocs.doc_paragraph_marks__common import HEADING_LEVEL_MARKS, LIST_MARKER, fence_after
from nn_gdocs.doc_paragraph_place__common import ParagraphPlace, TextAround, paragraph_at, text_around
from nn_gdocs.doc_text_index import is_found_by_mark, part_of_target, short_links_as_words, split_at_line_breaks
from nn_gdocs.doc_text_styles__common import code_look_at, has_code_font, has_words_in_code_font, styles_not_to_take
from nn_gdocs.numbered_lines import (
    ListItem,
    NumberMarks,
    SettledText,
    count_lines_joining_above,
    items_taken,
    list_items,
    settle_insertion,
    settle_replacement,
)
from nn_gdocs.parse_new_text__common import _PLAIN_PLACE, _normalize_docs_text, heading_lines_after_write, parse_new_text, replace_changes_nothing
from nn_gdocs.render_markdown_line__common import encode_markdown_url
from nn_gdocs.write_mode__common import WriteMode


def build_replace_requests(
    target: TextRange,
    replacement: str,
    *,
    write_mode: WriteMode,
    required_revision_id: str | None = None,
    preserve_link: bool = True,
    lists: bool = True,
    at_paragraph_start: bool = False,
    at_paragraph_end: bool = False,
    place: ParagraphPlace = _PLAIN_PLACE,
    find_names: NameFinder = find_no_names,
    leaves_list: bool = False,
    continues_list: bool = False,
    clears_styles: Collection[str] = (),
    makes_numbered_lists: bool = True,
    code_look: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an atomic batchUpdate payload that works cleanly in both EDIT and SUGGEST mode.

    Supports inline ``[label](https://...)`` Markdown links in ``replacement`` and
    preserves ``target.link_url`` by default when replacing uniformly linked text.
    With ``lists``, line-start ``- `` lines become real bullets (see
    ``build_list_paragraph_requests``); ``at_paragraph_start`` says ``target`` starts a
    paragraph and ``at_paragraph_end`` that it ends at that paragraph's closing newline. ``place`` is the end of
    ``target`` in the doc; without it, ``# `` lines stay as typed. If ``target`` and the new text both have a line break,
    ``Replacement`` splits them first. With ``leaves_list``, the list item that ``target`` is in stops being one in the same
    write, so new lines without a mark are normal text, not more items. ``continues_list``: see ``build_list_paragraph_requests``.
    ``clears_styles`` names what the new text must not take over from the text beside it, such as bold.
    ``makes_numbered_lists``: see ``build_list_paragraph_requests``. ``code_look`` is the font and color of ``target``, if it is code.
    """
    _validate_not_protected_boundary(target, operation="replace")
    new = parse_new_text(replacement, place, at_start=at_paragraph_start, lists=lists)
    plain_replacement, inline_links, list_lines, headings, numbers = new
    if replacement and not plain_replacement:
        raise ValueError("Replacement text must not become empty after normalizing stripped characters; pass an empty string explicitly to delete.")
    requests: list[dict[str, Any]] = []
    if plain_replacement:
        in_headings = heading_lines_after_write(
            plain_replacement, list_lines=list_lines | numbers.lines, headings=headings, place=place, last_line_ends_paragraph=at_paragraph_end
        )
        names = find_names(plain_replacement, inline_links, in_headings)
        text_styles: list[dict[str, Any]] = []
        if clears_styles:
            text_styles += _text_style_requests(
                target.end_index, plain_replacement, [(0, utf16_len(plain_replacement), {})], ",".join(clears_styles), target.tab_id
            )
        text_styles += _build_inline_link_style_requests(
            base_index=target.end_index,
            plain_text=plain_replacement,
            inline_links=inline_links,
            tab_id=target.tab_id,
            uniform_link=target.link,
            uniform_link_url=target.link_url,
            ends_in_link=target.ends_in_link,
            preserve_link=preserve_link,
            is_suggestion=write_mode == "SUGGEST",
            link_goes_on=target.link_goes_on,
            names=names,
        )
        # The old words are deleted last, so that the indexes of the new text are the same in EDIT and SUGGEST modes.
        requests = _build_text_requests(
            plain_replacement,
            text_styles,
            base_index=target.end_index,
            write_mode=write_mode,
            place=place,
            list_lines=list_lines,
            headings=headings,
            numbers=numbers,
            last_line_ends_paragraph=at_paragraph_end,
            clear_inherited_bullets=leaves_list,
            continues_list=continues_list,
            makes_numbered_lists=makes_numbered_lists,
            tab_id=target.tab_id,
            code_styles=_code_look_requests(target.end_index, plain_replacement, names, code_look, target.tab_id),
        )
    # A bullet for the first new line goes on the paragraph that the old words still start. Google would delete their tabs, and so move every index.
    tabbed = target.text.rpartition("\n")[2][:60]
    makes_first_item = 0 in numbers.new_lists or any(
        r["createParagraphBullets"]["range"]["startIndex"] == target.end_index for r in requests if "createParagraphBullets" in r
    )
    if tabbed.startswith("\t") and makes_first_item:
        untab = {"op": "replace", "find": tabbed, "text": tabbed.lstrip("\t")}
        raise ValueError(
            "a list line would take the place of a paragraph's text that starts with a tab, which Google deletes when it makes a list item; "
            f"delete the tab first, in a change of its own: {json.dumps(untab, ensure_ascii=False)}; "
            "once it is gone from the doc, send this change again without the tab in the text to find"
        )
    if target.end_index > target.start_index:
        requests.append({"deleteContentRange": {"range": target.to_api_range()}})

    write_control: dict[str, Any] = {"writeMode": write_mode}
    if required_revision_id:
        write_control["requiredRevisionId"] = required_revision_id
    return {"requests": requests, "writeControl": write_control}


@dataclass(frozen=True)
class Replacement:
    """New text for a range of the doc, as ``plan_replacement`` finds it. ``build_requests`` replaces the words in each paragraph by themselves."""

    raw: dict[str, Any]
    target: TextRange
    find: str
    typed_text: str
    text: str  # typed_text with its short links written out; both, and find, have the marks of numbered_lines.py for their numbers, and HEADING_LEVEL_MARKS
    is_same: bool  # the doc would stay as it is
    preserve_link: bool
    names: DocNameLinker | None
    tab_id: str | None
    tab_id_only: bool
    first: ParagraphPlace  # where target starts
    last: ParagraphPlace  # where it ends
    place: ParagraphPlace  # last, but with the code fence that is open there once the old text is gone
    plain_text: str  # text without its marks and the addresses of its links
    list_lines: frozenset[int]
    headings: dict[int, int]
    numbers: NumberMarks
    settled: SettledText
    verdict: CodeFontVerdict | None = None  # on the font, if this is one of several changes that replace lines of code together
    narrowed: Replacement | None = None  # the same change without the lines that it leaves as they are, to make instead: see plan_replacement
    narrowed_offset: int = 0  # where narrowed starts in the text of target
    new_lines: str = ""  # with an empty find: the text before its numbered lines were settled, but with its short links written out

    @property
    def marked_lines(self) -> frozenset[int]:
        return self.list_lines | self.headings.keys() | self.numbers.lines

    @property
    def kind_of_first_line(self) -> str:
        """The kind that the first new line's mark gives it, as in ``place_of_kind``."""
        if 0 in self.headings:
            return f"h{self.headings[0]}"
        return "bullet" if 0 in self.list_lines else "number" if 0 in self.numbers.new_lists else ""

    @property
    def is_marked(self) -> bool:
        return bool(self.marked_lines)

    @functools.cached_property
    def code_font(self) -> Literal["kept", "dropped"] | None:
        """What the new text does with the font of whole paragraphs of code that it replaces. None if it takes no such font, or if nobody has to know.

        A line that becomes a list item or a heading, when none of the paragraphs was one, shows that the text is no code: it drops the font.
        Any other text keeps it, but another number of lines can be a longer example as well as prose, so the caller is told.
        """
        if self.verdict:
            return self.verdict.code_font
        if self.narrowed:
            return self.narrowed.code_font
        first, last = self.first, self.last
        if self.is_same or not self.plain_text.strip() or first.in_code_block or last.in_code_block:
            return None
        if not has_words_in_code_font(_tab_body(self.raw, self.tab_id, self.tab_id_only), self.target):
            return None  # nearly always, and the rest takes time in a long doc
        words = self._words
        if len(words) == 1 and self.settled.tail and self._paragraph_stays(self.settled.rest_of(self.settled.text.split("\n")), self.last):
            return None  # all that is new joins the list below
        lines = self.plain_text.split("\n")
        changed = range(len(words)) if self._replaced_lines is None else self._replaced_lines
        replaced, unfenced = [words[n] for n in changed], [words[n] for n in changed if not self._stays_in_fence(n, lines)]
        if not unfenced:
            return None
        is_whole_start = 0 not in changed or first.at_start or (first.at_text_end and not words[0].text)
        is_whole_end = len(words) - 1 not in changed or last.at_text_end or (last.at_start and not words[-1].text)
        # The paragraphs whose font new lines take: see build_requests.
        landings = replaced if len(lines) == len(words) else words[-1:] if len(lines) == 1 else [words[0], words[-1]]
        in_code = [w for w in landings if w in unfenced and self._is_code(w)]
        if not (is_whole_start and is_whole_end and in_code):
            return None
        items, headings = self.list_lines | self.numbers.items | self.numbers.new_lists, set(self.headings)
        if len(lines) == len(words):
            were_code = {n for n in changed if self._is_code(words[n])}  # ordinary text says nothing about the code beside it
            items, headings, replaced = items & were_code, headings & were_code, [words[n] for n in sorted(were_code)]
        places = [self._place_at(w.start_index) for w in replaced if w.text]
        is_new_kind = (items and not any(p.bulleted for p in places)) or (headings and not any(p.in_heading for p in places))
        if is_new_kind:
            return "dropped"
        return "kept" if len(lines) != len(words) and landings[-1] in in_code and not self._is_all_fenced() else None

    def _is_all_fenced(self) -> bool:
        """Whether each line of the new text that has words is in or on a code fence."""
        lines = self.plain_text.split("\n")
        fences = self._fences(lines)
        return all(fences[n] or fences[n + 1] or not line.strip() for n, line in enumerate(lines))

    @functools.cached_property
    def _words(self) -> list[TextRange]:
        """The words that go in each paragraph."""
        return split_at_line_breaks(self.raw, self.target, tab_id=self.tab_id, tab_id_only=self.tab_id_only)

    @functools.cached_property
    def _replaced_lines(self) -> Collection[int] | None:
        """With as many new lines as paragraphs, and more than one: the numbers of those that aren't the same as before."""
        lines = _normalize_docs_text(self.text, keeps_line_marks=True).split("\n")
        return self._lines_that_change(self._words, lines, self._fences(lines)).keys() if 1 < len(lines) == len(self._words) else None

    def _stays_in_fence(self, n: int, lines: list[str]) -> bool:
        """Whether paragraph n of the old text is in or on a code fence that stays. One that starts in the old text goes with it."""
        if len(lines) == len(self._words):
            return bool(self._place_at(self._words[n].start_index).fence and self._fences(lines)[n])
        fence = self.first.fence
        for words in self._words[:n]:
            fence = fence and fence_after(words.text, fence)
        return bool(fence)

    def _paragraph_stays(self, text: str, place: ParagraphPlace) -> bool:
        """Whether this new text, without the lines that join the list below, leaves the one paragraph that it replaces as it is."""
        keeps_link = self.preserve_link or not self.target.link_spans
        return "\n" not in text and _line_stays(self.find, text, text, self.target, place, at_start=self.first.at_start, preserve_link=keeps_link)

    def _is_code(self, words: TextRange) -> bool:
        """Whether these words of one paragraph are code, or an empty paragraph has the look of code."""
        if not words.text:
            place = self._place_at(words.start_index)
            return place.at_start and place.at_text_end and self._lands_in_code(words.start_index, words.end_index)
        body = _tab_body(self.raw, self.tab_id, self.tab_id_only)
        is_term = self.names is not None and self.names.takes_green(text_around(body, words.start_index, words.end_index))  # it has the font of code
        return has_code_font(body, words) and not is_term

    @property
    def font_to_tell(self) -> CodeFontVerdict | None:
        """What to tell the caller about the font. With a verdict, only if the text lands in code."""
        if self.verdict:
            return self.verdict if self._lands_in_code(self.target.start_index, self.target.end_index) else None
        if self.narrowed and not self.narrowed.find:  # new lines go in beside a line that stays, and take its font
            at, new = self.narrowed.target.end_index, self.narrowed
            takes_code = any(self._is_code(words) for words in self._words if at in (words.start_index, words.end_index))
            is_known = new.first.in_code_block or new._is_all_fenced()
            if not takes_code or is_known:
                return None
            lines = new.plain_text.split("\n")
            lines = {n: line for n, line in enumerate(lines) if new.settled.head <= n < len(lines) - new.settled.tail}  # the others take the font of a list
            headings = "\n".join(line for n, line in lines.items() if n in new.headings)
            if new.first.in_heading:  # a line that isn't a heading too gets another style, which clears the font
                return CodeFontVerdict("kept", headings) if headings.strip() else None
            verdict = CodeFontVerdict("dropped", headings) if headings else CodeFontVerdict("kept", "\n".join(lines.values()))
            return verdict if verdict.new_text.strip() else None
        if self.narrowed:
            return self.narrowed.font_to_tell
        if not self.code_font:
            return None
        new = self._replaced_lines
        text = "\n".join(line for n, line in enumerate(self.plain_text.split("\n")) if new is None or n in new)
        return CodeFontVerdict(self.code_font, text)

    @property
    def restyles_last_paragraph(self) -> bool:
        """Whether the last line becomes normal text, off its list.

        With - or # in the text, a line without one is a paragraph of its own, not the next item. But where the old text goes from one kind of
        paragraph, list or level to another, the last line keeps what the last paragraph has.
        """
        first, last = self.first, self.last
        old, new = self.target.text.split("\n"), self.plain_text.split("\n")
        last_line = len(new) - 1
        if len(old) in (1, len(new)) or not last_line or not (old[-1] or new[-1]):
            return False
        is_alike = (first.named_style, first.list_level) == (last.named_style, last.list_level) and not last.in_heading
        return last.bulleted and last.at_text_end and is_alike and self.is_marked and last_line not in self.marked_lines

    def build_requests(self, write_mode: WriteMode, new_last: ParagraphPlace | None = None, *, leaves_list: bool = False) -> list[dict[str, Any]]:
        """The requests, in an order that keeps every index right. None if nothing changes.

        Each paragraph that stays keeps its line break, and with it its style, its list and its level:

        - As many new lines as paragraphs: each line takes the place of the words of its paragraph, and one that is the same isn't touched.
        - Another number, but more than one of each: the first and the last line do that in the first and the last paragraph, and the old
          paragraphs between are deleted. New lines between that continue the first one's list go in below its words, and so do the first
          numbered ones that join it. Any others go in as whole lines above the last one, because their style is then part of the same suggestion.
        - Numbered lines at the end that join the list below go in at the start of its item.
        - One new line for several paragraphs takes the place of the last one's words, and the others are deleted with their line breaks.

        ``new_last`` is the end of the target if an earlier change of the same write gives the last paragraph another kind.
        ``leaves_list``: see ``build_replace_requests``.
        """
        if self.is_same:
            return []
        if self.narrowed:
            return self.links_off() + self.narrowed.build_requests(write_mode, leaves_list=leaves_list)
        if not self.find:  # only new lines, beside one that stays
            return build_insertion(
                self.raw,
                self.settled,
                self.target,
                write_mode=write_mode,
                find_names_at=self.names_for_new_lines,
                tab_id=self.tab_id,
                tab_id_only=self.tab_id_only,
            )
        old_lines, new_lines = self.target.text.split("\n"), _normalize_docs_text(self.text, keeps_line_marks=True).split("\n")
        if len(old_lines) == 1 or len(new_lines) == 1:
            only_link = _changes_only_link(self.find, self.typed_text, preserve_link=self.preserve_link)
            place = replace(new_last or self.last, fence=self.first.fence)
            text = self.settled.rest_of(new_lines)
            at_item_below = self._requests_at_item_below(new_lines, write_mode)
            if at_item_below and self._paragraph_stays(text, place):
                return at_item_below
            return at_item_below + self._replace_in_paragraph(
                self.target, text, place, write_mode, only_link=only_link, leaves_list=leaves_list, keeps_styles=len(old_lines) == 1
            )
        _validate_not_protected_boundary(self.target, operation="replace")
        words, fences = self._words_and_fences(new_lines, write_mode)
        if len(old_lines) == len(new_lines):
            requests: list[dict[str, Any]] = []
            found, typed = self.find.split("\n"), _normalize_docs_text(self.typed_text, keeps_line_marks=True).split("\n")
            for n, place in reversed(self._lines_that_change(words, new_lines, fences).items()):
                only_link = _changes_only_link(found[n], typed[n], preserve_link=self.preserve_link)
                requests += self._replace_in_paragraph(
                    words[n], new_lines[n], place, write_mode, only_link=only_link, keeps_styles=True, makes_numbered_lists=False
                )
            return requests + self._numbered_list_requests(requests, [w.end_index for w in words], write_mode)

        # A link of old words that are only part of target isn't kept.
        joining = self._lines_below_first
        between, below = new_lines[1:-1], new_lines[-1]
        continues_list = bool(between) and self._continues_list
        if continues_list:
            above, last = "\n".join([new_lines[0], *between]), replace(self.last, fence=fences[-2])
        else:
            # The lines between are whole lines above the last paragraph, as if that started its list, so they aren't items of it.
            above, between = "\n".join(new_lines[: 1 + joining]), between[joining:]
            below = "\n".join([*between, below])
            last = replace(new_last or self.last, fence=fences[1 + joining])
            last = replace(last, at_start=True, starts_list=last.bulleted) if between else last
        requests = self._replace_in_paragraph(
            words[-1], below, last, write_mode, preserve_link=False, is_above=bool(between) and not continues_list, makes_numbered_lists=False
        )
        together = len(requests)
        if self.restyles_last_paragraph:
            # Between the new text and the deletion of the old words, where the paragraph's index is the same in an edit and a suggestion.
            start = words[-1].end_index + utf16_len("".join(f"{line}\n" for line in self.plain_text.split("\n")[1 + joining : -1]))
            kind_requests = build_paragraph_kind_requests(self.last, "normal_text", start=start, tab_id=self.target.tab_id)
            at = len(requests) - bool(words[-1].text)
            requests = [*requests[:at], *kind_requests, *requests[at:]]
        if len(words) > 2:
            requests.append({"deleteContentRange": {"range": _api_range(words[1].start_index, words[-1].start_index, self.target.tab_id)}})
        # The text goes into the first paragraph, also if that is empty, and never above it.
        first = replace(self._place_at(words[0].end_index), fence=self.first.fence, at_start=False)
        requests += self._replace_in_paragraph(
            words[0], above, first, write_mode, preserve_link=False, continues_list=continues_list, makes_numbered_lists=False
        )
        return requests + self._numbered_list_requests(requests, [words[0].end_index], write_mode, first_together=1 + joining, together=together)

    def links_off(self) -> list[dict[str, Any]]:
        """The requests that take the links off the lines that ``narrowed`` leaves out, if links aren't to stay. One typed as [[TITLE]] is meant to.

        Google takes off only a link that the range starts in, so each link gets a request of its own.
        """
        links = [(words.start_index + start, words.start_index + end) for words, start, end in self._links_to_take_off]
        return [build_link_request(_api_range(start, end, self.target.tab_id), None) for start, end in links]

    @property
    def lines_unlinked(self) -> list[tuple[int, int]]:
        """Where the lines of links_off stand in the doc."""
        return [(words.start_index, words.end_index) for words, *_ in self._links_to_take_off]

    @functools.cached_property
    def _links_to_take_off(self) -> list[tuple[TextRange, int, int]]:
        """For links_off: the words of the line, and where the link starts and ends in them."""
        if self.preserve_link or not self.narrowed:
            return []
        changed = self.narrowed.target
        return [
            (words, start, end)
            for words, typed in zip(self._words, self.find.split("\n"), strict=True)
            if not changed.start_index <= words.start_index < changed.end_index
            for start, end, _ in words.link_spans
            if f"[[{words.text.encode('utf-16-le')[2 * start : 2 * end].decode('utf-16-le')}]]" not in typed
        ]

    def items_gone(self, items: Iterable[ListItem]) -> list[ListItem]:
        """The items that a direct edit takes off their list: their paragraphs go, or become another kind."""
        if self.narrowed:
            return self.narrowed.items_gone(items) if self.narrowed.find else []
        items = list(items)
        if self.target.text.startswith("\n") and not self.plain_text and not self.first.at_start:  # the line above stays, with its kind
            return [item for item in items if self.target.start_index < item.start <= self.target.end_index]
        old_lines, new_lines = self.target.text.count("\n") + 1, self.plain_text.count("\n") + 1
        gone = items_taken(items, self.target.start_index, self.target.end_index, old_lines=old_lines, new_lines=new_lines)
        kinds = self.list_lines | self.headings.keys()
        if self.restyles_last_paragraph:
            kinds |= {new_lines - 1}
        if not kinds:
            changed = set()
        elif old_lines == new_lines:
            words = split_at_line_breaks(self.raw, self.target, tab_id=self.tab_id, tab_id_only=self.tab_id_only)
            changed = {words[n].start_index if n else self.first.paragraph_start for n in kinds}
        else:
            changed = {self.first.paragraph_start} if 0 in kinds else set()  # of one paragraph, the first new line stays what it was
            changed |= {self.last.paragraph_start} if old_lines > 1 and new_lines - 1 in kinds else set()
        return [*gone, *(item for item in items if item.start in changed and item not in gone)]

    def number_warnings(self, write_mode: WriteMode) -> list[str]:
        if self.narrowed:
            return self.narrowed.number_warnings(write_mode)
        items = list_items(self.raw, tab_id=self.tab_id, tab_id_only=self.tab_id_only) if self.settled.counted and write_mode == "EDIT" else []
        return self.settled.warnings(gone=self.items_gone(items))

    @property
    def _continues_list(self) -> bool:
        """Whether new lines between the first and the last are more items of the list that both are in."""
        return self.first.bulleted and self.last.bulleted and not self.is_marked

    @property
    def _lines_below_first(self) -> int:
        """How many of the lines between the first and the last are numbered ones that go in below the first paragraph, to join its list."""
        return count_lines_joining_above(_normalize_docs_text(self.text, keeps_line_marks=True).split("\n")[1:-1])

    def _requests_at_item_below(self, new_lines: list[str], write_mode: WriteMode) -> list[dict[str, Any]]:
        below = self.settled.below
        if not self.settled.tail or not below:
            return []
        return build_insertion(
            self.raw,
            SettledText("\n".join(new_lines[-self.settled.tail :]), below=below, tail=self.settled.tail),
            TextRange(self.target.end_index, self.target.end_index, tab_id=self.target.tab_id),
            write_mode=write_mode,
            find_names_at=lambda index: self._find_names_at(index, index, None),
            tab_id=self.tab_id,
            tab_id_only=self.tab_id_only,
        )

    def _numbered_list_requests(
        self, requests: list[dict[str, Any]], line_ends: Sequence[int], write_mode: WriteMode, *, first_together: int | None = None, together: int = 0
    ) -> list[dict[str, Any]]:
        """The requests that make each new numbered list, after requests, which put its lines into different paragraphs one by one.

        line_ends has the index of the old line break that ends each new line. The lines from first_together on go in at one index
        instead, with that many of the first requests (``together``).
        """
        if not self.numbers.new_lists:
            return []
        first_at = requests[0]["insertText"]["location"]["index"] if together and "insertText" in requests[0] else 0
        # Of the requests that put those lines in, only the deletion of old words in front of them moves them.
        deletions = [r for r in requests[:together] if r.get("deleteContentRange", {"range": {"startIndex": first_at}})["range"]["startIndex"] < first_at]
        later = [*deletions, *requests[together:]]
        starts = [0, *itertools.accumulate(utf16_len(line) + 1 for line in self.plain_text.split("\n")[first_together:])]

        def place_of(line: int) -> int:
            if first_together is None or line < first_together:
                return _index_after(requests, line_ends[line], write_mode)
            return _index_after(later, first_at + starts[line - first_together], write_mode)

        return [_numbered_list_request(place_of(a), place_of(b) + 1, self.target.tab_id) for a, b in self.numbers.runs()]

    def text_in_doc(self, write_mode: WriteMode) -> str:
        """The new text as the doc holds it after the requests. A line that isn't touched keeps the old words, also a short link typed as text."""
        lines = _normalize_docs_text(self.text, keeps_line_marks=True).split("\n")
        if self.is_same:
            return self.target.text
        if len(lines) == 1 or len(lines) != self.target.text.count("\n") + 1:
            return self.plain_text
        words, fences = self._words_and_fences(lines, write_mode)
        changed = self._lines_that_change(words, lines, fences)
        return "\n".join(line if n in changed else words[n].text for n, line in enumerate(self.plain_text.split("\n")))

    def _words_and_fences(self, lines: list[str], write_mode: WriteMode) -> tuple[list[TextRange], list[str | None]]:
        """The old words in each paragraph, and the code fence that is open at each new line and behind the last one."""
        words = split_at_line_breaks(self.raw, self.target, tab_id=self.tab_id, tab_id_only=self.tab_id_only, skip_suggested_insertions=write_mode == "EDIT")
        return words, self._fences(lines)

    def _fences(self, lines: list[str]) -> list[str | None]:
        fences = [self.first.fence]
        for line in lines:
            fences.append(fence_after(line, fences[-1]))
        return fences

    def _lines_that_change(self, words: list[TextRange], lines: list[str], fences: list[str | None]) -> dict[int, ParagraphPlace]:
        """With as many new lines as paragraphs: the number and the place of each line that isn't the same as before."""
        changed: dict[int, ParagraphPlace] = {}
        found, typed = self.find.split("\n"), _normalize_docs_text(self.typed_text, keeps_line_marks=True).split("\n")
        for n, line in enumerate(lines):
            place = replace(self._place_at(words[n].end_index), fence=fences[n])
            preserve_link = self.preserve_link or not words[n].link_spans
            if not _line_stays(found[n], typed[n], line, words[n], place, at_start=n > 0 or self.first.at_start, preserve_link=preserve_link):
                changed[n] = place
        return changed

    def _place_at(self, index: int) -> ParagraphPlace:
        return paragraph_at(self.raw, index, tab_id=self.tab_id, tab_id_only=self.tab_id_only)

    def _replace_in_paragraph(
        self,
        words: TextRange,
        text: str,
        place: ParagraphPlace,
        write_mode: WriteMode,
        *,
        only_link: bool = False,
        preserve_link: bool | None = None,
        leaves_list: bool = False,
        is_above: bool = False,
        continues_list: bool = False,
        keeps_styles: bool = False,
        makes_numbered_lists: bool = True,
    ) -> list[dict[str, Any]]:
        """The requests that put ``text`` in the place of ``words``.

        With ``only_link`` they are the same words, whose link is taken off, so no name in them becomes one. With ``is_above``, all lines but
        the last are whole lines above the paragraph. Without ``keeps_styles``, the text doesn't take over bold or
        italic that only some of the old words have.
        """
        body = _tab_body(self.raw, self.tab_id, self.tab_id_only)
        # The one that the text goes in. To split the target takes time in a long doc.
        paragraph = self._words[-1] if words is self.target and "\n" in words.text else words
        code_look = code_look_at(body, words.end_index - bool(paragraph.text))
        code_look = code_look if code_look and self._is_code(paragraph) else None
        return build_replace_requests(
            words,
            text,
            write_mode=write_mode,
            preserve_link=self.preserve_link if preserve_link is None else preserve_link,
            at_paragraph_start=(self.first if words.start_index == self.target.start_index else self._place_at(words.start_index)).at_start,
            at_paragraph_end=place.at_text_end and not is_above,
            place=place,
            find_names=self._find_names_at(words.start_index, words.end_index, place.fence, only_link=only_link),
            leaves_list=leaves_list,
            continues_list=continues_list,
            clears_styles=() if keeps_styles else styles_not_to_take(body, self.target, words.end_index),
            makes_numbered_lists=makes_numbered_lists,
            code_look=code_look,
        )["requests"]

    def names_for_new_lines(self, index: int) -> NameFinder:
        """Finds the names in lines that go in there beside a line that stays, in the code fence that is open there."""
        return self._find_names_at(index, index, self._place_at(index).fence)

    def _find_names_at(self, start: int, end: int, fence: str | None, *, only_link: bool = False) -> NameFinder:
        if not self.names:
            return find_no_names
        around = self._around(start, end, fence)
        return self.names.without_links_at(around) if only_link else self.names.at(around)

    def _around(self, start: int, end: int, fence: str | None) -> TextAround:
        """What new text for that range lands in. Text that drops the font of code there counts as ordinary text."""
        fence = self.verdict.fence if self.verdict else fence  # the other changes can add or take away the lines of one
        around = replace(text_around(_tab_body(self.raw, self.tab_id, self.tab_id_only), start, end), fence=fence)
        return self.names.without_code_font(around) if self.names and self.code_font == "dropped" else around

    def _lands_in_code(self, start: int, end: int) -> bool:
        return self.names is not None and self.names.takes_code_font(text_around(_tab_body(self.raw, self.tab_id, self.tab_id_only), start, end))


def _changes_only_link(find: str, typed: str, *, preserve_link: bool) -> bool:
    """Whether the new text is the text to find: that is how the link is taken off words."""
    return typed == find or (not preserve_link and typed == short_links_as_words(find))


def _links_as_read(text: str, spans: Iterable[tuple[int, int, str | None]]) -> list[tuple[int, int, str | None]]:
    """The links of ``text`` as a read shows them: one for parts that touch and have one address, and without the spaces at its ends."""
    joined: list[tuple[int, int, str | None]] = []
    for start, end, url in spans:
        address = encode_markdown_url(url) if url else None
        if joined and joined[-1][1:] == (start, address):
            start = joined.pop()[0]
        joined.append((start, end, address))
    units = text.encode("utf-16-le")
    found = []
    for start, end, address in joined:
        label = units[2 * start : 2 * end].decode("utf-16-le")
        if label.strip():
            found.append((start + utf16_len(label) - utf16_len(label.lstrip()), end - utf16_len(label) + utf16_len(label.rstrip()), address))
    return found


def _line_stays(find: str, typed: str, line: str, words: TextRange, place: ParagraphPlace, *, at_start: bool, preserve_link: bool) -> bool:
    """Whether the new ``line``, ``typed`` with its short links written out, leaves the paragraph whose ``words`` it replaces as it is."""
    if replace_changes_nothing(find, typed, words, at_paragraph_start=at_start, preserve_link=preserve_link, place=place):
        return True
    plain, links, list_lines, headings, numbers = parse_new_text(line, place, at_start=at_start)
    if numbers.new_lists or numbers.off_list:
        return False
    kind = "bullet" if list_lines else f"h{headings[0]}" if headings else place.kind
    typed_links = _links_as_read(plain, [(link.utf16_start, link.utf16_end, link.url) for link in links])
    same_links = typed_links == _links_as_read(words.text, words.link_spans) or (preserve_link and not links)
    return plain == words.text and same_links and kind == place.kind


@dataclass(frozen=True)
class _ChangedPart:
    """The part of a replacement that isn't the same whole lines at the start or the end of both texts."""

    offset: int  # in the old text as the doc has it, without typed marks such as "2. "
    length: int
    find: str
    text: str


def _same_lines(old: list[str], new: list[str]) -> int:
    """How many lines are the same at the start of both."""
    return len(list(itertools.takewhile(lambda pair: pair[0] == pair[1], zip(old, new, strict=False))))


def _part_that_changes(find: str, text: str, in_doc: str) -> _ChangedPart | None:
    """With another number of lines: what to replace so that the same lines at the start and the end stay untouched. None if there are none."""
    old, new = (words.replace("\r\n", "\n").replace("\r", "\n").split("\n") for words in (find, text))
    above = _same_lines(old, new)
    below = _same_lines(old[above:][::-1], new[above:][::-1])
    if len(old) == len(new) or not above + below:
        return None
    lines, old, new = in_doc.split("\n"), old[above : len(old) - below], new[above : len(new) - below]
    start, length = sum(len(line) + 1 for line in lines[:above]), sum(len(line) + 1 for line in lines[above : len(lines) - below])
    if old and new:
        return _ChangedPart(start, length - 1, "\n".join(old), "\n".join(new))
    if above and (new or not below):  # at the end of the last line that stays
        return _ChangedPart(start - 1, length, "".join(f"\n{line}" for line in old), "".join(f"\n{line}" for line in new))
    return _ChangedPart(start, length, "".join(f"{line}\n" for line in old), "".join(f"{line}\n" for line in new))


_HEADING_MARKS_RE = re.compile(r"^(#{1,6})(?:\s+|$)")


def _settle_heading_marks(find: str, text: str, in_doc: str) -> tuple[str, str]:
    """Both texts without the # marks of the headings that ``find`` found by them, so that these marks never go in as typed.

    ``in_doc`` is the doc's text for ``find``. A new line that takes the place of a heading gets one of HEADING_LEVEL_MARKS if it has another number of
    # than the heading, and keeps the heading's style otherwise.
    """
    old, new = (words.replace("\r\n", "\n").replace("\r", "\n").split("\n") for words in (find, text))
    marks = {n: found[1] for n, line in enumerate(old) if (found := _HEADING_MARKS_RE.match(line)) and is_found_by_mark(line, in_doc.split("\n")[n])}
    if not marks:
        return find, text
    new_line_of = {n: n for n in marks}  # by the old line whose place it takes
    is_joined = False
    if len(old) != len(new):
        above = _same_lines(old, new)
        below = _same_lines(old[above:][::-1], new[above:][::-1])
        new_line_of = {**{n: n for n in range(above)}, **{len(old) - n: len(new) - n for n in range(1, below + 1)}}
        old_part, new_part = range(above, len(old) - below), range(above, len(new) - below)
        if old_part and new_part:  # Replacement.build_requests puts the first and the last new line in the place of the first and the last old one
            new_line_of |= {old_part[-1]: new_part[-1], old_part[0]: new_part[0]}
            is_joined = len(new_part) == 1 < len(old_part) and old_part[0] in marks
        if is_joined:  # one line in the last paragraph, in place of a heading above that: it always needs the heading's level
            del new_line_of[old_part[-1]]
    for n, mark in marks.items():
        old[n] = _HEADING_MARKS_RE.sub("", old[n])
        if n not in new_line_of:
            continue
        line = new[new_line_of[n]]
        found = _HEADING_MARKS_RE.match(line)
        level, words = (found[1], line[found.end() :]) if found else (mark, line)
        gets_level = level != mark or is_joined and n == old_part[0] and bool(words) and not words.startswith(LIST_MARKER)
        new[new_line_of[n]] = HEADING_LEVEL_MARKS[len(level) - 1] * gets_level + words
    return "\n".join(old), "\n".join(new)


def plan_replacement(
    raw: dict[str, Any],
    target: TextRange,
    *,
    find: str,
    text: str,
    preserve_link: bool = True,
    names: DocNameLinker | None = None,
    tab_id: str | None = None,
    tab_id_only: bool = False,
    without_items: Collection[int] = (),
    verdict: CodeFontVerdict | None = None,
    is_inner: bool = False,
) -> Replacement:
    """Plan to replace ``find``, matched at ``target``, with ``text``. ``names`` finds the names of NN docs to link. ``without_items``: see ``settle_insertion``.

    With another number of lines, the whole lines that are the same at the start and at the end of both texts are left out of the change, so that they
    keep their comments and links: see ``Replacement.narrowed``.
    """
    first, last = (paragraph_at(raw, index, tab_id=tab_id, tab_id_only=tab_id_only) for index in (target.start_index, target.end_index))
    place = replace(last, fence=first.fence)
    if is_found_by_mark(find, target.text):
        first = replace(first, at_start=True)  # also behind words of the item that are pending deletion
    if not is_inner:
        find, text = _settle_heading_marks(find, text.translate(dict.fromkeys(map(ord, HEADING_LEVEL_MARKS))), target.text)
    found, find = find, settle_replacement(raw, target, find, find, tab_id=tab_id, tab_id_only=tab_id_only).text
    options = {"tab_id": tab_id, "tab_id_only": tab_id_only, "without_items": without_items}
    if not found and names:
        text = names.write_out_short_links(text, around=text_around(_tab_body(raw, tab_id, tab_id_only), target.end_index, target.end_index))
    typed, settled = text, settle_replacement(raw, target, found, text, **options) if found else settle_insertion(raw, target.end_index, text, **options)
    text = settled.text
    is_same = replace_changes_nothing(find, text, target, at_paragraph_start=first.at_start, preserve_link=preserve_link, place=place)
    plain_text, _, list_lines, headings, numbers = parse_new_text(text, place, at_start=first.at_start)
    planned = Replacement(
        raw=raw,
        target=target,
        find=find,
        typed_text=text,
        text=text,
        is_same=is_same,
        preserve_link=preserve_link,
        names=names,
        tab_id=tab_id,
        tab_id_only=tab_id_only,
        first=first,
        last=last,
        place=place,
        plain_text=plain_text,
        list_lines=list_lines,
        headings=headings,
        numbers=numbers,
        settled=settled,
        verdict=verdict,
        new_lines="" if found else typed,
    )
    changed = None if is_same or is_inner or target.ends_on_protected_boundary else _part_that_changes(found, typed, target.text)
    if changed:
        inner = part_of_target(raw, target, changed.offset, changed.length, tab_id=tab_id, tab_id_only=tab_id_only)
        narrowed = plan_replacement(
            raw,
            inner,
            find=changed.find,
            text=changed.text,
            preserve_link=False,  # beside a line that stays, no old link goes on
            names=names,
            tab_id=tab_id,
            tab_id_only=tab_id_only,
            without_items=without_items,
            verdict=verdict,
            is_inner=True,
        )
        return replace(planned, narrowed=narrowed, narrowed_offset=changed.offset)
    if not names or is_same:
        return planned
    around = planned._around(target.start_index, target.end_index, first.fence)
    written = names.write_out_short_links(text, replaced=target.text, around=around)
    return replace(planned, text=written, plain_text=parse_new_text(written, place, at_start=first.at_start).plain) if written != text else planned


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
