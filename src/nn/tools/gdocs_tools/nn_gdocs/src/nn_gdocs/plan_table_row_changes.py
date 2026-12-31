"""Plan the changes of a doc_change_list that insert or delete a table row or set one of its cells."""

from __future__ import annotations

import bisect
import re
import sys
from collections.abc import Callable
from typing import Any, NamedTuple

from nn_gdocs.build_text_requests__common import _build_inline_link_style_requests
from nn_gdocs.compare_draft_lines__common import _is_row, _row_cells
from nn_gdocs.doc_body_elements__common import TextRange
from nn_gdocs.doc_change_parts__common import _Located, _overlaps, _refuse
from nn_gdocs.doc_chips__common import chips_as_text
from nn_gdocs.doc_name_links import DocNameLinker, NameFinder, find_no_names
from nn_gdocs.doc_paragraph_marks__common import _HEADING_STYLES
from nn_gdocs.doc_paragraph_place__common import TextAround, _paragraph_text, text_around
from nn_gdocs.doc_text_index import _build_char_index_map_with_links, build_char_index_map, short_links_as_words
from nn_gdocs.google_docs_client import threads_of_people_refusals
from nn_gdocs.parse_new_text__common import parse_inline_links
from nn_gdocs.plan_replacement__common import build_replace_requests
from nn_gdocs.render_doc_read__common import IsShortLink, not_in_rendered_cell, render_table_cell


def _cell_text(cell: dict[str, Any], *, is_edit: bool) -> tuple[str, list[int], list[int], list[dict[str, Any] | None]]:
    """The cell's text, and each character's start index, end index and link."""
    text, starts, ends, *_, links = _build_char_index_map_with_links(cell.get("content") or [], skip_suggested_insertions=is_edit)
    return text, starts, ends, links


def _find_names_in_cell(find_names: NameFinder, cell: dict[str, Any]) -> NameFinder:
    """The finder for text whose every line takes the cell's paragraph style, which may be a heading's."""
    is_heading = (cell["content"][0].get("paragraph", {}).get("paragraphStyle") or {}).get("namedStyleType") in _HEADING_STYLES
    return lambda text, links, _in_headings: find_names(text, links, range(text.count("\n") + 1) if is_heading else ())


def _reads_as(typed: str, read: str) -> bool:
    return read.strip() in (typed.strip(), short_links_as_words(typed).strip())


def _which_read_as(typed: str, texts: list[str], with_marks: list[str]) -> list[int]:
    """The numbers of the texts that read as typed; only if there are none, of those that [[WORDS]] in it means as WORDS; and last,
    of those that read so with <chip: WORDS> for each smart chip."""
    as_typed = [n for n, text in enumerate(texts) if text.strip() == typed.strip()]
    return as_typed or next((found for form in (texts, with_marks) if (found := [n for n, text in enumerate(form) if _reads_as(typed, text)])), [])


def _rows_with_key(body: list[dict[str, Any]], key: str, *, is_edit: bool, with_all_pending: bool = False) -> list[tuple[dict[str, Any], int]]:
    """Each table row whose first cell, with its smart chips as words or as read shows them, reads key: its table's element and its number there; 0 is
    a table's first row.

    with_all_pending also reads the text that a pending suggestion inserts or deletes.
    """

    def text(cell: dict[str, Any], *, as_marks: bool) -> str:
        return _build_char_index_map_with_links(
            chips_as_text(cell.get("content") or [], as_marks=as_marks),
            skip_suggested_insertions=is_edit and not with_all_pending,
            skip_suggested_deletions=not with_all_pending,
        )[0]

    rows = [(el, r, row) for el in body for r, row in enumerate((el.get("table") or {}).get("tableRows") or []) if row.get("tableCells")]
    found = _which_read_as(key, *([text(row["tableCells"][0], as_marks=as_marks) for *_, row in rows] for as_marks in (False, True)))
    return [rows[n][:2] for n in found]


