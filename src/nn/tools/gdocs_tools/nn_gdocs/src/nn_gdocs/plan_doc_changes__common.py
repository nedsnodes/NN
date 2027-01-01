"""Find the place of each change of a doc_change_list in a doc, and plan the writes that make them."""

from __future__ import annotations

import bisect
import math
import sys
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any

from nn_gdocs.build_insertion__common import build_append_requests, split_append
from nn_gdocs.build_text_requests__common import PARAGRAPH_KINDS, _index_after, build_font_clear_requests, build_paragraph_kind_requests, place_of_kind
from nn_gdocs.build_thread_requests__common import build_insert_comment_requests, build_reply_comment_requests, reply_refusal_reason
from nn_gdocs.doc_body_elements__common import TextRange, select_tab
from nn_gdocs.doc_change_parts__common import _insert_requests, _Located, _overlaps, _refuse
from nn_gdocs.doc_header_edit import HEADER_DIRECT_REASON, may_edit_header_directly
from nn_gdocs.doc_header_lines__common import ChangeMode, heading_hides_suggest_tag, resolve_write_mode
from nn_gdocs.doc_name_links import CodeFontVerdict, DocNameLinker, NameFinder, find_no_names
from nn_gdocs.doc_paragraph_marks__common import shown_marks
from nn_gdocs.doc_paragraph_place__common import ParagraphPlace, paragraph_at, text_around, with_new_bullet_on_new_line
from nn_gdocs.doc_text_index import (
    CHIP_IN_FIND,
    _build_char_index_map_with_links,
    body_end_index,
    body_ends_in_link,
    find_needle_positions,
    find_text_range,
    needs_chip,
    text_snippet,
)
from nn_gdocs.find_new_suggestions__common import _style_suggestions, _suggestion_spans, suggestion_ids_at
from nn_gdocs.nn_gdocs_errors import PendingSuggestionRefusedError
from nn_gdocs.numbered_lines import ListItem, list_items, settle_insertion
from nn_gdocs.parse_new_text__common import parse_new_text
from nn_gdocs.plan_replacement__common import Replacement, plan_replacement
from nn_gdocs.plan_table_row_changes import _plan_table_cell_set, _plan_table_row_delete, _plan_table_row_insert
from nn_gdocs.suggestion_answers_note import NOTE_ANSWER
from nn_gdocs.write_mode__common import WriteMode

CHANGE_OPS = (
    "replace",
    "insert_after",
    "insert_before",
    "paragraph_kind_set",
    "append",
    "comment",
    "reply",
    "table_row_insert",
    "table_row_delete",
    "table_cell_set",
    NOTE_ANSWER,
)
_OPS_BESIDE_TEXT = ("comment", "reply", NOTE_ANSWER)


def changes_text(change: dict[str, Any]) -> bool:
    return change.get("op") not in _OPS_BESIDE_TEXT


@dataclass
class ChangesPlan:
    write_mode: str
    mode_reason: str
    revision_id: str | None
    visible_text: str
    results: list[dict[str, Any]]
    located: list[_Located] = field(default_factory=list)
    requests: list[dict[str, Any]] = field(default_factory=list)
    items_gone: list[ListItem] = field(default_factory=list)  # that the write takes off their lists

    def number_warnings(self, shown: Mapping[int, dict[int, int]]) -> list[str]:
        """shown has the numbers that the doc shows after the write, by the index of the change and the line of its new text, where they are known."""
        located = sorted((o for o in self.located if o.settled), key=lambda o: o.span_in_order)
        return [
            warning
            for loc in located
            if loc.settled
            for warning in loc.settled.warnings([o.settled for o in located if o is not loc and o.settled], self.items_gone, shown.get(loc.indices[0]))
        ]


_OPS_THAT_MERGE = {"replace", "insert_after", "insert_before", "table_cell_set"}  # one of them can say what two would do


def _overlap_reason(other: int, doc_id: str, *, can_merge: bool) -> str:
    start = f"overlaps change {other} in this batch (the first change is 0), so this change was not made."
    correct = f"If change {other} was refused, first correct what its own reason names"
    if not can_merge:
        return (
            f"{start} These two can't be one change:\n"
            f"- Once change {other} is made, send this one in a list of its own, written for the doc's new text.\n"
            f"- If change {other} was applied as a suggestion, and this one is then refused because it touches that suggestion, send it again once the user has "
            f"accepted the suggestion. But if this one is a comment, post it at once: nn-gdocs --account NAME reply {doc_id} --suggestion-id ID --text COMMENT\n"
            f"- {correct}"
        )
    return (
        f"{start}\n"
        "- In a dry run, merge the two into one change.\n"
        f"- If change {other} was applied as a direct edit, send only this change again, written for the doc's new text.\n"
        f"- If change {other} was applied as a suggestion, look at each of its suggestion_ids in the doc. If they hold only change {other}, withdraw each with "
        f"nn-gdocs --account NAME delete-suggestion {doc_id} --suggestion-id ID, and send one change that holds both. If any of them also holds other changes, "
        "leave them all as they are, and say what this change would add with reply --suggestion-id ID.\n"
        f"- {correct}, and then merge the two into one change"
    )


