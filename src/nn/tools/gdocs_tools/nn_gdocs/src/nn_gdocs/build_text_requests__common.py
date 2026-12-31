"""Build the Docs API requests that write text, and give it its links, fonts, lists and kinds of paragraph."""

from __future__ import annotations

import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from nn_gdocs.doc_body_elements__common import TextRange, select_tab, utf16_len
from nn_gdocs.doc_name_links import InlineLinkSpan, NamesFound
from nn_gdocs.doc_paragraph_place__common import ParagraphPlace, paragraph_at
from nn_gdocs.doc_text_styles__common import GREEN_TERM_STYLE
from nn_gdocs.numbered_lines import NO_NUMBER_MARKS, NumberMarks
from nn_gdocs.parse_new_text__common import _PLAIN_PLACE, _goes_above
from nn_gdocs.write_mode__common import WriteMode

# The user's list style: real bullets with half a line (6 pt) below each item.
LIST_BULLET_PRESET = "BULLET_DISC_CIRCLE_SQUARE"
LIST_NUMBER_PRESET = "NUMBERED_DECIMAL_ALPHA_ROMAN"
_DISC_GLYPH = "\u25cf"
_ORDERED_GLYPH_TYPES = frozenset({"DECIMAL", "ZERO_DECIMAL", "UPPER_ALPHA", "ALPHA", "UPPER_ROMAN", "ROMAN"})
LIST_ITEM_SPACE_BELOW_PT = 6
PARAGRAPH_KINDS = ("h1", "h2", "h3", "h4", "h5", "h6", "bullet", "normal_text")


def _validate_not_protected_boundary(target: TextRange, *, operation: str) -> None:
    if target.ends_on_protected_boundary or (target.segment_end_index is not None and target.end_index >= target.segment_end_index):
        raise ValueError(
            f"Cannot {operation} text ending on a protected structural newline (body end, "
            f"table-cell terminator, or newline immediately before a table; endIndex={target.end_index}). "
            "Trim the trailing newline from your match text."
        )