class _Reading(NamedTuple):
    """What a cell's text says, however read, a draft or the cells of a result write it."""

    words: str
    links: frozenset[tuple[str, str]]  # the words and the address of each link
    names: frozenset[str]  # what stands in [[ ]], the title of a linked doc
    chips: frozenset[str]  # what a mark <chip: WORDS> gives as words; a file's chip is a link

    def is_of(self, cell: _Reading, is_short_link: IsShortLink) -> bool:
        """Whether this is a way to write the cell. Links must agree: [[TITLE]] stands only for a link to the doc of that title. A chip has no address."""
        addresses = {url for _, url in self.links}
        named = {(words, url) for words, url in cell.links if words in self.names and is_short_link(words, url)}
        return (
            self.words == cell.words
            and addresses <= {url for _, url in cell.links}
            and self.names <= {words for words, _ in named}
            and all(url in addresses or (words, url) in named or words in self.chips for words, url in cell.links)
        )


_NAME_RE = re.compile(r"\[\[([^\[\]\n]+)\]\]")
_CHIP_RE = re.compile(r"<chip: (.*?)>")
_MAIL_LINK_RE = re.compile(r"\[([^\[\]]*)\]\(mailto:[^()\s]*\)")  # a draft shows only its words, so its address isn't compared


def _reading(cell_text: str) -> _Reading:
    text = _MAIL_LINK_RE.sub(r"\1", cell_text.replace(r"\|", "|"))
    names, chips = _NAME_RE.findall(text), _CHIP_RE.findall(text)
    plain, found = parse_inline_links(_CHIP_RE.sub(r"\1", _NAME_RE.sub(r"\1", text)))
    units = plain.encode("utf-16-le")
    links: list[tuple[int, int, str]] = []
    for link in sorted(found, key=lambda link: link.utf16_start):
        start, end, url = link.utf16_start, link.utf16_end, link.url
        if links and links[-1][1:] == (start, url):  # read shows a link that is partly bold in pieces
            start = links.pop()[0]
        links.append((start, end, url))

    def words(start: int, end: int) -> str:
        return " ".join(units[2 * start : 2 * end].decode("utf-16-le").split())

    return _Reading(" ".join(plain.split()), frozenset((words(a, b), url) for a, b, url in links), frozenset(names), frozenset(chips))


def _with_suggestions_settled(node: Any, *, accepted: bool) -> Any:
    """A part of a cell with its pending suggestions of text and of links accepted or rejected."""
    if isinstance(node, list):
        gone = "suggestedDeletionIds" if accepted else "suggestedInsertionIds"
        return [_with_suggestions_settled(item, accepted=accepted) for item in node if not (isinstance(item, dict) and (item.get("textRun") or {}).get(gone))]
    if not isinstance(node, dict):
        return node
    settled = {key: _with_suggestions_settled(value, accepted=accepted) for key, value in node.items()}
    for change in (node.get("suggestedTextStyleChanges") or {}).values() if accepted else ():
        if (change.get("textStyleSuggestionState") or {}).get("linkSuggested"):
            link = (change.get("textStyle") or {}).get("link")  # none if the suggestion takes the link off
            other_style = {key: value for key, value in settled.get("textStyle", {}).items() if key != "link"}
            settled["textStyle"] = other_style | ({"link": link} if link else {})
    return settled