def plan_doc_changes(
    raw: dict[str, Any],
    changes: list[dict[str, Any]],
    *,
    mode: ChangeMode = "auto",
    tab_id: str | None = None,
    tab_id_only: bool = False,
    header_only: bool = False,
    index_map: list[int] | None = None,
    resolve_refusals: dict[str, str] | None = None,
    threads_of_people: Collection[str] = (),
    why_text_stays: str | None = None,
    is_kept_elsewhere: bool = False,
    invalid_answers: Mapping[int, str] | None = None,
    names: DocNameLinker | None = None,
) -> ChangesPlan:
    """Locate every change against one read of the doc and build one index-safe batchUpdate request list.

    header_only is for direct edits on a #suggest doc: any text change that isn't one an agent may make directly in the
    header is refused, checked against this same read. index_map gives the caller's number for each change, for messages.
    resolve_refusals says which comment threads may not be resolved, and why (thread_settle_refusals); without it, none may.
    threads_of_people holds the threads in which a reply is refused if reply_refusal_reason gives a reason.
    why_text_stays refuses every change of the text, because the page's home is a file or the page is kept elsewhere; is_kept_elsewhere, each comment too.
    invalid_answers has the changes whose answer to a comment is invalid, each with the reason (suggestion_answers_note).
    names finds the names of NN docs to link; a plan made only to see where changes land needs none.
    """

    def find_names_at(start: int, end: int) -> NameFinder:
        return names.at(text_around(body, start, end)) if names else find_no_names

    def find_names_off_code_at(fence: str | None, start: int, end: int) -> NameFinder:
        return names.at(names.without_code_font(replace(text_around(body, start, end), fence=fence))) if names else find_no_names

    write_mode, mode_reason = resolve_write_mode(raw, mode, tab_id, tab_id_only)
    if header_only:
        mode_reason = HEADER_DIRECT_REASON
    is_edit = write_mode == "EDIT"
    doc_tab, resolved_tab = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)
    body = doc_tab.get("body", {}).get("content", [])
    full_text, char_starts, *_ = _build_char_index_map_with_links(body, skip_suggested_insertions=is_edit)
    marks = shown_marks(body, doc_tab.get("lists") or {})
    pending = _suggestion_spans(doc_tab)
    pending_kinds = [(start, end) for start, end, _ in _style_suggestions(doc_tab)]
    plan = ChangesPlan(write_mode, mode_reason, raw.get("revisionId"), full_text, results=[])
    replies: list[dict[str, Any]] = []
    appends: list[tuple[int, str]] = []
    losing_font: dict[int, tuple[tuple[int, int, bool], ...]] = {}  # by the start of a line: see CodeFontVerdict

    for i, change in enumerate(changes):
        op = str(change.get("op", ""))
        text = change.get("text")
        if op not in CHANGE_OPS:
            plan.results.append(_refuse(i, op, "invalid", f"op must be one of {', '.join(CHANGE_OPS)}"))
            continue
        if why_text_stays and (changes_text(change) or (is_kept_elsewhere and op == "comment")):
            first = next((r["index"] for r in plan.results if r["op"] not in ("reply", NOTE_ANSWER) and r["status"] == "refused"), None)
            home = "is kept elsewhere" if is_kept_elsewhere else "has a file as its home"
            reason = why_text_stays if first is None else f"the page {home}, as change {index_map[first] if index_map else first} says"
            plan.results.append(_refuse(i, op, "refused", reason))
            continue
        if invalid_answers and i in invalid_answers:
            plan.results.append(_refuse(i, op, "invalid", invalid_answers[i]))
            continue
        if op == NOTE_ANSWER:  # it writes nothing in the doc
            plan.results.append({"index": i, "op": op, "status": "would_apply"})
            continue
        cells = change.get("cells")
        if not isinstance(change.get("ends_list", False), bool):
            plan.results.append(_refuse(i, op, "invalid", f"ends_list must be true or false, not {change['ends_list']!r}"))
            continue
        if op == "table_row_insert":
            if not isinstance(cells, list) or not cells or not all(isinstance(c, str) for c in cells):
                plan.results.append(_refuse(i, op, "invalid", "cells must be a non-empty list of strings, one per column"))
                continue
        elif op == "table_row_delete":
            if ("row_key" in change) == ("cells" in change):
                plan.results.append(_refuse(i, op, "invalid", "it needs either row_key, the row's first cell, or cells, the texts of the whole row"))
                continue
            if "row_key" in change and (not isinstance(change["row_key"], str) or not change["row_key"].strip()):
                plan.results.append(_refuse(i, op, "invalid", "row_key must be a non-empty string"))
                continue
            if "cells" in change and (not isinstance(cells, list) or not all(isinstance(c, str) for c in cells) or not any(c.strip() for c in cells)):
                plan.results.append(_refuse(i, op, "invalid", "cells must be a list of strings, one per column, and not all of them empty"))
                continue
        elif op == "paragraph_kind_set":
            if change.get("kind") not in PARAGRAPH_KINDS:
                plan.results.append(_refuse(i, op, "invalid", f"kind must be one of {', '.join(PARAGRAPH_KINDS)}, not {change.get('kind')!r}"))
                continue
        elif not isinstance(text, str) or (op not in ("replace", "table_cell_set") and not text):
            plan.results.append(_refuse(i, op, "invalid", 'text must be a string, non-empty except for replace and table_cell_set, where "" deletes'))
            continue
        if names and op in ("append", "table_row_insert", "table_cell_set"):  # the others first need their place in the doc
            try:
                if op == "append":
                    end = body_end_index(raw, tab_id=tab_id, tab_id_only=tab_id_only)[0]
                    text = names.write_out_short_links(text, around=text_around(body, end, end))
                elif isinstance(text, str):
                    text = names.write_out_short_links(text)
                cells = [names.write_out_short_links(c) for c in cells] if op == "table_row_insert" else cells
            except ValueError as exc:
                plan.results.append(_refuse(i, op, "invalid", str(exc)))
                continue
        if op == "append":
            appends.append((i, text))
            plan.results.append({"index": i, "op": op, "status": "would_apply"})
            continue
        try:
            if op == "reply":
                reply_requests = build_reply_comment_requests(
                    comment_id=change.get("comment_id"),
                    content=text,
                    suggestion_id=change.get("suggestion_id"),
                    action="RESOLVE" if change.get("resolve") else None,
                )["requests"]
                if change.get("resolve"):
                    thread = str(change["comment_id"])
                    refusal = "who started the thread wasn't checked" if resolve_refusals is None else resolve_refusals.get(thread)
                    if refusal:
                        plan.results.append(_refuse(i, op, "refused", refusal))
                        continue
                if str(change.get("comment_id") or change.get("suggestion_id")) in threads_of_people and (reason := reply_refusal_reason(text)):
                    plan.results.append(_refuse(i, op, "refused", reason))
                    continue
                replies.extend(reply_requests)
                plan.results.append({"index": i, "op": op, "status": "would_apply"})
                continue
            if op == "table_cell_set":
                find = str(change.get("row_key") or "")
                found = _plan_table_cell_set(
                    body,
                    {**change, "text": text},
                    i,
                    write_mode=write_mode,
                    is_edit=is_edit,
                    tab=resolved_tab,
                    char_starts=char_starts,
                    find_names_at=find_names_at,
                )
                if isinstance(found, dict):
                    plan.results.append(found)
                    continue
                loc, span = found, (found.start, found.end)
            elif op == "table_row_delete":
                key = change["cells"] if "cells" in change else change["row_key"]
                find = key if isinstance(key, str) else " | ".join(key)
                found = _plan_table_row_delete(raw, doc_tab, key, i, is_edit=is_edit, tab=resolved_tab, char_starts=char_starts, names=names)
                if isinstance(found, dict):
                    plan.results.append(found)
                    continue
                loc, span = found, (found.start, found.end)
            else:
                find = change.get("find")
                if not isinstance(find, str) or not find:
                    plan.results.append(_refuse(i, op, "invalid", "find must be a non-empty string"))
                    continue
                # The same positions find_text_range counts, a read's "- item" or "## words" matching a real list item or heading included.
                hits = find_needle_positions(full_text, char_starts, find, marks)
                occurrence = change.get("occurrence")
                if occurrence is not None and (not isinstance(occurrence, int) or isinstance(occurrence, bool) or occurrence < 1):
                    plan.results.append(_refuse(i, op, "invalid", f"occurrence must be a whole number from 1 up, not {occurrence!r}"))
                    continue
                if not hits and needs_chip(doc_tab, find, skip_suggested_insertions=is_edit):
                    plan.results.append(_refuse(i, op, "invalid", f"find text {find!r}: {CHIP_IN_FIND}"))
                    continue
                if not hits:
                    hint = ". Give only the words of a link, without its brackets and address" if "](http" in find else ""
                    plan.results.append(_refuse(i, op, "not_found", f"find text {find!r} is not in the doc as it reads now{hint}"))
                    continue
                if occurrence is None and len(hits) > 1:
                    matches = [text_snippet(full_text, p, n) for p, n in hits[:3]]
                    reason = f"find text {find!r} occurs {len(hits)} times; pass occurrence (1-based) or a longer find"
                    plan.results.append(_refuse(i, op, "ambiguous", reason, matches=matches))
                    continue
                nth = occurrence or 1
                if not 1 <= nth <= len(hits):
                    plan.results.append(_refuse(i, op, "not_found", f"find text {find!r} occurs {len(hits)} times, so occurrence {nth} does not exist"))
                    continue
                target = find_text_range(raw, find, occurrence=nth, tab_id=tab_id, tab_id_only=tab_id_only, skip_suggested_insertions=is_edit)
                pos, match_len = hits[nth - 1]
                verdict = verdict if isinstance(verdict := change.get("code_font_verdict"), CodeFontVerdict) else None  # only doc_draft gives one
                if op in ("insert_after", "insert_before"):
                    if op == "insert_before":  # the same insertion, after nothing at the place where the found text starts; no link beside it spreads to it
                        target = replace(target, end_index=target.start_index, ends_on_protected_boundary=False, ends_in_link=True)
                        match_len = 0
                    span = (target.end_index, target.end_index)
                    place = paragraph_at(raw, target.end_index, tab_id=tab_id, tab_id_only=tab_id_only)
                    if op == "insert_after" and not change.get("stays_on_line"):  # only doc_draft gives this
                        text = with_new_bullet_on_new_line(text, place)
                    if place.at_start:  # text put at the start of a paragraph would take on a link that begins there
                        target = replace(target, ends_in_link=True)
                    around, drops_font = text_around(body, *span), verdict is not None and verdict.code_font == "dropped"
                    lands_in_code = verdict and names and names.takes_code_font(around)
                    if names:
                        text = names.write_out_short_links(
                            text, around=names.without_code_font(replace(around, fence=verdict.fence)) if verdict and drops_font else around
                        )
                    loc = _locate_insertion(
                        raw,
                        target,
                        text,
                        [i],
                        pos + match_len,
                        write_mode=write_mode,
                        find_names_at=partial(find_names_off_code_at, verdict.fence) if verdict and drops_font else find_names_at,
                        ends_list=change.get("ends_list") is True,
                        tab_id=tab_id,
                        tab_id_only=tab_id_only,
                        font=verdict if lands_in_code else None,
                    )
                elif op == "replace":
                    span = (target.start_index, target.end_index)
                    plan_it = partial(plan_replacement, raw, target, find=find, text=text, preserve_link=change.get("preserve_link", True), names=names)
                    plan_it = partial(plan_it, tab_id=tab_id, tab_id_only=tab_id_only, verdict=verdict)
                    loc = _locate_replacement(plan_it, [i], pos, match_len, full_text[pos + match_len : pos + match_len + 1], write_mode)
                elif op == "table_row_insert":
                    loc = _plan_table_row_insert(body, target.start_index, cells, i, tab=resolved_tab, char_starts=char_starts, names=names)
                    span = (loc.start, loc.end)
                elif op == "paragraph_kind_set":
                    span = (target.start_index, target.end_index)
                    place = paragraph_at(raw, target.start_index, tab_id=tab_id, tab_id_only=tab_id_only)
                    loc = _plan_paragraph_kind_set(i, change["kind"], target, place, full_text, char_starts, tab=resolved_tab)
                    loc.makes_heading = change["kind"][0] == "h"
                else:  # comment
                    span = (target.start_index, target.end_index)
                    loc = _Located([i], *span, build_insert_comment_requests(target, text)["requests"])
                if loc.makes_heading and heading_hides_suggest_tag(raw, loc.start, tab_id=tab_id, tab_id_only=tab_id_only):
                    raise ValueError("a heading there would end the doc's header, and its #suggest tag would stop working")
        except ValueError as exc:  # includes TargetNotFoundError and the request builders' refusals
            plan.results.append(_refuse(i, op, "invalid", " ".join(str(exc).split())))
            continue
        first, end = loc.sets_kind_at or 0, loc.paragraph_end
        line_breaks = [(first - 1, first), (end - 1, end)] if loc.kind else []  # settling a suggestion of one joins two paragraphs
        touches_kind = loc.kind and any(_overlaps((first, end), p) for p in pending_kinds)
        is_unchanged_cell = op == "table_cell_set" and not loc.requests
        if touches_kind or (any(_overlaps(s, p) for p in pending for s in [span, *line_breaks]) and not is_unchanged_cell):
            ids = suggestion_ids_at(doc_tab, span, *line_breaks, kind_of=(first, end) if loc.kind else None)
            plan.results.append(_refuse(i, op, "overlaps_pending_suggestion", str(PendingSuggestionRefusedError(find, ids))))
            continue
        if header_only and loc.text_pos is not None and not (op in ("replace", "insert_after", "insert_before") and _may_edit_directly(body, [loc])):
            reason = (
                "the doc is #suggest, and it changed after this change was checked: this is no longer a change to its header alone, so it was not made. "
                "Send this change again, unchanged, and it becomes a suggestion. If it has an occurrence, first check in the doc that the number still fits"
            )
            plan.results.append(_refuse(i, op, "not_in_header", reason))
            continue
        stacked_rows = op == "table_row_insert"  # rows below the same row stack; the write order keeps the caller's order
        clash = next((o for o in plan.located if _clash(loc, o) and not (stacked_rows and o.row_insert)), None)
        if clash is not None:
            other = index_map[clash.indices[0]] if index_map else clash.indices[0]
            can_merge = {op, changes[clash.indices[0]]["op"]} <= _OPS_THAT_MERGE
            plan.results.append(_refuse(i, op, "overlaps_other_change", _overlap_reason(other, str(raw.get("documentId") or "DOC"), can_merge=can_merge)))
            continue
        if op in ("replace", "insert_after", "insert_before") and verdict and verdict.staying:
            losing_font[verdict.line_start] = verdict.staying
        plan.located.append(loc)
        plan.results.append({"index": i, "op": op, "status": "would_apply", **({} if loc.cells is None else {"cells": loc.cells})})

    if appends:  # one append, so several appends keep their order whichever request form the builder picks
        text_pos = max(0, len(full_text) - 1) if full_text.endswith("\n") else len(full_text)
        plan.located.append(_locate_append(raw, appends, text_pos, write_mode=write_mode, find_names_at=find_names_at, tab_id=tab_id, tab_id_only=tab_id_only))

    has_numbered_lines = any(o.settled and (o.settled.counted or o.settled.reasons) for o in plan.located)
    items = list_items(raw, tab_id=tab_id, tab_id_only=tab_id_only) if has_numbered_lines else []
    _settle_beside_other_changes(plan.located, items, full_text)
    for heading in (o for o in plan.located if o.kind and o.makes_heading):  # a number in one is ordinary text, so nobody has to be told
        for words in (o for o in plan.located if o.settled and "\n" not in o.new_text and heading.start <= o.start < heading.paragraph_end):
            words.settled = None
    for kind_set in (o for o in plan.located if o.kind and o.requests):  # in a heading, glossary terms aren't green
        for words in (o for o in plan.located if o.build_in_kind and (kind_set.sets_kind_at or 0) <= o.start < kind_set.paragraph_end):
            words.requests = words.build_in_kind(kind_set.kind)
    for kind_set in (o for o in plan.located if o.leaves_list):
        for new_lines in (o for o in plan.located if o.build_off_list and kind_set.start < o.start < kind_set.paragraph_end):
            new_lines.requests = new_lines.build_off_list()
    for new_lines in (o for o in plan.located if o.build_at):
        # They are written after the new kinds of the paragraph above and of the one they go in front of.
        above = next((o for o in plan.located if o.leaves_list and o.paragraph_end == new_lines.end), None)
        below = next((o for o in plan.located if o is not new_lines and o.becomes and o.requests and new_lines.end in (o.start, o.sets_kind_at)), None)
        if above or below:
            place = paragraph_at(raw, new_lines.end, tab_id=tab_id, tab_id_only=tab_id_only)
            if above:  # the next item now starts the list
                place = replace(place, starts_list=place.bulleted)
            place = place_of_kind(place, below.becomes) if below else place
            new_lines.requests = new_lines.build_at(place)
            new_lines.heading_end = new_lines.heading_end and place

    for new_lines in (o for o in plan.located if o.heading_end and o.build_below_heading) if not is_edit else ():
        # They go in above the next paragraph, after it has its new kind, but not into text that another change deletes from the heading's end on,
        # and not above lines that another change puts there, whose kind they would take.
        heading_end, others = new_lines.heading_end, [o for o in plan.located if o is not new_lines and not o.kind]
        next_kind = next((o.becomes for o in plan.located if o.becomes and o.requests and heading_end.paragraph_end in (o.start, o.sets_kind_at)), "")
        is_taken = any(o.start <= new_lines.end < o.end or o.start == o.end == heading_end.paragraph_end for o in others)
        if is_taken or next_kind:
            below = None if is_taken else place_of_kind(heading_end.below, next_kind)
            new_lines.requests = new_lines.build_below_heading(replace(heading_end, below=below))

    if is_edit and items:
        plan.items_gone = [item for o in plan.located for item in o.items_gone(items)]
    text_changes = [o for o in plan.located if o.text_pos is not None]
    if header_only and text_changes and not _may_edit_directly(body, text_changes):
        reason = "together, the header changes in this list would alter the doc's #suggest tag or its header lines, which only the user does"
        dropped = {i for o in text_changes for i in o.indices}
        plan.results = [_refuse(r["index"], r["op"], "refused", reason) if r["index"] in dropped else r for r in plan.results]
        plan.located = [o for o in plan.located if o.text_pos is None]

    # Highest index first, so each write leaves every lower index still valid; on a tie the wider span goes first, and the
    # append goes before an insert_after at the same index, so the appended text still ends up last.
    appended = {i for i, _ in appends}
    # Rows stacked below one row go in last first: each lands directly below the anchor row, above the ones before it.
    # A paragraph's kind is set after every change from its first character on, and before anything is put in front of that.
    # New rows that go in above one ordinary row go in empty first, before that one is deleted, so that each is made like it. Then the last is filled first.
    for start in {o.start for o in plan.located if o.fill_above_row}:
        new_rows = sorted((o for o in plan.located if o.fill_above_row and o.start == start), key=lambda o: o.indices[0])
        inserts = [o.requests[0] for o in new_rows]
        for n, (loc, insert) in enumerate(zip(new_rows, inserts, strict=True)):
            insert["insertTableRow"]["tableCellLocation"]["rowIndex"] += n
            loc.requests = [*(inserts if n == len(new_rows) - 1 else []), *loc.fill_above_row(n)]
        for deletion in (o for o in plan.located if o.cells is not None and o.row_start == start):
            deletion.requests[0]["deleteTableRow"]["tableCellLocation"]["rowIndex"] += len(new_rows)
    key = lambda o: (
        o.span_in_order[0],
        o.start + 0.5 if o.kind else math.inf if o.fill_above_row else o.span_in_order[1],
        bool(appended & set(o.indices)),
        o.row_insert and o.indices[0],
    )
    ordered = sorted(plan.located, key=key, reverse=True)
    for line_start, staying in sorted(losing_font.items(), reverse=True):  # after the changes of that line, and of lines put in at its start
        made = next((n for n, loc in enumerate(ordered) if loc.start < line_start), len(ordered))
        after = [request for loc in ordered[:made] for request in loc.requests]
        clears = [
            request
            for start, end, is_link in sorted(staying, reverse=True)
            for request in build_font_clear_requests(
                raw, start, end, is_link=is_link, after=after, write_mode=plan.write_mode, tab_id=tab_id, tab_id_only=tab_id_only
            )
        ]
        ordered.insert(made, _Located([], line_start, line_start, clears))
    plan.requests += [request for loc in ordered for request in loc.links_off]
    plan.requests += _requests_in_order(ordered, write_mode)
    plan.requests.extend(replies)
    return plan