def build_list_paragraph_requests(
    *,
    base_index: int,
    plain_text: str,
    list_lines: frozenset[int],
    last_line_ends_paragraph: bool,
    clear_inherited_bullets: bool = False,
    ends_list: bool = False,
    continues_list: bool = False,
    headings: Mapping[int, int] | None = None,
    numbers: NumberMarks = NO_NUMBER_MARKS,
    makes_numbered_lists: bool = True,
    ends_pending_kind: bool = False,
    place: ParagraphPlace = _PLAIN_PLACE,
    tab_id: str | None = None,
) -> list[dict[str, Any]]:
    """Paragraph requests that give each line of text just inserted at ``base_index``, which is ``place``, the style it should have.

    Every line first takes the style and bullet of the paragraph it went into. Then:

    - A line in ``list_lines`` becomes a list item with ``spaceBelow`` 6 pt, and one in ``headings`` a heading without a bullet. Beside a
      nested item, a new list item is at the top level; only a line in place of a nested bullet's own text keeps that level.
    - ``numbers`` has the numbered lines. Those that are items of a list which is there already keep what they took on. Those of a new list
      get it with one request for all of them, or with none if not ``makes_numbered_lists``: then the caller makes it, once every line is there.
    - Whole lines inserted right above a heading, or above the first item of a list, leave that paragraph as it is.
    - Otherwise the first line, and a last line that shares its paragraph with old text (``last_line_ends_paragraph`` is false), stay as they are.
    - Every other line is normal text, unless the text went into plain list items and has no marked line: then it continues the
      list, which is the only way to add to a numbered one. ``clear_inherited_bullets`` ends the list instead, and so does ``ends_list``,
      which also leaves a list item as it is when whole lines are inserted right above it. (An append into an empty last item fills that item.)
      With ``ends_pending_kind``, the last line doesn't take on the kind that a pending suggestion gives the paragraph.
      With ``continues_list``, lines below a list item that is also a heading are items of its list too, without the heading.

    ``parse_new_text`` never marks a first line that lands mid-paragraph. The requests never shift indices, so they can sit
    anywhere after the ``insertText``.
    """
    headings = headings or {}
    lines = plain_text.split("\n")
    last = len(lines) - 1
    ends_list = ends_list and place.bulleted
    if last and not lines[last] and place.bulleted and place.at_start and not clear_inherited_bullets:
        last_line_ends_paragraph = False  # whole lines above an empty list item, which stays as it is
    old_line = last if place.at_start and not last_line_ends_paragraph else 0  # the line in place of the old paragraph's words, or in front of them
    goes_above = _goes_above(lines, place, last_line_ends_paragraph=last_line_ends_paragraph, ends_list=ends_list)
    if not (
        list_lines
        or headings
        or numbers.lines
        or numbers.is_rest
        or clear_inherited_bullets
        or ends_list
        or ends_pending_kind
        or place.in_heading
        or goes_above
    ):
        return []
    keeps_last_line = goes_above or not last_line_ends_paragraph
    is_above_words = bool(last and place.at_start and not last_line_ends_paragraph)  # so the first line is a paragraph of its own
    reqs: list[dict[str, Any]] = []
    offset = first_start = base_index
    for n, line in enumerate(lines):
        start, end = offset, offset + utf16_len(line) + 1
        offset = end
        style, bulleted = "NORMAL_TEXT", continues_list
        if n in headings:
            style = f"HEADING_{headings[n]}"
        elif n in list_lines or n in numbers.items:
            bulleted = True
        elif n in numbers.lines:
            bulleted = n in numbers.new_lists
        elif (n == 0 and not goes_above and not is_above_words) or (n == last and keeps_last_line):
            continue
        if n in numbers.items and not place.in_heading:
            continue
        rng = _api_range(start, max(start + 1, end - 1), tab_id)
        # New bullets on a list item would keep its numbers and its level.
        is_rebulleted = n in numbers.new_lists or n in list_lines and (place.numbered or (place.nested and n != old_line))
        starts_list = n in list_lines and (is_rebulleted or (place.below_nested and not place.bulleted))
        leaves_list = not bulleted or is_rebulleted
        # On a bullet, new bullets would only leave an unused list, as a suggestion that nobody sees.
        has_new_bullet = n not in numbers.lines and bulleted and (is_rebulleted or ends_pending_kind or not place.bulleted)
        bullets = _bullet_requests(rng, starts_list=starts_list) if has_new_bullet else []
        is_restyled = ends_pending_kind or (n in headings or place.in_heading) and (n < last or style != place.named_style)
        indents = {} if leaves_list else place.indents if bullets else None
        reqs += _paragraph_requests(
            rng, named_style=style if is_restyled else None, leaves_list=leaves_list, indents=indents, is_item=bulleted, bullets=bullets
        )
        if n in numbers.new_lists:
            first_start = start if n - 1 not in numbers.new_lists else first_start
            if makes_numbered_lists and n + 1 not in numbers.new_lists:
                reqs.append(_numbered_list_request(first_start, rng["endIndex"], tab_id))
    return reqs