def _rows_with_cells(body: list[dict[str, Any]], cells: list[str], names: DocNameLinker | None) -> list[tuple[dict[str, Any], int]]:
    """Each table row whose cells all read so, as _rows_with_key gives it, with the pending suggestions accepted, rejected or marked, as a read shows them."""
    typed = [_reading(cell) for cell in cells]
    is_short_link = names.is_short_link if names else lambda _words, _url: True  # without names, the plan only shows where changes land

    def is_written_so(given: _Reading, cell: dict[str, Any], accepted: bool) -> bool:
        return given.is_of(_reading(render_table_cell(_with_suggestions_settled(cell, accepted=accepted))), is_short_link)

    def is_marked_so(given: str, cell: dict[str, Any]) -> bool:
        shown = (render_table_cell(cell, is_short_link=form, keeps_marks=True) for form in (is_short_link, lambda _words, _url: False))
        return given.replace(r"\|", "|").split() in [text.split() for text in shown]

    def reads_so(row: dict[str, Any]) -> bool:
        found = row.get("tableCells") or []
        if len(found) != len(cells):
            return False
        is_settled_so = any(all(is_written_so(given, cell, accepted) for given, cell in zip(typed, found, strict=True)) for accepted in (True, False))
        return is_settled_so or all(is_marked_so(given, cell) for given, cell in zip(cells, found, strict=True))

    return [(el, r) for el in body for r, row in enumerate((el.get("table") or {}).get("tableRows") or []) if reads_so(row)]


def _typed_row_hint(body: list[dict[str, Any]], key: str | list[str]) -> str:
    """What to do if a line of ordinary text that is typed like a table row has the key or the cells; else ""."""
    wanted = [_reading(cell).words for cell in ([key] if isinstance(key, str) else key)]
    lines = [line for el in body for line in _paragraph_text(el).replace("\x0b", "\n").split("\n") if _is_row(line)]
    for line in lines:
        cells = [_reading(cell).words for cell in _row_cells(line)]
        if (cells[:1] if isinstance(key, str) else cells) == wanted:
            return f". The line {line.strip()!r} has it, but it is ordinary text, not a row of a table: change or delete it with replace"
    return ""


def _no_such_row(i: int, op: str, body: list[dict[str, Any]], key: str, *, is_edit: bool) -> dict[str, Any]:
    """Refuse a key that no row has, and name the rows that have it but for a smart chip."""
    first_cells = [row["tableCells"][0] for el in body for row in (el.get("table") or {}).get("tableRows") or [] if row.get("tableCells")]
    with_chip = [
        shown
        for cell in first_cells
        if _reads_as(key, _cell_text(cell, is_edit=is_edit)[0]) and not _reads_as(key, shown := _text_with_chips(cell, is_edit=is_edit))
    ]
    hint = _typed_row_hint(body, key)
    hint = f"; with its smart chip, a first cell is {' or '.join(map(repr, with_chip))}" if with_chip else hint
    return _refuse(i, op, "not_found", f"no table row has first cell {key!r}{hint}")


def _text_with_chips(cell: dict[str, Any], *, is_edit: bool, as_marks: bool = False) -> str:
    return _cell_text({"content": chips_as_text(cell.get("content") or [], as_marks=as_marks)}, is_edit=is_edit)[0].strip()


def _all_suggestion_ids(node: Any) -> set[str]:
    """The IDs of all pending suggestions in this part of a doc, those of a link or a format included."""
    if isinstance(node, list):
        return {sid for item in node for sid in _all_suggestion_ids(item)}
    if not isinstance(node, dict):
        return set()
    return {sid for key, value in node.items() for sid in (value or () if key.startswith("suggested") else _all_suggestion_ids(value))}


def _threads_in_row(raw: dict[str, Any], doc_tab: dict[str, Any], row: dict[str, Any]) -> dict[str, dict[str, Any] | None]:
    """The threads of the open comments on any part of the row and of the suggestions in it, by ID; None for one that isn't in the read."""
    anchors = doc_tab.get("commentAnchors") or {}
    row_span = (row["startIndex"], row["endIndex"])
    threads: dict[str, dict[str, Any] | None] = {}
    for comment in raw.get("comments") or []:
        ranges = (anchors.get(comment.get("anchorId")) or {}).get("ranges") or []
        # A range with a segment ID is in a header, footer or footnote; an empty one is left when the comment's words are gone.
        spans = [(r.get("startIndex", 0), r.get("endIndex", 0)) for r in ranges if not r.get("segmentId")]
        if comment.get("status") == "OPEN" and any(start < end and _overlaps(row_span, (start, end)) for start, end in spans):
            threads[comment["commentId"]] = comment
    suggestions = {s.get("suggestionId"): s for s in raw.get("suggestions") or []}
    return threads | {sid: suggestions.get(sid) for sid in sorted(_all_suggestion_ids(row))}