def _requests_in_order(ordered: list[_Located], write_mode: WriteMode) -> list[dict[str, Any]]:
    """The requests of these changes, of which the last in the doc comes first.

    When a deletion takes a line break, Google gives the paragraph below the style of the line that it joins, unless that one request deletes the
    whole line. So deletions that touch become one request, and one behind new whole lines is made after them, when what is left of its line is whole.
    """
    requests: list[dict[str, Any]] = []
    held: tuple[_Located, dict[str, Any]] | None = None  # a deletion, and its range with those of the deletions behind it that touch it
    for loc in ordered:
        deleted = loc.requests[0].get("deleteContentRange", {}).get("range") if len(loc.requests) == 1 else None
        made_after: list[dict[str, Any]] = []
        if held:
            deletion, span = held
            if deleted and deleted["endIndex"] == span["startIndex"]:  # not loc.end: a change can keep the last words or the line break that it found
                held = loc, {**deleted, "endIndex": span["endIndex"]}
                continue
            if not deleted and loc.end == span["startIndex"] and loc.new_text.endswith("\n") and not deletion.starts_line:
                span = {**span, **{edge: _index_after(loc.requests, span[edge], write_mode) for edge in ("startIndex", "endIndex")}}
                made_after = [{"deleteContentRange": {"range": span}}]
            else:
                requests.append({"deleteContentRange": {"range": span}})
        held = (loc, deleted) if deleted else None
        requests += [*([] if deleted else loc.requests), *made_after]
    return [*requests, {"deleteContentRange": {"range": held[1]}}] if held else requests