def _paragraph_requests(
    rng: dict[str, Any], *, named_style: str | None, leaves_list: bool, indents: dict[str, Any] | None, is_item: bool, bullets: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Give a paragraph a new kind. ``named_style`` is None when it has that style already. ``indents`` are those that it has before it gets
    ``bullets``: none if empty, and those that it has now if None, which works only if no bullet is deleted.

    A paragraph can hold a leftover of a list that the API doesn't show. There, Google makes no bullet, without an error, and answers a suggested one
    with HTTP 500, unless the paragraph's bullet is deleted first. So that goes in front of every new bullet. It also changes the indents.

    As a suggestion, all of this is one suggestion only in this order, and only if a named style is set where it changes. Otherwise Google makes
    two that both set the indent, and the result depends on which one is accepted first.
    """
    requests = _named_style_requests(rng, named_style) if named_style else []
    if leaves_list or bullets:
        requests.append({"deleteParagraphBullets": {"range": rng}})
    spacing = {"spaceBelow": {"magnitude": LIST_ITEM_SPACE_BELOW_PT, "unit": "PT"}} if is_item else {}
    fields = "spaceBelow" if indents is None else "spaceBelow,indentStart,indentFirstLine"  # a deleted bullet leaves its indent behind
    requests.append({"updateParagraphStyle": {"range": rng, "paragraphStyle": {**spacing, **(indents or {})}, "fields": fields}})
    return requests + bullets


def _build_text_requests(
    plain_text: str,
    text_styles: list[dict[str, Any]],
    *,
    base_index: int,
    write_mode: WriteMode,
    place: ParagraphPlace,
    list_lines: frozenset[int],
    headings: Mapping[int, int],
    numbers: NumberMarks,
    tab_id: str | None,
    code_styles: Sequence[dict[str, Any]] = (),
    continues_list: bool = False,
    ends_pending_kind: bool = False,
    **line_options: bool,
) -> list[dict[str, Any]]:
    """Insert text at ``base_index``, which is ``place``, and style it: with ``text_styles`` and as ``build_list_paragraph_requests`` says.

    A named style takes away each look that all words of its paragraph share, such as a font or the green of a term, so text styles come after it.
    Bullets and numbers come after the text styles, because they take their look from the text. But a suggestion gives the paragraph that keeps its old line break, which the last line is in, its style as a suggestion of its own. There, text
    styles come first, or a link loses its blue if that one is accepted first. ``code_styles`` keep the font and color of code, which a named style
    would take away. They come before the links, because a color would also take a link's blue.

    When the text breaks a heading in two, or with ``ends_pending_kind`` a paragraph that a suggestion may make one, the heading's old line break
    ends up behind the last new line, which is another kind. As a suggestion, the text and that line break's new style are then two, and Google drops the style if the text is accepted first. So:

    - Below the whole heading, the new lines go in above the next paragraph instead (``place.below``). Every character is at the same index
      then, and text and style are one suggestion.
    - Where there is no such paragraph, or the text goes into the heading's middle, the style is set before the lines go in: the new line
      breaks take it over, and the one that now ends the heading gets the heading's style back, or the one that a pending suggestion gives it,
      as when an earlier suggested append made a list item of the heading's old line break. A new style also takes away a look that all words
      of the paragraph have, such as bold, so a plain spare character stands behind the heading's words meanwhile.
    """

    def insert_at(index: int, text: str) -> list[dict[str, Any]]:
        return [{"insertText": {"location": {"index": index, **({"tabId": tab_id} if tab_id else {})}, "text": text}}] if text else []

    styles = build_list_paragraph_requests(
        base_index=base_index,
        plain_text=plain_text,
        list_lines=list_lines,
        headings=headings,
        numbers=numbers,
        place=place,
        tab_id=tab_id,
        continues_list=continues_list,
        ends_pending_kind=ends_pending_kind,
        **line_options,
    )
    named = {r["updateParagraphStyle"]["range"]["startIndex"]: r for r in styles if _sets_named_style(r)}
    text_styles = [*code_styles, *text_styles] if named else text_styles

    def without_loss(requests: list[dict[str, Any]], start: int) -> list[dict[str, Any]]:
        """The new kind of the paragraph that starts at ``start`` and keeps its old line break. It has to leave the font of code there."""
        is_restyled = bool(code_styles) and any(r in named.values() for r in requests)
        return _keep_look_of_paragraph(requests, start, tab_id) if is_restyled else requests

    last_line = base_index + utf16_len(plain_text[: plain_text.rfind("\n") + 1])
    if write_mode == "EDIT" or not (place.in_heading or ends_pending_kind) or last_line == base_index or last_line not in named:
        first = [r for at, r in named.items() if write_mode == "EDIT" or at < last_line]
        others = [r for r in styles if r not in first]
        if write_mode == "SUGGEST" and last_line in named:
            start = place.paragraph_start if last_line == base_index else last_line
            of_last = [r for r in others if next(iter(r.values()))["range"]["startIndex"] == last_line]
            others = [*(r for r in others if r not in of_last), *without_loss(of_last, start)]
        return [*insert_at(base_index, plain_text), *first, *text_styles, *others]

    first_line, _, lines = plain_text.partition("\n")
    break_index = base_index + utf16_len(first_line)
    if place.below and not continues_list and not numbers.items:  # items only go on with a list from the item above them
        plain = _text_style_requests(break_index + 1, lines, [(0, utf16_len(lines), {})], "*", tab_id) if lines else []
        new_lines = build_list_paragraph_requests(
            base_index=break_index + 1,
            plain_text=f"{lines}\n",
            list_lines=frozenset(n - 1 for n in list_lines if n),
            headings={n - 1: level for n, level in headings.items() if n},
            numbers=numbers.below_first(),
            makes_numbered_lists=False,
            last_line_ends_paragraph=False,
            place=replace(place.below, starts_list=place.below.bulleted),
            tab_id=tab_id,
        )
        # The first line stays in the heading's own paragraph.
        is_same_style = base_index in named and named[base_index]["updateParagraphStyle"]["paragraphStyle"]["namedStyleType"] == place.named_style
        numbered = [r for r in styles if r.get("createParagraphBullets", {}).get("bulletPreset") == LIST_NUMBER_PRESET]  # each for all lines of a list
        at_first = [r for r in styles if r not in numbered and next(iter(r.values()))["range"]["startIndex"] == base_index]
        own_line = [r for r in at_first if not (is_same_style and r is named[base_index])]
        looks = _without_break(text_styles, base_index, first_line, tab_id)
        text = [*insert_at(base_index, first_line), *insert_at(break_index + 1, f"{lines}\n")]
        new_styles, others = [r for r in new_lines if _sets_named_style(r)], [r for r in new_lines if not _sets_named_style(r)]
        return [*text, *plain, *new_styles, *looks, *others, *without_loss(own_line, place.paragraph_start), *numbered]

    spare = _api_range(break_index, break_index + 1, tab_id)
    last_style = named[last_line]["updateParagraphStyle"]["paragraphStyle"]["namedStyleType"]
    return [
        *insert_at(base_index, first_line),
        *insert_at(break_index, "."),
        {"updateTextStyle": {"range": spare, "textStyle": {}, "fields": "*"}},
        *_named_style_requests(_api_range(break_index + 1, break_index + 2, tab_id), last_style),
        *insert_at(break_index + 1, f"\n{lines}"),
        *([] if base_index in named else _named_style_requests(spare, place.pending_named_style)),
        {"deleteContentRange": {"range": spare}},
        *(r for r in styles if r is not named[last_line]),
        *text_styles,
    ]


def _sets_named_style(request: dict[str, Any]) -> bool:
    return request.get("updateParagraphStyle", {}).get("fields") == "namedStyleType"


def _without_break(requests: Iterable[dict[str, Any]], base_index: int, first_line: str, tab_id: str | None) -> list[dict[str, Any]]:
    """These text styles of new text at ``base_index``, without the line break below its first line, which is old. The lines below have none to clear."""
    break_index = base_index + utf16_len(first_line)
    kept: list[dict[str, Any]] = []
    for request in requests:
        look = request.get("updateTextStyle")
        if not look or look["fields"] == "link" or not look["range"]["startIndex"] <= break_index < look["range"]["endIndex"]:
            kept.append(request)
            continue
        if first_line:
            kept += _text_style_requests(base_index, first_line, [(0, utf16_len(first_line), look["textStyle"])], look["fields"], tab_id)
        if look["textStyle"] and break_index + 1 < look["range"]["endIndex"]:
            kept.append({"updateTextStyle": {**look, "range": _api_range(break_index + 1, look["range"]["endIndex"], tab_id)}})
    return kept


def _named_style_requests(rng: dict[str, Any], named_style: str) -> list[dict[str, Any]]:
    return [{"updateParagraphStyle": {"range": rng, "paragraphStyle": {"namedStyleType": named_style}, "fields": "namedStyleType"}}]


def _keep_look_of_paragraph(requests: list[dict[str, Any]], start: int, tab_id: str | None) -> list[dict[str, Any]]:
    """These requests, which give the paragraph that starts at ``start`` a named style, without the loss of its look.

    With a named style, Google takes away each look that all words of the paragraph share, such as bold, a color or a font, but not a link.
    So a plain spare character stands in front of them meanwhile. Text that is put in where one was deleted gets the look of that one, so
    another spare character, with the look of the words, stands in front and goes last.
    """

    def spare(at: int) -> dict[str, Any]:
        return {"insertText": {"location": {"index": at, **({"tabId": tab_id} if tab_id else {})}, "text": "."}}

    first, plain = _api_range(start, start + 1, tab_id), _api_range(start + 1, start + 2, tab_id)
    behind_spares = [
        {kind: {**body, "range": _api_range(body["range"]["startIndex"] + 2, body["range"]["endIndex"] + 2, tab_id)}}
        for request in requests
        for kind, body in request.items()
    ]
    return [
        spare(start),
        spare(start + 1),
        {"updateTextStyle": {"range": plain, "textStyle": {}, "fields": "*"}},
        *behind_spares,
        {"deleteContentRange": {"range": plain}},
        {"deleteContentRange": {"range": first}},
    ]


def _code_look_requests(base_index: int, plain_text: str, names: NamesFound, look: dict[str, Any] | None, tab_id: str | None) -> list[dict[str, Any]]:
    """Give new text at ``base_index`` the font and color of code, but not where ``names`` clears them."""
    if not look:
        return []
    text = plain_text.rstrip("\n")
    code = names.keeps_font if names.clears_font else [(len(text) - len(text.lstrip("\n")), utf16_len(text))]
    styles = [(start, end, look) for start, end in code if start < end]  # Google refuses the empty range of an empty line
    return _text_style_requests(base_index, plain_text, styles, "foregroundColor,weightedFontFamily", tab_id)


def _bullet_requests(rng: dict[str, Any], *, starts_list: bool) -> list[dict[str, Any]]:
    """Make a paragraph a list item. With ``starts_list`` it is at the top level even right below a nested item.

    Google puts a new bullet into the list just above it if that has the same preset, at the level of the item above. A bullet made with
    another preset first starts a list of its own, at the top level, and keeps that level when it then gets ours.
    """
    presets = ("BULLET_STAR_CIRCLE_SQUARE", LIST_BULLET_PRESET) if starts_list else (LIST_BULLET_PRESET,)
    return [{"createParagraphBullets": {"range": rng, "bulletPreset": preset}} for preset in presets]


def _numbered_list_request(start: int, end: int, tab_id: str | None) -> dict[str, Any]:
    """Make the paragraphs in this range, which are in no list, one new numbered list at the top level."""
    return {"createParagraphBullets": {"range": _api_range(start, end, tab_id), "bulletPreset": LIST_NUMBER_PRESET}}


def build_list_spacing_requests(raw_doc: dict[str, Any], *, tab_id: str | None = None, tab_id_only: bool = False) -> list[dict[str, Any]]:
    """``spaceBelow`` 6 pt requests for every real list item in a tab's body that lacks it."""
    doc_tab, resolved = select_tab(raw_doc, tab_id=tab_id, id_only=tab_id_only)
    reqs: list[dict[str, Any]] = []
    for el in doc_tab.get("body", {}).get("content", []):
        p = el.get("paragraph")
        if not isinstance(p, dict) or not isinstance(p.get("bullet"), dict):
            continue
        current = ((p.get("paragraphStyle") or {}).get("spaceBelow") or {}).get("magnitude")
        if current == LIST_ITEM_SPACE_BELOW_PT:
            continue
        reqs.append(
            {
                "updateParagraphStyle": {
                    "range": _api_range(int(el["startIndex"]), int(el["endIndex"]), resolved),
                    "paragraphStyle": {"spaceBelow": {"magnitude": LIST_ITEM_SPACE_BELOW_PT, "unit": "PT"}},
                    "fields": "spaceBelow",
                }
            }
        )
    return reqs


def build_list_restyle_requests(raw_doc: dict[str, Any], *, tab_id: str | None = None, tab_id_only: bool = False) -> list[dict[str, Any]]:
    """Requests that give every bulleted list in a tab's body the standard disc glyphs.

    Markdown import makes "-" glyph lists; every NN bulleted list should look the same.
    Each run of paragraphs in one list is re-bulleted with ``LIST_BULLET_PRESET``.
    Numbered lists are left alone: re-creating one run by run would restart the
    numbering of a list that continues across plain paragraphs, and could change its
    number format. Its bullets are deleted first:
    ``createParagraphBullets`` over existing bullets keeps their glyphs, and after the
    delete it reads each item's nesting back from the indent the delete leaves. No
    request shifts an index. A list already showing a disc is left alone.
    """
    doc_tab, resolved = select_tab(raw_doc, tab_id=tab_id, id_only=tab_id_only)
    lists_map = doc_tab.get("lists") or {}
    runs: list[tuple[str, list[tuple[int, int]]]] = []  # (list id, [(start, end)] of its paragraphs)
    previous_list: str | None = None
    for el in doc_tab.get("body", {}).get("content", []):
        bullet = (el.get("paragraph") or {}).get("bullet")
        list_id = str(bullet.get("listId") or "") if isinstance(bullet, dict) else None
        if list_id is not None:
            item = (int(el["startIndex"]), int(el["endIndex"]))
            if list_id == previous_list:
                runs[-1][1].append(item)
            else:
                runs.append((list_id, [item]))
        previous_list = list_id
    reqs: list[dict[str, Any]] = []
    for list_id, run in reversed(runs):
        levels = ((lists_map.get(list_id) or {}).get("listProperties") or {}).get("nestingLevels") or [{}]
        level0 = levels[0] if isinstance(levels[0], dict) else {}
        if level0.get("glyphSymbol") == _DISC_GLYPH or str(level0.get("glyphType") or "") in _ORDERED_GLYPH_TYPES:
            continue
        rng = _api_range(run[0][0], run[-1][1] - 1, resolved)
        reqs.append({"deleteParagraphBullets": {"range": rng}})
        reqs.append({"createParagraphBullets": {"range": rng, "bulletPreset": LIST_BULLET_PRESET}})
    return reqs


def _api_range(start_index: int, end_index: int, tab_id: str | None) -> dict[str, Any]:
    rng: dict[str, Any] = {"startIndex": start_index, "endIndex": end_index}
    if tab_id:
        rng["tabId"] = tab_id
    return rng


def _font_requests(base_index: int, plain_text: str, names: NamesFound, tab_id: str | None) -> list[dict[str, Any]]:
    """Clear the font and color of new text at ``base_index`` if ``names`` says so, then make its glossary terms green."""
    cleared: list[tuple[int, int, dict[str, Any]]] = []
    at = 0
    if names.clears_font:
        for start, end in [*names.keeps_font, (utf16_len(plain_text) + 1, 0)]:
            if start - 1 > at:
                cleared.append((at, start - 1, {}))  # without the line break in front of the lines that keep it
            at = end + 1
    styles = [*cleared, *((start, end, GREEN_TERM_STYLE) for start, end in names.green)]
    return _text_style_requests(base_index, plain_text, styles, "foregroundColor,weightedFontFamily", tab_id)


def _text_style_requests(
    base_index: int, plain_text: str, styles: list[tuple[int, int, dict[str, Any]]], fields: str, tab_id: str | None
) -> list[dict[str, Any]]:
    """Set the ``fields`` of each stretch of new text at ``base_index``, given as (start, end, style).

    A text style that reaches a paragraph's end also goes on its line break. There it changes a bullet's look, and on a
    #suggest doc it is a second suggestion. So a spare character stands before the line break until the style is set.
    """
    text = plain_text.encode("utf-16-le")
    requests: list[dict[str, Any]] = []
    for start, end, style in styles:
        rng = _api_range(base_index + start, base_index + end, tab_id)
        request = {"updateTextStyle": {"range": rng, "textStyle": style, "fields": fields}}
        if text[2 * end : 2 * end + 2].decode("utf-16-le", "replace") in ("", "\n"):
            location = {"index": base_index + end, **({"tabId": tab_id} if tab_id else {})}
            spare = _api_range(base_index + end, base_index + end + 1, tab_id)
            requests += [{"insertText": {"location": location, "text": "."}}, request, {"deleteContentRange": {"range": spare}}]
        else:
            requests.append(request)
    return requests


def build_link_request(rng: dict[str, Any], link: dict[str, Any] | None) -> dict[str, Any]:
    """Set the link on a range, or take it off with None."""
    return {"updateTextStyle": {"range": rng, "textStyle": {"link": link} if link else {}, "fields": "link"}}


def _build_inline_link_style_requests(
    *,
    base_index: int,
    plain_text: str,
    inline_links: list[InlineLinkSpan],
    tab_id: str | None,
    uniform_link: dict[str, Any] | None = None,
    uniform_link_url: str | None = None,
    ends_in_link: bool,
    preserve_link: bool,
    is_suggestion: bool = False,
    link_goes_on: bool = False,
    names: NamesFound,
) -> list[dict[str, Any]]:
    """Build ``updateTextStyle`` link requests immediately after ``insertText`` at ``base_index``.

    ``inline_links`` were typed as links; ``names`` holds the names of NN docs and the glossary terms. A typed link takes the place of the old text's
    link, and names don't, unless one name is the whole text.

    Google sets a link on the whole of any link that the range touches, in a suggestion as a second suggestion. So a suggestion that keeps the old link
    leaves it alone where it goes on after the new text (``link_goes_on``), because Google gives it to text put in the middle of a link. At the link's
    end, it first takes off the link that the new text gets when the same write has put other text right behind it. A direct edit just sets the link:
    setting the same one on its other words changes nothing, and other changes of the same write may have taken it off the next character.
    """
    if not plain_text:
        return []
    inserted_len = utf16_len(plain_text)
    effective_uniform_link = dict(uniform_link) if uniform_link else ({"url": uniform_link_url} if uniform_link_url else None)
    boundary_has_link = bool(ends_in_link or effective_uniform_link)
    is_one_name = [(link.utf16_start, link.utf16_end) for link in names.links] == [(0, inserted_len)]
    keeps_link = bool(effective_uniform_link and preserve_link and not inline_links and not is_one_name)
    # Fonts come before links, because clearing a color would also take a link's blue.
    reqs = _font_requests(base_index, plain_text, replace(names, links=[], green=[]) if keeps_link else names, tab_id)
    whole = _api_range(base_index, base_index + inserted_len, tab_id)
    if keeps_link:
        if is_suggestion and link_goes_on:
            return reqs
        if is_suggestion:
            reqs.append(build_link_request(whole, None))
        return [*reqs, build_link_request(whole, effective_uniform_link)]
    if boundary_has_link:
        reqs.append(build_link_request(whole, None))
    for span in [*inline_links, *names.links]:
        reqs.append(build_link_request(_api_range(base_index + span.utf16_start, base_index + span.utf16_end, tab_id), {"url": span.url}))
    return reqs


def build_font_clear_requests(
    raw: dict[str, Any], start: int, end: int, *, is_link: bool, after: Sequence[dict[str, Any]], write_mode: WriteMode, tab_id: str | None, tab_id_only: bool
) -> list[dict[str, Any]]:
    """Give words of the doc, in one paragraph, its ordinary font and color once the requests ``after`` have run. A link keeps its color."""
    index = _index_after(after, start, write_mode)
    size = _index_after(after, end - 1, write_mode) + 1 - index
    place = paragraph_at(raw, end, tab_id=tab_id, tab_id_only=tab_id_only)
    text = "x" * size + ("" if place.at_text_end else "x")  # only its length counts, and whether a line break comes behind it
    _, tab = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)
    return _text_style_requests(index, text, [(0, size, {})], "weightedFontFamily" if is_link else "foregroundColor,weightedFontFamily", tab)