def _several_rows(i: int, op: str, key: str, count: int, *, is_edit: bool) -> dict[str, Any]:
    is_made = "Once that is made" if is_edit or op != "table_row_delete" else "Here that replace is a suggestion. Once the user has accepted it"
    reason = (
        f"{count} table rows have first cell {key!r}; row keys must be unique. First give the row that you mean another first cell: "
        "send a replace whose find is the words of that cell, with the occurrence that stands in that row. "
        f"{is_made}, send this change again in a new list, with the new words as row_key"
    )
    return _refuse(i, op, "ambiguous", reason)


def _plan_table_row_delete(
    raw: dict[str, Any],
    doc_tab: dict[str, Any],
    key: str | list[str],
    i: int,
    *,
    is_edit: bool,
    tab: str | None,
    char_starts: list[int],
    names: DocNameLinker | None,
) -> _Located | dict[str, Any]:
    """Plan deleting the one table row whose first cell is key or, if key is a list, whose cells are all of these. raw must be read with comments."""
    op = "table_row_delete"
    body = doc_tab.get("body", {}).get("content", [])
    # A row that is itself pending may read as empty: it is found too, and then refused for its suggestion.
    if isinstance(key, list):
        found, which = _rows_with_cells(body, key, names), f"with the cells {key!r}"
    else:
        found = _rows_with_key(body, key, is_edit=is_edit) or _rows_with_key(body, key, is_edit=is_edit, with_all_pending=True)
        which = f"with first cell {key!r}"
    hits = [(el, r) for el, r in found if r > 0]
    if len(hits) > 1:
        if isinstance(key, list):
            return _refuse(
                i,
                op,
                "ambiguous",
                f"{len(hits)} table rows have just the cells {key!r}. First change a word in the row that you mean, and then give its new cells",
            )
        return _several_rows(i, op, key, len(hits), is_edit=is_edit)
    if not hits:
        if found:
            return _refuse(i, op, "refused", f"the row {which} is the first row of its table, which holds the column headings")
        if isinstance(key, list):
            hint = _typed_row_hint(body, key) or ". If it was there, someone has changed it since: read the doc again"
            return _refuse(i, op, "not_found", f"no table row has just the cells {key!r}{hint}")
        return _no_such_row(i, op, body, key, is_edit=is_edit)
    [(el, r)] = hits
    row = el["table"]["tableRows"][r]
    # Google marks a merge only on its topmost cell.
    spans = [
        (top, (cell.get("tableCellStyle") or {}).get("rowSpan", 1))
        for top, above in enumerate(el["table"]["tableRows"][: r + 1])
        for cell in above["tableCells"]
    ]
    if any(span > 1 and top + span > r for top, span in spans):
        return _refuse(i, op, "refused", "a cell of the row is merged with a cell of another row, which Google may delete too")
    if lost := next((what for cell in row["tableCells"] if (what := not_in_rendered_cell(cell))), None):
        return _refuse(i, op, "refused", f"the row holds {lost}, which the result's cells couldn't give back")
    if not raw.get("revisionId"):
        return _refuse(i, op, "refused", "Google gave no revision ID, as for an account that may not edit the doc, so the deletion can't be tied to this read")
    if of_people := threads_of_people_refusals(_threads_in_row(raw, doc_tab, row)):
        why = "; ".join(f"{thread}: {reason}" for thread, reason in of_people.items())
        return _refuse(i, op, "refused", f"the row holds an open comment or suggestion that may be a person's ({why}); leave the row until that is settled")
    table_loc = {"index": el["startIndex"], **({"tabId": tab} if tab else {})}
    text_pos = bisect.bisect_left(char_starts, row["startIndex"])
    return _Located(
        [i],
        row["startIndex"],
        row["endIndex"],
        [{"deleteTableRow": {"tableCellLocation": {"tableStartLocation": table_loc, "rowIndex": r, "columnIndex": 0}}}],
        text_pos=text_pos,
        old_len=bisect.bisect_left(char_starts, row["endIndex"]) - text_pos,
        row_start=row["startIndex"],
        cells=[render_table_cell(cell, **({"is_short_link": names.is_short_link} if names else {})) for cell in row["tableCells"]],
    )