def _locate_insertion(
    raw: dict[str, Any],
    target: TextRange,
    text: str,
    indices: list[int],
    text_pos: int,
    *,
    write_mode: WriteMode,
    find_names_at: Callable[[int, int], NameFinder],
    ends_list: bool,
    tab_id: str | None,
    tab_id_only: bool,
    font: CodeFontVerdict | None,
    without_items: Collection[int] = (),
) -> _Located:
    """Place text, with its short links written out, right behind target. ``without_items``: see ``settle_insertion``."""
    at = target.end_index
    place = paragraph_at(raw, at, tab_id=tab_id, tab_id_only=tab_id_only)
    ends_list = ends_list or place.paragraph_start in without_items
    settled = settle_insertion(raw, at, text, tab_id=tab_id, tab_id_only=tab_id_only, without_items=without_items, ends_list=ends_list)
    kinds: list[str] = []  # the one that the paragraph above the new lines gets by another change

    def find_names(index: int) -> NameFinder:
        found = find_names_at(index, index)
        return _find_names_below_words(found, is_heading=kinds[-1][0] == "h") if kinds and index == at else found

    def build_in_kind(kind: str) -> list[dict[str, Any]]:
        kinds.append(kind)
        return build(place)

    build = partial(
        _insert_requests,
        raw,
        settled,
        target,
        write_mode=write_mode,
        find_names_at=find_names,
        ends_list=ends_list,
        replaces_code=font is not None,
        tab_id=tab_id,
        tab_id_only=tab_id_only,
    )
    new = parse_new_text(settled.text, place, at_start=place.at_start)
    loc = _Located(indices, at, at, build(place), text_pos=text_pos, new_text=new.plain, starts_line=place.at_start, settled=settled)
    loc.font = font if font and font.in_doubt else None
    loc.makes_heading = bool(new.headings)
    if settled.depends_on_items:
        loc.settle_again = lambda starts: _locate_insertion(
            raw,
            target,
            text,
            indices,
            text_pos,
            write_mode=write_mode,
            find_names_at=find_names_at,
            ends_list=ends_list,
            tab_id=tab_id,
            tab_id_only=tab_id_only,
            font=font,
            without_items=starts,
        )
    if "\n" not in new.plain:
        loc.build_in_kind = lambda kind: build(place_of_kind(place, kind))
    elif not place.at_start:
        loc.build_in_kind = build_in_kind
    if place.bulleted and "\n" in new.plain and not (new.marked_lines or ends_list):
        loc.build_off_list = partial(build, place, ends_list=True)
    if place.below and "\n" in new.plain:
        loc.heading_end, loc.build_below_heading = place, build
    if place.at_start:
        loc.build_at = build
        last_line = new.plain.count("\n")  # what this paragraph's own words follow
        if not new.plain.endswith("\n") and last_line in new.list_lines | new.numbers.new_lists | new.headings.keys():
            loc.sets_kind_at = place.paragraph_start
    return loc