def _index_after(requests: Iterable[dict[str, Any]], index: int, write_mode: WriteMode) -> int:
    """Where the character at ``index`` stands after ``requests``. Text whose deletion is only suggested stays, but not text that the requests put in themselves."""
    new: list[tuple[int, int]] = []  # where that text stands
    for request in requests:
        if insert := request.get("insertText"):
            at, size = insert["location"]["index"], utf16_len(insert["text"])
            index += size if at <= index else 0
            new = [(start + size * (at <= start), end + size * (at < end)) for start, end in new]
            new.append((at, at + size))
        elif delete := request.get("deleteContentRange"):
            start, end = delete["range"]["startIndex"], delete["range"]["endIndex"]
            if write_mode == "EDIT" or any(first <= start and end <= last for first, last in new):

                def moved(i: int, start: int = start, end: int = end) -> int:
                    return i - max(0, min(i, end) - start)

                index, new = moved(index), [(moved(first), moved(last)) for first, last in new]
    return index


def build_paragraph_kind_requests(place: ParagraphPlace, kind: str, *, start: int, tab_id: str | None = None) -> list[dict[str, Any]]:
    """Make the paragraph at ``place`` a heading (h1 to h6), a bullet or normal_text, and leave its words alone. Nothing if it is that already.

    The range is only the paragraph's first character, at start, so that the requests can also run after changes to its words.
    """
    if place.kind == kind:
        return []
    new = place_of_kind(place, kind)
    rng = _api_range(start, start + 1, tab_id)
    keeps_bullet = kind == "bullet" and place.bulleted and not place.numbered  # its nesting would go with it
    requests = _paragraph_requests(
        rng,
        named_style=new.named_style if new.named_style != place.named_style else None,
        leaves_list=place.bulleted and not keeps_bullet,  # new bullets on a numbered item would keep its numbers
        indents=None if keeps_bullet else {},
        is_item=kind == "bullet",
        bullets=_bullet_requests(rng, starts_list=place.below_nested) if kind == "bullet" and not keeps_bullet else [],
    )
    return _keep_look_of_paragraph(requests, start, tab_id) if new.named_style != place.named_style else requests