def _plan_table_cell_set(
    body: list[dict[str, Any]],
    change: dict[str, Any],
    i: int,
    *,
    write_mode: str,
    is_edit: bool,
    tab: str | None,
    char_starts: list[int],
    find_names_at: Callable[[int, int], NameFinder],
) -> _Located | dict[str, Any]:
    """Plan setting one table cell, addressed by its row's first cell and its column's header; refuse unless it reads expect."""
    op, key, column = "table_cell_set", change.get("row_key"), change.get("column")
    if not isinstance(key, str) or not key.strip() or not isinstance(column, str) or not column.strip():
        return _refuse(i, op, "invalid", "row_key and column must be non-empty strings")
    hits = [(el["table"]["tableRows"], r) for el, r in _rows_with_key(body, key, is_edit=is_edit) if r > 0]
    if not hits:
        return _no_such_row(i, op, body, key, is_edit=is_edit)
    if len(hits) > 1:
        return _several_rows(i, op, key, len(hits), is_edit=is_edit)
    rows, r = hits[0]
    headers, marked = ([_text_with_chips(c, is_edit=is_edit, as_marks=m) for c in rows[0].get("tableCells") or []] for m in (False, True))
    cells = rows[r]["tableCells"]
    cols = _which_read_as(column.lower(), [h.lower() for h in headers], [h.lower() for h in marked])
    if len(cols) != 1 or cols[0] >= len(cells):
        return _refuse(i, op, "not_found", f"column {column!r} is not one header of that table (headers: {headers})")
    cell = cells[cols[0]]
    old, starts, ends, old_links = _cell_text(cell, is_edit=is_edit)
    old_body = old.rstrip("\n")
    if (shown := _text_with_chips(cell, is_edit=is_edit)) != old.strip():
        return _refuse(i, op, "refused", f"the cell reads {shown!r} with the words of its smart chip, which this change would leave beside the new text")
    expect = change.get("expect")
    if expect is not None and (not isinstance(expect, str) or not _reads_as(expect, old_body)):
        return _refuse(i, op, "expect_mismatch", f"cell ({key!r}, {column!r}) reads {old_body!r}, not {expect!r}; someone changed it first", current=old_body)
    new_plain, links = parse_inline_links(change["text"])
    has_link = any(old_links)
    start = starts[0] if old_body else int(cell["content"][0]["startIndex"])
    end = ends[len(old_body) - 1] if old_body else start
    unchanged = _Located([i], start, end, [])  # nothing to write, but still placed, so that a deletion of its row overlaps it
    if new_plain == old_body and not links and not has_link:
        return unchanged
    if old_body:
        target = TextRange(start_index=start, end_index=end, tab_id=tab, ends_in_link=has_link)
        find_names = _find_names_in_cell(find_names_at(start, end), cell)
        if new_plain == old_body:
            new_links = [*links, *find_names(new_plain, links, ()).links]
            new_urls = [next((n.url for n in new_links if n.utf16_start <= at - start < n.utf16_end), None) for at in starts[: len(old_body)]]
            if new_urls == [(link or {}).get("url") for link in old_links[: len(old_body)]]:
                return unchanged
        reqs = build_replace_requests(target, change["text"], write_mode=write_mode, preserve_link=False, lists=False, find_names=find_names)["requests"]
    else:
        reqs = []
        if new_plain:
            reqs.append({"insertText": {"location": {"index": start, **({"tabId": tab} if tab else {})}, "text": new_plain}})
            reqs.extend(
                _build_inline_link_style_requests(
                    base_index=start,
                    plain_text=new_plain,
                    inline_links=links,
                    tab_id=tab,
                    ends_in_link=False,
                    preserve_link=False,
                    names=_find_names_in_cell(find_names_at(start, start), cell)(new_plain, links, ()),
                )
            )
    return _Located([i], start, end, reqs, text_pos=bisect.bisect_left(char_starts, start), old_len=len(old_body), new_text=new_plain)