def _locate_append(
    raw: dict[str, Any],
    appends: list[tuple[int, str]],
    text_pos: int,
    *,
    write_mode: WriteMode,
    find_names_at: Callable[[int, int], NameFinder],
    tab_id: str | None,
    tab_id_only: bool,
    without_items: Collection[int] = (),
) -> _Located:
    index, resolved_tab = body_end_index(raw, tab_id=tab_id, tab_id_only=tab_id_only)
    place = paragraph_at(raw, index, tab_id=tab_id, tab_id_only=tab_id_only)
    settled = settle_insertion(
        raw, index, "".join(text for _, text in appends), tab_id=tab_id, tab_id_only=tab_id_only, without_items=without_items, is_append=True
    )
    find_names = find_names_at(index, index)
    at_item_above, rest = split_append(
        raw, settled, write_mode=write_mode, find_names_at=lambda at: find_names_at(at, at), tab_id=tab_id, tab_id_only=tab_id_only
    )
    requests = build_append_requests(
        rest,
        write_mode=write_mode,
        tab_id=resolved_tab,
        insert_index=index,
        ends_in_link=body_ends_in_link(raw, tab_id=tab_id, tab_id_only=tab_id_only),
        at_paragraph_start=place.at_start,
        ends_in_list_item=place.bulleted,
        place=place,
        find_names=find_names,
        at_item_above=at_item_above,
    )["requests"]
    new_text = parse_new_text(settled.text, place, at_start=place.at_start).plain
    loc = _Located([i for i, _ in appends], index, index, requests, text_pos=text_pos, new_text=new_text, settled=settled, is_append=True)
    if settled.depends_on_items:
        loc.settle_again = lambda starts: _locate_append(
            raw,
            appends,
            text_pos,
            write_mode=write_mode,
            find_names_at=find_names_at,
            tab_id=tab_id,
            tab_id_only=tab_id_only,
            without_items=starts,
        )
    return loc