def place_of_kind(place: ParagraphPlace, kind: str) -> ParagraphPlace:
    """The same place once its paragraph has become this kind. A new bullet counts as the first of a list, so that lines put above it aren't items."""
    if place.kind == kind:
        return place
    is_bullet = kind in ("bullet", "number")
    named_style = f"HEADING_{kind[1]}" if kind in PARAGRAPH_KINDS[:6] else "NORMAL_TEXT"
    return replace(
        place,
        named_style=named_style,
        indents={},
        bulleted=is_bullet,
        numbered=kind == "number",
        nested=is_bullet and place.nested and not place.numbered,
        starts_list=is_bullet,
    )


def build_link_requests(
    target: TextRange,
    url: str,
    *,
    write_mode: WriteMode = "EDIT",
    required_revision_id: str | None = None,
) -> dict[str, Any]:
    """Build a batchUpdate payload turning ``target``, and no text beside it, into a clickable hyperlink.

    Google sets a link on the whole of any link that the range touches, so a link that reaches beyond ``target`` is first taken off it.
    """
    write_control: dict[str, Any] = {"writeMode": write_mode}
    if required_revision_id:
        write_control["requiredRevisionId"] = required_revision_id
    rng = target.to_api_range()
    take_off = [build_link_request(rng, None)] if target.link_starts_before or target.link_goes_on else []
    return {"requests": [*take_off, build_link_request(rng, {"url": url})], "writeControl": write_control}


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