def _plan_table_row_insert(
    body: list[dict[str, Any]], at_index: int, cells: list[str], i: int, *, tab: str | None, char_starts: list[int], names: DocNameLinker | None
) -> _Located:
    """Plan a new table row below the row holding doc index at_index, with its cells filled, as one write. Below a header row, it goes below the last one."""
    for el in body:
        rows = (el.get("table") or {}).get("tableRows") or []
        for r, row in enumerate(rows):
            if not row["startIndex"] <= at_index < row["endIndex"]:
                continue
            # Google makes the new row like the one that the request names. So a header row's new row goes in above the first ordinary row.
            is_header = (row.get("tableRowStyle") or {}).get("tableHeader")
            ordinary = next((n for n in range(r + 1, len(rows)) if not (rows[n].get("tableRowStyle") or {}).get("tableHeader")), None) if is_header else None
            like = r if ordinary is None else ordinary
            new_row = row["endIndex"] if ordinary is None else rows[ordinary]["startIndex"]
            width = len(rows[like].get("tableCells") or [])
            if len(cells) != width:
                raise ValueError(f"the table has {width} columns but cells has {len(cells)} entries")
            table_loc: dict[str, Any] = {"index": el["startIndex"], **({"tabId": tab} if tab else {})}
            insert = {
                "insertTableRow": {
                    "tableCellLocation": {"tableStartLocation": table_loc, "rowIndex": like, "columnIndex": 0},
                    "insertBelow": ordinary is None,
                }
            }

            def fill(rows_above: int, new_row: int = new_row, like: int = like, rows: list[dict[str, Any]] = rows) -> list[dict[str, Any]]:
                """The requests that fill the new row's cells, below so many other new rows that are still empty."""
                reqs: list[dict[str, Any]] = []
                # A new row is a row marker, then per cell a cell marker and an empty paragraph; fill the last cell first.
                for k in reversed(range(len(cells))):
                    plain, links = parse_inline_links(cells[k])
                    if not plain:
                        continue
                    idx = new_row + rows_above * (1 + 2 * len(cells)) + 2 + 2 * k
                    cell_like = rows[like]["tableCells"][k]  # the new cell gets its font
                    at = int(cell_like["content"][0]["startIndex"])
                    look = text_around(body, at, at)
                    text_like, *_ = build_char_index_map(cell_like["content"])
                    fits_green = bool(look.green_run) and text_like.strip("\n") == look.green_run
                    around = TextAround(is_code=look.is_code, green_run=look.green_run, replaces_green_run=fits_green)
                    find_names = _find_names_in_cell(names.at(around), cell_like) if names else find_no_names
                    reqs.append({"insertText": {"location": {"index": idx, **({"tabId": tab} if tab else {})}, "text": plain}})
                    reqs.extend(
                        _build_inline_link_style_requests(
                            base_index=idx,
                            plain_text=plain,
                            inline_links=links,
                            tab_id=tab,
                            ends_in_link=False,
                            preserve_link=False,
                            names=find_names(plain, links, ()),
                        )
                    )
                return reqs

            new_text = "".join(parse_inline_links(c)[0] + "\n" for c in cells)
            return _Located(
                [i],
                new_row,
                new_row,
                [insert, *(fill(0) if ordinary is None else [])],
                text_pos=bisect.bisect_left(char_starts, new_row),
                new_text=new_text,
                row_insert=True,
                row_start=row["startIndex"],
                fill_above_row=fill if ordinary is not None else None,
            )
    raise ValueError("the find text is not inside a table row; table_row_insert needs text from the row to insert below")


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs doc_change_list_apply --help\n")
    sys.exit(2)