def _locate_replacement(
    plan_it: Callable[..., Replacement],
    indices: list[int],
    text_pos: int,
    old_len: int,
    next_char: str,
    write_mode: WriteMode,
    without_items: Collection[int] = (),
) -> _Located:
    asked = plan_it(without_items=without_items)
    planned, pos, size, follows = asked.narrowed or asked, text_pos, old_len, next_char
    if asked.narrowed:
        pos, size = text_pos + asked.narrowed_offset, len(planned.target.text)
        follows = (asked.target.text + next_char)[asked.narrowed_offset + size :][:1]
        if not planned.find:  # only new lines, beside one that stays
            loc = _locate_insertion(
                planned.raw,
                planned.target,
                planned.new_lines,
                indices,
                pos,
                write_mode=write_mode,
                find_names_at=lambda start, _end: planned.names_for_new_lines(start),
                ends_list=False,
                tab_id=planned.tab_id,
                tab_id_only=planned.tab_id_only,
                font=None,
                without_items=without_items,
            )
            loc.font, loc.side = asked.font_to_tell, -0.25 if asked.narrowed_offset else 0.25
            loc.links_off, loc.lines_unlinked = asked.links_off(), asked.lines_unlinked
            if loc.side > 0:  # another change can put text in front of the first new line
                loc.becomes = planned.kind_of_first_line
            if loc.settle_again:
                loc.settle_again = lambda starts: _locate_replacement(plan_it, indices, text_pos, old_len, next_char, write_mode, starts)
            return loc
    target, first, last, headings = planned.target, planned.first, planned.last, planned.headings
    leaves_list = "\n" in planned.plain_text and first.paragraph_start in without_items
    reqs = planned.build_requests(write_mode, leaves_list=leaves_list)  # none if nothing changes, but the change is still placed, so that every check sees it
    new_text = planned.text_in_doc(write_mode)
    loc = _Located(indices, target.start_index, target.end_index, reqs, text_pos=pos, old_len=size, new_text=new_text)
    loc.starts_line, loc.settled, loc.next_char = first.at_start, planned.settled, follows
    loc.links_off, loc.lines_unlinked = asked.links_off(), asked.lines_unlinked
    loc.makes_heading = bool(headings)
    loc.items_gone = planned.items_gone
    loc.font = planned.font_to_tell if reqs else None
    if planned.settled.depends_on_items:
        loc.settle_again = lambda starts: _locate_replacement(plan_it, indices, text_pos, old_len, next_char, write_mode, starts)
    if reqs and first.bulleted and "\n" in new_text and not planned.is_marked:
        loc.build_off_list = partial(planned.build_requests, write_mode, leaves_list=True)
    if reqs and "\n" not in target.text + new_text:
        loc.build_in_kind = lambda kind: planned.build_requests(write_mode, place_of_kind(last, kind))
    if reqs and last.below and "\n" in new_text:
        loc.heading_end, loc.build_below_heading = last, partial(planned.build_requests, write_mode)
    if reqs and "\n" in target.text and last.at_start:
        loc.build_at = partial(planned.build_requests, write_mode)
    becomes_item = planned.list_lines | planned.numbers.new_lists
    if reqs and first.at_start and (0 in becomes_item or 0 in headings):
        loc.sets_kind_at = first.paragraph_start
        # One suggested line for several paragraphs goes in the last one, so until it is accepted the first one keeps its kind.
        if write_mode == "EDIT" or "\n" not in target.text or "\n" in planned.plain_text:
            loc.becomes = planned.kind_of_first_line
    last_line = planned.plain_text.count("\n")
    if reqs and "\n" in target.text and (last_line in becomes_item or last_line in headings or planned.restyles_last_paragraph):
        loc.sets_last_kind_at = last.paragraph_start
    return loc


def _plan_paragraph_kind_set(i: int, kind: str, target: TextRange, place: ParagraphPlace, text: str, char_starts: list[int], *, tab: str | None) -> _Located:
    if place.in_table or place.in_code_block:
        raise ValueError(f"the find text is in a {'table cell' if place.in_table else 'code block'}, whose paragraphs stay as they are")
    if target.end_index > place.paragraph_end:
        raise ValueError("the find text goes over a line break; give text from the one paragraph to change")
    text_pos = bisect.bisect_left(char_starts, place.paragraph_start)
    if kind == "bullet" and text[text_pos] == "\t" and place.kind != kind:
        raise ValueError("the paragraph starts with a tab, which Google deletes when it makes a bullet; delete the tab first, in a list of its own")
    start = char_starts[text_pos]  # behind the edge of a code block above, which is not in the text
    return _Located(
        [i],
        start,
        start,
        build_paragraph_kind_requests(place, kind, start=start, tab_id=tab),
        text_pos=text_pos,
        kind=kind,
        sets_kind_at=place.paragraph_start,
        becomes=kind,
        leaves_list=place.bulleted and (place.numbered or kind != "bullet"),
        items_gone=lambda items: [item for item in items if item.start == place.paragraph_start and kind != place.kind],
        paragraph_end=place.paragraph_end,
        found_end=min(target.end_index, place.paragraph_end - 1),
    )


def _settle_beside_other_changes(located: list[_Located], items: Collection[ListItem], full_text: str) -> None:
    """Settle new lines again that would join a list at an item which the other changes take off it, or part from them."""
    without: dict[int, frozenset[int]] = {}
    is_settled = False
    while not is_settled:
        is_settled = True
        for n, loc in enumerate(located):
            others = [o for o in located if o is not loc]
            beside = loc.settled.items_beside if loc.settled and loc.settle_again else []
            lost = {item.start for item, is_above in beside if not _stays_beside(item, loc, others, items, full_text, is_above=is_above)}
            if loc.settled and loc.settle_again:  # a number in front of words that become a heading or a bullet is a part of them
                lost |= loc.settled.items_filled & {start for o in others for start in (o.sets_kind_at, o.sets_last_kind_at)}
                lost |= {o.sets_kind_at for o in others if o.leaves_list and o.sets_kind_at == loc.settled.continued_from is not None}
            if lost:
                without[n] = without.get(n, frozenset()) | lost
                settled_again = loc.settle_again(without[n]) if loc.settle_again else loc
                if any(o.kind and _clash(settled_again, o) for o in others):  # then it stays typed
                    settled_again = replace(loc, settle_again=None)
                located[n], is_settled = settled_again, False


def _stays_beside(item: ListItem, loc: _Located, others: list[_Located], items: Collection[ListItem], full_text: str, *, is_above: bool) -> bool:
    """Whether an item of the same list still stands where the new lines of loc join it, right above or below them, once the other changes are made."""
    edge = item.end if is_above else item.start
    # What stands on the other side of deleted lines moves there.
    whole_lines = [o for o in others if o.text_pos is not None and o.starts_line and full_text[o.text_pos : o.text_pos + o.old_len].endswith("\n")]
    deletions = [o for o in whole_lines if o.start < o.end and not o.new_text]
    while gone := next((o for o in deletions if edge == (o.end if is_above else o.start)), None):
        edge = gone.start if is_above else gone.end
    found = next((o for o in items if edge == (o.end if is_above else o.start)), None)
    if found is None or found.list_id != item.list_id or (found.level > 0 and not is_above):
        return False
    for o in others:
        old_breaks = full_text[o.text_pos : o.text_pos + o.old_len].count("\n") if o.text_pos is not None else 0
        new_breaks = o.new_text.count("\n")
        if found.start in (o.sets_kind_at, o.sets_last_kind_at) or (
            old_breaks != new_breaks and (o.start < found.end <= o.end or (not is_above and o.start < found.start < o.end))
        ):
            return False
        comes_after = loc.span_in_order[1] <= o.span_in_order[0]
        is_behind = not loc.is_append and comes_after  # what goes in at the end of loc's place comes after its new lines
        is_between = found.start < o.end < found.end and not is_behind if is_above else comes_after and o.start == o.end <= found.start
        continues_list = is_above and o.build_off_list is not None  # lines without a mark below an item are items too
        if is_between and not is_above and o.start < found.start and o.new_text.partition("\n")[0]:
            return False  # words for the end of loc's last line, which would be written before that line goes in above the item
        if is_between and new_breaks > old_breaks and not continues_list and not (o.settled and o.settled.adds_only_items_of(item.list_id)):
            return False
    return True


def _clash(a: _Located, b: _Located) -> bool:
    """Whether two changes can't both be made.

    A paragraph_kind_set clashes only with what sets its paragraph's kind too, takes away its line break, writes over the one above, splits it,
    or may leave a tab at the start of a new bullet.
    """
    if {a.sets_kind_at, a.sets_last_kind_at} & {b.sets_kind_at, b.sets_last_kind_at} - {None}:
        return True
    if a.row_start is not None and a.row_start == b.row_start:
        return True
    if any(_overlaps(line, (other.start, other.end)) for loc, other in ((a, b), (b, a)) for line in loc.lines_unlinked):
        return True
    if a.start == a.end == b.start == b.end and bool(a.side) != bool(b.side):
        return False  # only the order counts: see span_in_order
    if not a.kind and not b.kind:
        return _overlaps((a.start, a.end), (b.start, b.end))
    kind_set, other = (a, b) if a.kind else (b, a)
    if other.text_pos is None or other.kind or kind_set.sets_kind_at is None:
        return False
    first, line_break = kind_set.sets_kind_at, kind_set.paragraph_end - 1
    # Whole lines above may go. Text in their place, or the rest of a line that loses its break, would come into this paragraph after it has its new kind.
    removes_lines = other.end == first and other.starts_line and not other.new_text
    joins_above = other.start < first <= other.end and not removes_lines
    # New lines may go above the paragraph or below its last words. Anywhere else they split it, and only one part would get the kind.
    goes_above = other.starts_line and other.end <= kind_set.start
    goes_below = other.end == line_break and other.start >= kind_set.found_end
    splits = "\n" in other.new_text and first <= other.start <= line_break and not (goes_above or goes_below)
    # Google deletes the tabs that a paragraph starts with when it makes a bullet, and that is written last. Another change may
    # delete the words in front of this one, so a tab counts anywhere in the paragraph.
    leads_with = other.new_text.rsplit("\n", 1)[-1] or other.next_char
    shows_tab = kind_set.kind == "bullet" and bool(kind_set.requests) and first <= other.start < line_break and leads_with.startswith("\t")
    return joins_above or splits or shows_tab or other.start <= line_break < other.end


def _may_edit_directly(body: list[dict[str, Any]], located: list[_Located]) -> bool:
    # A list item's "- " and a heading's "# " are no longer in new_text, so look for the requests that make them.
    if any("createParagraphBullets" in r or "updateParagraphStyle" in r for o in located for r in o.requests):
        return False
    return may_edit_header_directly(body, [(o.start, o.end, o.new_text) for o in located])


def _find_names_below_words(find_names: NameFinder, *, is_heading: bool) -> NameFinder:
    """The finder for lines whose first goes on with a paragraph that another change makes a heading, or no heading any more."""
    return lambda text, links, in_headings: find_names(text, links, {*in_headings, 0} if is_heading else {*in_headings} - {0})


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs doc_change_list_apply --help\n")
    sys.exit(2)
