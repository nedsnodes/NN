"""Apply a doc_change_list to Google Docs in one call per doc: read once, locate, write once, verify.

Each change is one of:
  {"op": "replace", "find": TEXT, "text": NEW_TEXT, "occurrence": N?}   (NEW_TEXT "" deletes)
  {"op": "insert_after", "find": TEXT, "text": NEW_TEXT, "occurrence": N?, "ends_list": bool?}   (ends_list: below a list item, new lines without "- " are normal text)
  {"op": "insert_before", "find": TEXT, "text": NEW_TEXT, "occurrence": N?, "ends_list": bool?}   (ends_list as for insert_after; whole lines before the first words of a paragraph end with a line break)
  {"op": "paragraph_kind_set", "find": TEXT, "kind": "h1".."h6" | "bullet" | "normal_text", "occurrence": N?}   (changes no words)
  {"op": "append", "text": NEW_TEXT}
  {"op": "comment", "find": TEXT, "text": COMMENT, "occurrence": N?}
  {"op": "reply", "comment_id" | "suggestion_id": ID, "text": REPLY, "resolve": bool?}   (resolve only a thread an agent started)
  {"op": "table_row_insert", "find": TEXT_IN_A_ROW, "cells": [CELL_TEXT, ...], "occurrence": N?}  (new row below that row)
  {"op": "table_row_delete", "row_key": FIRST_CELL} or {"op": "table_row_delete", "cells": [CELL, ...]}, the texts of the whole row   (not a table's first row, or a row with a person's open comment or suggestion; the result has its cells)
  {"op": "table_cell_set", "row_key": FIRST_CELL, "column": HEADER, "text": NEW, "expect": OLD?}  (compare-and-swap with expect)
  {"op": "note_answer", "comment_id": ID, "last_message_time": TIME, "suggestion_ids": [ID, ...]}   (these suggestions answer the comment; see suggestion_answers_note)
A change of the text may have "answers_comment": COMMENT_ID and "last_message_time": TIME, which notes the suggestion that it makes as the comment's answer.
Each may name its doc with "doc" (ID or URL); changes are grouped into one write per doc, or
two when a #suggest doc gets both suggestions and header edits (see apply_doc_changes).

Every change is located against the same read. A change that can't be placed safely (text not found,
found several times with no occurrence given, touching a pending suggestion or another change in the
batch) is refused and reported; the rest go out in one documents.batchUpdate pinned to the read's
revision, so nothing lands on text the tool did not see. The doc is then re-read and compared with the
text the plan predicts, and each new bullet, numbered item and heading is looked for. That confirms every
change and returns each edited paragraph, so the caller needs no separate verify read.
"""

from __future__ import annotations

import functools
import sys
from collections.abc import Collection
from typing import Any, NamedTuple

from nn_gdocs.build_thread_requests__common import reply_refusal_reason
from nn_gdocs.cold_read_check import cold_read_line
from nn_gdocs.doc_and_folder_ids__common import doc_url, extract_doc_and_tab, is_doc_title
from nn_gdocs.doc_body_elements__common import select_tab
from nn_gdocs.doc_change_parts__common import _overlaps
from nn_gdocs.doc_header_edit import is_calling_agent_settled, is_header_only
from nn_gdocs.doc_header_lines__common import CHECK_FOR_PAC, ChangeMode, resolve_write_mode
from nn_gdocs.doc_name_links import CodeFontVerdict, DocNameLinker
from nn_gdocs.doc_paragraph_place__common import paragraph_at
from nn_gdocs.doc_text_index import _all_positions, _build_char_index_map_with_links, find_text_range
from nn_gdocs.find_new_suggestions__common import _ids_in, _NewSuggestions, _visible_text
from nn_gdocs.google_docs_client import (
    FOUND_DOC_FIELDS,
    GoogleDocsClient,
    agent_account_matcher,
    doc_name_linker,
    is_thread_of_a_person,
    note_found_by_title,
    thread_settle_refusals,
)
from nn_gdocs.new_line_kinds import LineWithoutKind, lines_without_kind, missing_kinds_warning
from nn_gdocs.nn_agents_config import nn_folder
from nn_gdocs.nn_gdocs_errors import ApiNotFoundError, FileHomeRefusedError, RevisionConflictError, TargetNotFoundError, WriteUnconfirmedError
from nn_gdocs.notified_agents import asks_something, note_calling_agent
from nn_gdocs.numbered_lines import ListItem, list_items
from nn_gdocs.page_words__common import PageBeforeChange, TextEdit, WordChange, count_words, words_replaced
from nn_gdocs.pages_kept_elsewhere import read_pages_kept_elsewhere, revision_of, with_page_file_if_there
from nn_gdocs.pages_with_file_as_home import page_list_warnings, read_why_text_stays, refuse_if_home_is_file
from nn_gdocs.plan_doc_changes__common import ChangesPlan, changes_text, plan_doc_changes
from nn_gdocs.suggestion_answers_note import NOTE_ANSWER, CheckedAnswers, answers_a_comment, check_answers, note_answers
from nn_gdocs.write_mode__common import how_to_change

WAITS_FOR_USER = "waits_for_user"  # in a doc's result only until apply_doc_change_list has seen it
_PARAGRAPH_CLIP = 240
AFTER_REFUSALS = (
    "Don't send a change again whose status is applied. Do with each refused change what its reason says: "
    "if that is to correct it, send only the corrected ones in the next call."
)


def _paragraph_at(text: str, pos: int) -> str:
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    para = text[start : end if end != -1 else len(text)]
    return para if len(para) <= _PARAGRAPH_CLIP else para[:_PARAGRAPH_CLIP] + "…"


def _find_landed(expected: str, after: str, pos: int, new_text: str) -> int | None:
    """Return where the edit planned at pos in expected sits in after, or None if after doesn't show it.

    Another writer's edit higher up moves it, so its whole paragraph is looked for. An older copy of the same paragraph
    elsewhere doesn't count: after must hold as many copies as expected does.
    """
    if new_text and after[pos : pos + len(new_text)] == new_text:
        return pos
    if not new_text and _paragraph_at(after, pos) == _paragraph_at(expected, pos):
        return pos
    # Text that starts or ends with a line break leaves the paragraph beyond that break untouched, so that one isn't checked.
    line_start = expected.rfind("\n", 0, pos) + 1
    start = pos + 1 if new_text.startswith("\n") and pos > line_start else line_start
    ends_line = new_text.endswith("\n") and new_text.strip("\n")
    end = pos + len(new_text) - 1 if ends_line else expected.find("\n", pos + len(new_text))
    paragraph = expected[start : end if end != -1 else len(expected)]
    if not paragraph.strip() and end != -1:  # a cleared paragraph is only a blank line, so look for it with the line below it
        next_end = expected.find("\n", end + 1)
        paragraph = expected[start : next_end if next_end != -1 else len(expected)]
    line = f"\n{paragraph}\n"  # whole lines only, so a line that still has words the edit removed doesn't count
    copies = _all_positions(f"\n{after}\n", line) if paragraph else []
    if not copies or len(copies) < len(_all_positions(f"\n{expected}\n", line)):
        return None
    return min((max(copy + pos - start, 0) for copy in copies), key=lambda found: abs(found - pos))


def _lines_are_back(old_text: str, new_text: str, expected: str, after: str) -> bool:
    """Whether a change only deleted whole lines, such as a table row, and after still has them.

    The place itself doesn't show it, because the line below the deleted ones is there either way.
    after must hold more copies than expected does: the same list may add the lines again elsewhere, to move them.
    """
    if new_text or not old_text.strip() or not old_text.endswith("\n"):
        return False
    lines = f"\n{old_text}"
    return len(_all_positions(f"\n{after}", lines)) > len(_all_positions(f"\n{expected}", lines))


def _predict_text(plan: ChangesPlan) -> tuple[str, dict[int, int]]:
    """Apply the plan's text edits to the read's visible text; return it and each change's position in it."""
    # On a tie the insert (old_len 0) comes first: the write order puts an insert at X before a replace starting at X.
    edits = sorted((o for o in plan.located if o.text_pos is not None), key=lambda o: (o.text_pos or 0, o.old_len, bool(o.kind), o.side))
    text, shift, where = plan.visible_text, 0, {}
    for o in edits:
        pos = (o.text_pos or 0) + shift
        text = text[:pos] + o.new_text + text[pos + o.old_len :]
        for i in o.indices:
            where[i] = pos
        shift += len(o.new_text) - o.old_len
    return text, where


def _pos_after(plan: ChangesPlan, pos: int) -> int:
    """Where the character at pos in the visible text stands after the plan's edits."""
    return pos + sum(len(o.new_text) - o.old_len for o in plan.located if o.text_pos is not None and o.text_pos + o.old_len <= pos)


def _reason(result: dict[str, Any]) -> str:
    return f"change {result['index']} ({result['op']}): {result['status']}: {result['reason']}"


def _outcome(results: list[dict[str, Any]], *, written: bool) -> tuple[str, list[str]]:
    """Return the output_state for these per-change results, and why any were refused."""
    refused = [r for r in results if r["status"] not in ("applied", "would_apply", "unverified")]
    if not refused and not any(r["status"] == "unverified" for r in results):
        state = "applied"
    else:
        state = "refused" if len(refused) == len(results) else "partly_applied"
    reasons = [_reason(r) for r in refused]
    if refused and (written or not any(r["status"] == "not_written" for r in refused)):  # a note that Drive didn't confirm may be there
        reasons.append(AFTER_REFUSALS if written else "Nothing was written.")
    return state, reasons


def _settle_waiting(client: GoogleDocsClient, results: list[dict[str, Any]]) -> None:
    """Take the marks out that the calling agent now waits for the user, and note it once in each doc where it does, after all writes."""
    last: dict[str, int] = {}
    waits: set[str] = set()
    for n, result in enumerate(results):
        if WAITS_FOR_USER in result:
            last[result["document_id"]] = n
            if result.pop(WAITS_FOR_USER):
                waits.add(result["document_id"])
    for doc_id in waits:
        results[last[doc_id]] = note_calling_agent(client, results[last[doc_id]])


_ANSWERS = "answers"  # in a result until apply_doc_changes has noted which suggestions answer which comments
_WORDS = "words"  # in a result until apply_doc_changes makes page_words and page_growth of it


class _WordsOfWrite(NamedTuple):
    page: PageBeforeChange
    change: WordChange
    edits: list[TextEdit]


def _word_change(change: dict[str, Any], *, row: list[str] | None = None, old_text: str = "") -> WordChange:
    """The words that one change adds and removes: those of its texts as they were given, and of the row or cell that it takes them from."""
    match change["op"]:
        case "table_row_insert":
            return WordChange(added=sum(map(count_words, change["cells"])))
        case "table_row_delete":
            return WordChange(removed=sum(map(count_words, row or [])))
        case "table_cell_set":
            return words_replaced(old_text, change["text"])
        case "replace":
            return words_replaced(change["find"], change["text"])
        case "insert_after" | "insert_before" | "append":
            return WordChange(added=count_words(change["text"]))
    return WordChange()


def _with_page_words(result: dict[str, Any], *others: dict[str, Any], given: WordChange | None) -> dict[str, Any]:
    """The result with page_words and page_growth, if they apply, for the words of its write and of the ``others``. ``given`` counts in place of theirs."""
    page, change, edits = result[_WORDS]
    for other in others:
        change, edits = change.plus(other[_WORDS].change), [*edits, *other[_WORDS].edits]
    kept = {key: value for key, value in result.items() if key != _WORDS}
    return {**kept, **page.fields(given or change, edits)} if result["changed"] else kept


def _with_answers_noted(
    client: GoogleDocsClient, result: dict[str, Any], changes: dict[int, dict[str, Any]], *, dry_run: bool, header_failed: bool
) -> dict[str, Any]:
    """The result after the notes of which suggestion answers which comment. ``changes`` has each change by its index in the result."""
    checked: CheckedAnswers = result[_ANSWERS]
    result = {key: value for key, value in result.items() if key != _ANSWERS}
    results = result["changes"]
    noted = note_answers(client, result["document_id"], results, changes, checked, write_mode=result["write_mode"], dry_run=dry_run)
    result |= {"changed": result["changed"] or noted.has_changed, "warnings": [*result["warnings"], *noted.warnings]}
    ops = {res["op"] for res in results}
    if ops == {NOTE_ANSWER}:
        result |= {"write_mode": "COMMENT", "mode_reason": "note_answer changes nothing in the doc"}
    if header_failed:  # the state and the reasons say already what to do about the header
        result["reasons"] = [
            *result["reasons"],
            *(_reason(r) for r in results if r["op"] == NOTE_ANSWER and "reason" in r and _reason(r) not in result["reasons"]),
        ]
    elif NOTE_ANSWER in ops:
        result["output_state"], result["reasons"] = _outcome(results, written=result["changed"] and not dry_run)
    return result


def _needs_page_lists(change: dict[str, Any]) -> bool:
    return changes_text(change) or change.get("op") == "comment"


def _needs_comments(changes: list[dict[str, Any]]) -> bool:
    return any(change.get("op") == "table_row_delete" or answers_a_comment(change) for change in changes)


def _conflict(doc_id: str, raw: dict[str, Any] | None = None) -> RevisionConflictError:
    if raw is not None and not raw.get("revisionId"):
        why = "Google gives this account no revision ID of it, as for an account that may not edit the doc, so nothing was written. Use an account that may."
        return RevisionConflictError(f"Doc {doc_id} can't be checked against the expected revision: {why}")
    return RevisionConflictError(
        f"Doc {doc_id} is no longer at the expected revision, so nothing was written. Search or read it again, and make the list anew."
    )


def _check_revision(doc_id: str, raw: dict[str, Any], expected_revision_id: str | None) -> None:
    if expected_revision_id is not None and (not raw.get("revisionId") or revision_of(raw) != expected_revision_id):
        raise _conflict(doc_id, raw)


def _apply_in_one_mode(
    client: GoogleDocsClient,
    doc_id: str,
    changes: list[dict[str, Any]],
    *,
    raw: dict[str, Any] | None,
    mode: ChangeMode,
    header_only: bool,
    tab_id: str | None,
    tab_id_only: bool,
    dry_run: bool,
    index_map: list[int],
    resolve_refusals: dict[str, str],
    threads_of_people: Collection[str],
    names: DocNameLinker,
    why_text_stays: str | None = None,
    is_kept_elsewhere: bool = False,
    expected_revision_id: str | None = None,
) -> dict[str, Any]:
    """Read (unless raw is given), plan, write once (pinned to the read's revision; one re-plan if another writer got in first), verify.

    With expected_revision_id, a doc at another revision is a conflict at once, and revision_id in the result is the one that the write itself gave:
    the read that verifies it may see a later change.
    """
    for attempt in (1, 2):
        if raw is None or attempt == 2:
            raw = with_page_file_if_there(client.get_raw_doc(doc_id, include_comments=_needs_comments(changes)))
        _check_revision(doc_id, raw, expected_revision_id)
        answers = check_answers(raw, changes)
        plan = plan_doc_changes(
            raw,
            changes,
            mode=mode,
            tab_id=tab_id,
            tab_id_only=tab_id_only,
            header_only=header_only,
            index_map=index_map,
            resolve_refusals=resolve_refusals,
            threads_of_people=threads_of_people,
            why_text_stays=why_text_stays,
            is_kept_elsewhere=is_kept_elsewhere,
            invalid_answers=answers.invalid,
            names=names,
        )
        if dry_run or not plan.requests:
            break
        payload = {"requests": plan.requests, "writeControl": {"writeMode": plan.write_mode, "requiredRevisionId": plan.revision_id}}
        try:
            write_result = client.batch_update(doc_id, payload)
            break
        except ApiNotFoundError as exc:
            threads = [c.get("comment_id") or c.get("suggestion_id") for c in changes if c.get("op") == "reply"]
            if not threads:
                raise
            raise ApiNotFoundError(
                f"Doc {doc_id} was read but Google refused the write as not found, so a reply's thread ID is probably wrong "
                f"(this batch replies to {', '.join(map(str, threads))}); nothing from this batch was written. Read the doc "
                "with include_comments to get the right IDs, then send the batch again."
            ) from exc
        except RevisionConflictError:
            if expected_revision_id is not None:
                raise _conflict(doc_id) from None
            if attempt == 2:
                raise RevisionConflictError(
                    f"Doc {doc_id} changed between read and write twice in a row; nothing from this batch was written. "
                    "Someone else is probably editing it. Read the doc again and redo the list for its new text before you resend; after three refusals, stop and say so."
                ) from None

    written = not dry_run and bool(plan.requests)
    read_revision = new_revision = revision_of(raw)
    warnings: list[str] = []
    is_as_planned = True
    expected, where = _predict_text(plan)
    after_text = expected
    reread_failed = False
    latest = raw
    if written:
        revision_after_write = revision_of({**raw, "revisionId": write_result.revision_id})  # with the page's file as it was read, not as it is by now
        try:
            after = client.get_raw_doc(doc_id, include_comments=False)
            after_text = _visible_text(after, tab_id, tab_id_only, skip_insertions=plan.write_mode == "EDIT")
        except Exception as exc:  # noqa: BLE001 - the write already landed, so the caller must hear that, not only this error
            reread_failed = True
            new_revision = revision_after_write
            warnings.append(
                f"The write went through, but the read to check it failed ({type(exc).__name__}: {' '.join(str(exc).split())}); "
                "read the doc before sending any of these changes again, or they may be made twice."
            )
        else:
            new_revision = revision_of({**raw, "revisionId": after.get("revisionId")}) or new_revision if expected_revision_id is None else revision_after_write
            latest = after
    whole_doc_matches = after_text == expected
    suggestions: _NewSuggestions | None = None
    if written and not reread_failed and plan.write_mode == "SUGGEST":
        suggestions = _NewSuggestions.read(*(select_tab(doc, tab_id=tab_id, id_only=tab_id_only)[0] for doc in (raw, latest)))
    if written and not reread_failed:
        new_body = select_tab(latest, tab_id=tab_id, id_only=tab_id_only)[0].get("body", {}).get("content", [])
        _, char_starts, char_ends, *_ = _build_char_index_map_with_links(new_body, skip_suggested_insertions=plan.write_mode == "EDIT")
    items_now: list[ListItem] | None = None
    numbers_now: dict[int, dict[int, int]] = {}
    edits_by_index = {i: o for o in plan.located for i in o.indices}
    is_suggested = plan.write_mode == "SUGGEST" and any(o.requests for o in plan.located if o.text_pos is not None)
    has_asked = any(
        r["status"] == "would_apply" and r["op"] in ("comment", "reply") and asks_something(str(changes[r["index"]].get("text") or "")) for r in plan.results
    )
    words = _WordsOfWrite(PageBeforeChange(raw, tab_id, tab_id_only), WordChange(), [])
    for res in plan.results:
        local = res["index"]
        res["index"] = index_map[local]
        if res["status"] != "would_apply":
            continue
        res["status"] = "would_apply" if dry_run else "applied"
        loc = edits_by_index.get(local)
        if loc is not None and loc.text_pos is not None and loc.requests:
            old_text = plan.visible_text[loc.text_pos : loc.text_pos + loc.old_len]
            word_change = _word_change(changes[local], row=loc.cells, old_text=old_text)
            words = _WordsOfWrite(words.page, words.change.plus(word_change), [*words.edits, TextEdit(loc.start, loc.end, loc.new_text)])
        if loc is None or loc.text_pos is None:
            continue
        if reread_failed:
            res["status"] = "unverified"
            continue
        pos = where[local]
        found = pos if whole_doc_matches else _find_landed(expected, after_text, pos, loc.new_text)
        if not whole_doc_matches and _lines_are_back(plan.visible_text[loc.text_pos : loc.text_pos + loc.old_len], loc.new_text, expected, after_text):
            found = None
        missing: list[LineWithoutKind] = []
        if found is not None and loc.requests and written and found < len(char_starts):
            missing = lines_without_kind(loc, select_tab(latest, tab_id=tab_id, id_only=tab_id_only)[0], char_starts[found], plan.write_mode)
        if found is not None and loc.kind and loc.requests and written:
            at = char_starts[found] if found < len(char_starts) else -1
            ids = suggestions.ids_of_restyled([(at, at + 1)]) if suggestions else set()
            if not (ids or missing) and paragraph_at(latest, at, tab_id=tab_id, tab_id_only=tab_id_only).kind != loc.kind:
                missing = [LineWithoutKind(_paragraph_at(after_text, found)[:60].rstrip(), loc.kind)]
            if suggestions:  # a paragraph that a suggested line break ends has the new style already, as part of that suggestion
                paragraph_end = paragraph_at(latest, at, tab_id=tab_id, tab_id_only=tab_id_only).paragraph_end
                ids = ids or {sid for start, end, new in suggestions.runs if start < paragraph_end <= end for sid in new}
                res["suggestion_ids"] = sorted(ids)
        if found is not None and written and loc.settled and loc.settled.counted:
            if items_now is None:
                items_now = list_items(latest, tab_id=tab_id, tab_id_only=tab_id_only)
            line_starts = [found, *(found + n + 1 for n, char in enumerate(loc.new_text) if char == "\n")]
            at_lines = {line.line: char_starts[at] for line in loc.settled.counted if (at := line_starts[line.line]) < len(char_starts)}
            numbers_now[loc.indices[0]] = {n: item.number for n, at in at_lines.items() for item in items_now if item.start <= at < item.end and item.number}
        if found is not None:
            if loc.cells is None:  # where a row was deleted, the next row's text would be taken for it
                res["paragraph"] = _paragraph_at(after_text, found + len(loc.new_text) - len(loc.new_text.lstrip("\n")))
            if suggestions and loc.requests and found < len(char_starts) and not loc.kind:
                ids = suggestions.ids_of(loc, found, char_starts, char_ends)
                if loc.links_off:
                    old_body = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)[0].get("body", {}).get("content", [])
                    _, old_starts, *_ = _build_char_index_map_with_links(old_body)
                    starts = [old_starts.index(request["updateTextStyle"]["range"]["startIndex"]) for request in loc.links_off]
                    now = [_pos_after(plan, start) + found - pos for start in starts]  # another writer's edit can have moved the change
                    ids |= _ids_in(suggestions.text_styles, [(char_starts[at], char_starts[at] + 1) for at in now if 0 <= at < len(char_starts)])
                verdict = changes[local].get("code_font_verdict")
                if isinstance(verdict, CodeFontVerdict) and verdict.staying:  # the words that stay are in front of the new text or behind it
                    ends = (char_starts[found], char_starts[min(found + len(loc.new_text), len(char_starts) - 1)])
                    first, last = (paragraph_at(latest, at, tab_id=tab_id, tab_id_only=tab_id_only) for at in ends)
                    ids |= _ids_in(suggestions.text_styles, [(first.paragraph_start, last.paragraph_end)])
                res["suggestion_ids"] = sorted(ids)
            if missing:
                res["status"] = "unverified"
                warnings.append(missing_kinds_warning(res["index"], missing, may_set_kind=plan.write_mode == "EDIT" and not loc.kind))
        else:
            res["status"] = "unverified"
            is_as_planned = False
            warnings.append(
                f"change {res['index']}: the write went through but the re-read differs from the plan there; read the doc around it before retrying"
            )
    if written and not whole_doc_matches and is_as_planned and not reread_failed:
        warnings.append("The re-read differs from the planned text outside these changes; another writer may have edited the doc at the same time.")

    font_tab = tab_id and select_tab(raw, tab_id=tab_id, id_only=tab_id_only)[1]  # a title can hold spaces
    font_warnings = dict.fromkeys(loc.font.warning(client.account, doc_id, font_tab, plan.write_mode, dry_run=dry_run) for loc in plan.located if loc.font)
    warnings += [*plan.number_warnings(numbers_now), *font_warnings]
    state, reasons = _outcome(plan.results, written=written)
    return {
        "output_state": state,
        "how_to_change": how_to_change(latest, tab_id, tab_id_only),
        "changed": written or (dry_run and bool(plan.requests)),
        "dry_run": dry_run,
        "document_id": doc_id,
        "url": doc_url(doc_id),
        "write_mode": plan.write_mode,
        "mode_reason": plan.mode_reason,
        "read_revision_id": read_revision,
        "revision_id": new_revision,
        "changes": plan.results,
        "reasons": reasons,
        "warnings": warnings,
        "cold_read": cold_read_line(latest),
        _WORDS: words,
        _ANSWERS: answers,
        WAITS_FOR_USER: written and (is_suggested or has_asked) and not is_calling_agent_settled(latest),
    }


def _header_edit_indices(raw: dict[str, Any], changes: list[dict[str, Any]], tab_id: str | None, tab_id_only: bool) -> list[int]:
    """Return which changes to make directly on a #suggest doc: those to its header alone, found at the same place in either mode.

    Comments on the header go with them, so one that overlaps a header edit is refused as in any other list.
    """
    body = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)[0].get("body", {}).get("content", [])
    direct, comments = [], []
    for i, change in enumerate(changes):
        if change.get("op") not in ("replace", "insert_after", "insert_before", "comment"):
            continue
        as_edit = plan_doc_changes(raw, [change], mode="edit", tab_id=tab_id, tab_id_only=tab_id_only, header_only=True)
        spot = [(o.start, o.end) for o in as_edit.located]
        if not spot or not is_header_only(body, *spot[0], ""):
            continue
        as_suggestion = plan_doc_changes(raw, [change], mode="suggest", tab_id=tab_id, tab_id_only=tab_id_only)
        if spot == [(o.start, o.end) for o in as_suggestion.located]:
            (comments if change["op"] == "comment" else direct).append(i)
    return sorted(direct + comments) if direct else []


def _loses_its_place(raw: dict[str, Any], change: dict[str, Any], removed: list[tuple[int, int]], tab_id: str | None, tab_id_only: bool) -> bool:
    """Whether suggestions that remove these spans hide the words that a header edit looks for, or end just where it inserts."""
    found = find_text_range(
        raw, change["find"], occurrence=change.get("occurrence") or 1, tab_id=tab_id, tab_id_only=tab_id_only, skip_suggested_insertions=True
    )
    words = (found.start_index, found.end_index)
    is_before = change["op"] == "insert_before"
    return any(_overlaps(words, span) or (is_before and span[1] == words[0]) for span in removed)


def apply_doc_changes(
    client: GoogleDocsClient,
    doc_id_or_url: str,
    changes: list[dict[str, Any]],
    *,
    mode: ChangeMode = "auto",
    tab_id: str | None = None,
    dry_run: bool = False,
    index_map: list[int] | None = None,
    expected_revision_id: str | None = None,
    word_change: WordChange | None = None,
    from_home_file: bool = False,
) -> dict[str, Any]:
    """Apply one doc's changes in one pinned write, or in two when a #suggest doc gets both suggestions and header edits.

    Google takes one write mode per write. The suggestions go first, and the header edits are then found again. A pending
    suggestion can hide a match of a header edit's find text, so a change to a later match (occurrence 2 or more) becomes a
    suggestion too when others in the list change text, and so does one whose own words another suggestion removes. index_map[i] is change i's position in the caller's own list, so every result and
    message uses the caller's numbering. With expected_revision_id, nothing is
    written unless the doc is still at that revision, and the second write only if it is at the one that the first gave. word_change is what the
    changes add and remove in all, if the caller knows it better than the single changes show.
    """
    if not isinstance(changes, list) or not changes:
        raise ValueError("changes must be a non-empty list of change objects.")
    doc_id, tab, tab_id_only = client._resolve_doc_and_tab(doc_id_or_url, tab_id)
    index_map = index_map or list(range(len(changes)))
    why_text_stays: str | None = None
    is_kept_elsewhere = False
    if from_home_file:
        refuse_if_home_is_file(doc_id, from_home_file=True)
    elif any(map(_needs_page_lists, changes)):
        if kept := read_pages_kept_elsewhere().get(doc_id):
            why_text_stays, is_kept_elsewhere = kept.why_doc_stays, True
        elif any(map(changes_text, changes)):
            why_text_stays = read_why_text_stays(doc_id)
    to_resolve = [str(c["comment_id"]) for c in changes if c.get("op") == "reply" and c.get("resolve") and c.get("comment_id")]
    refusable = {
        str(c.get("comment_id") or c.get("suggestion_id")) for c in changes if c.get("op") == "reply" and reply_refusal_reason(str(c.get("text") or ""))
    }
    raw = with_page_file_if_there(client.get_raw_doc(doc_id, include_comments=bool(to_resolve or refusable) or _needs_comments(changes)))
    _check_revision(doc_id, raw, expected_revision_id)
    resolve_refusals = thread_settle_refusals(raw, comment_ids=to_resolve)
    reply_warnings: list[str] = []
    threads_of_people = {thread for thread in sorted(refusable) if is_thread_of_a_person(raw, thread, reply_warnings)}
    names = doc_name_linker(client, doc_id=doc_id, doc_title=str(raw.get("title") or ""))

    def finish(result: dict[str, Any], *others: dict[str, Any], header_failed: bool = False) -> dict[str, Any]:
        noted = _with_answers_noted(client, result, dict(zip(index_map, changes, strict=True)), dry_run=dry_run, header_failed=header_failed)
        warned = {**noted, "warnings": [*noted["warnings"], *names.warnings, *reply_warnings, *page_list_warnings()]}
        return _with_page_words(warned, *others, given=word_change)

    def run(picked: list[int], *, header_only: bool, first: bool, expected: str | None = expected_revision_id) -> dict[str, Any]:
        return _apply_in_one_mode(
            client,
            doc_id,
            [changes[i] for i in picked],
            raw=raw if first or dry_run else None,
            mode="edit" if header_only else mode,
            header_only=header_only,
            tab_id=tab,
            tab_id_only=tab_id_only,
            dry_run=dry_run,
            index_map=[index_map[i] for i in picked],
            resolve_refusals=resolve_refusals,
            threads_of_people=threads_of_people,
            names=names,
            why_text_stays=why_text_stays,
            is_kept_elsewhere=is_kept_elsewhere,
            expected_revision_id=expected,
        )

    everything = list(range(len(changes)))
    direct = (
        _header_edit_indices(raw, changes, tab, tab_id_only)
        if mode == "auto" and not why_text_stays and resolve_write_mode(raw, mode, tab, tab_id_only)[0] == "SUGGEST"
        else []
    )
    if not direct:
        return finish(run(everything, header_only=False, first=True))
    while True:
        rest = [i for i in everything if i not in direct]
        # The same plan as the first write's: if that write changes text, a numbered match may move before the header edits are placed.
        first_write = plan_doc_changes(raw, [changes[i] for i in rest], mode="suggest", tab_id=tab, tab_id_only=tab_id_only)
        writes = [o for o in first_write.located if o.requests and changes[rest[o.indices[0]]]["op"] not in ("comment", "paragraph_kind_set")]
        removed = [(o.start, o.end) for o in writes if o.start < o.end]
        still_direct = [
            i for i in direct if not (writes and (changes[i].get("occurrence") or 1) > 1) and not _loses_its_place(raw, changes[i], removed, tab, tab_id_only)
        ]
        if still_direct == direct:
            break
        direct = still_direct  # a change that joins the suggestions may remove text too, so look again
    if all(changes[i]["op"] == "comment" for i in direct):
        return finish(run(everything, header_only=False, first=True))
    if all(changes[i].get("op") in ("reply", NOTE_ANSWER) for i in rest):  # these are the same in either mode, so they need no write of their own
        return finish(run(everything, header_only=True, first=True))

    suggested = run(rest, header_only=False, first=True)
    failure, conflict = "", False
    try:
        edited = run(direct, header_only=True, first=False, expected=None if expected_revision_id is None else suggested["revision_id"] or "")
    except Exception as exc:
        if not suggested["changed"]:
            raise
        status = "unverified" if isinstance(exc, WriteUnconfirmedError) else "not_written"
        conflict = isinstance(exc, RevisionConflictError)
        why = "the doc kept changing under the write" if conflict else f"{type(exc).__name__}: {' '.join(str(exc).split())}"
        failed = [{"index": index_map[i], "op": changes[i]["op"], "status": status, "reason": why} for i in direct]
        may_have_landed = [_word_change(changes[i]) for i in direct] if status == "unverified" else []
        words = _WordsOfWrite(suggested[_WORDS].page, functools.reduce(WordChange.plus, may_have_landed, WordChange()), [])
        edited = {"changed": False, "changes": failed, "warnings": [], _WORDS: words}
        failure = f"The header edits failed after the rest of the list was written ({why}). Never send the whole list again: send only the header edits"
        failure += ", after reading the doc to see whether they landed." if status == "unverified" else "."
        failure += " Read or search the doc again first, because their occurrence numbers may have changed." if expected_revision_id is not None else ""
    for part in (suggested, edited):
        for res in part["changes"]:
            res["write_mode"] = part.get("write_mode", "EDIT")
    results = sorted([*suggested["changes"], *edited["changes"]], key=lambda r: r["index"])
    changed = suggested["changed"] or edited["changed"]
    state, reasons = _outcome(results, written=changed and not dry_run)
    if failure:
        state, reasons = state if conflict else "error", [failure, *(r for r in suggested["reasons"][:-1])]
    latest = suggested if failure else edited
    mixed = {
        **suggested,
        "cold_read": latest["cold_read"],
        "output_state": state,
        "changed": changed,
        "write_mode": "MIXED",
        "mode_reason": f"the doc's header carries #suggest, so changes to its text are suggestions and changes to its header alone are direct edits. {CHECK_FOR_PAC}",
        "revision_id": edited.get("revision_id", suggested["revision_id"]),
        "changes": results,
        "reasons": reasons,
        "warnings": [*suggested["warnings"], *edited["warnings"]],
        WAITS_FOR_USER: suggested[WAITS_FOR_USER] or edited.get(WAITS_FOR_USER, False),
    }
    return finish(mixed, edited, header_failed=bool(failure))


def _find_docs_by_title(client: GoogleDocsClient, doc_refs: list[str]) -> dict[str, tuple[str, str] | ValueError]:
    """(ID, title) for each doc that is named by its exact title, or why it can't be found."""
    folder = nn_folder()
    found: dict[str, tuple[str, str] | ValueError] = {}
    for ref in dict.fromkeys(doc_refs):
        if not is_doc_title(ref, folder):
            continue
        try:
            doc_id, title = client.resolve_doc_title(ref, folder)
            found[ref] = (doc_id, str(title))
        except ValueError as exc:
            found[ref] = exc
    return found


def apply_doc_change_list(
    client: GoogleDocsClient,
    changes: list[dict[str, Any]],
    *,
    default_doc: str | None = None,
    mode: ChangeMode = "auto",
    tab_id: str | None = None,
    dry_run: bool = False,
    expected_revision_id: str | None = None,
    word_change: WordChange | None = None,
    from_home_file: bool = False,
) -> dict[str, Any]:
    """Apply a doc_change_list that may span several docs: group by each change's "doc" (else default_doc), one batch per doc.

    A doc is an ID, a URL or an exact title. One doc returns that doc's result unchanged. Several docs return {"output_state", "docs": [...]}, where each change's
    "index" is its position in the caller's list. A doc that fails is reported and the other docs still run. "changed" is None
    where a write may or may not have landed. For word_change, which goes only with one doc, see apply_doc_changes.
    """
    if not isinstance(changes, list) or not changes or not all(isinstance(c, dict) for c in changes):
        raise ValueError("changes must be a non-empty list of change objects.")
    if any(answers_a_comment(change) for change in changes):
        agent_account_matcher()  # if the agent accounts can't be looked up, that is an error before anything is written in any of the docs
    refs = [str(change.get("doc") or default_doc or "") for change in changes]
    if "" in refs:
        raise ValueError(f'change {refs.index("")} names no doc; give it a "doc" field or pass the doc argument.')
    if from_home_file or any(map(_needs_page_lists, changes)):  # a list that can't be used is an error before anything is written in any of the docs
        read_pages_kept_elsewhere()
    if from_home_file or any(map(changes_text, changes)):
        read_why_text_stays("")
    by_title = _find_docs_by_title(client, refs)
    groups: dict[tuple[str, str | None], tuple[str, list[int]]] = {}  # (doc ID, URL tab) -> (doc as first given, or its ID, and indices)
    titles: dict[tuple[str, str | None], str] = {}
    not_found: dict[tuple[str, str | None], ValueError] = {}
    for i, ref in enumerate(refs):
        match by_title.get(ref):
            case ValueError() as why:
                doc, key = ref, (ref, None)
                not_found[key] = why
            case (doc, title):
                key = (doc, None)
                titles[key] = title
            case _:
                doc, key = ref, extract_doc_and_tab(ref)
        groups.setdefault(key, (doc, []))[1].append(i)
    if expected_revision_id is not None and not expected_revision_id.strip():
        raise ValueError(
            "--expected-revision-id is empty, so there is nothing to check the doc against, and nothing was written. "
            "Give the doc's revision_id from a read, or leave the option out to write without that check."
        )
    if expected_revision_id is not None and len(groups) > 1:
        raise ValueError("the expected revision ID is one doc's, but the list has changes to more than one doc or tab.")
    if len(groups) == 1:
        ((key, (doc, _)),) = groups.items()
        if key in not_found:
            raise not_found[key]
        if key in titles:
            note_found_by_title(titles[key], key[0])
        docs = [
            apply_doc_changes(
                client,
                doc,
                changes,
                mode=mode,
                tab_id=tab_id,
                dry_run=dry_run,
                expected_revision_id=expected_revision_id,
                word_change=word_change,
                from_home_file=from_home_file,
            )
        ]
        _settle_waiting(client, docs)
        return docs[0]

    docs = []
    for key, (doc, indices) in groups.items():
        doc_id = None if key in not_found else key[0]
        try:
            if key in not_found:
                raise not_found[key]
            out = apply_doc_changes(
                client, doc, [changes[i] for i in indices], mode=mode, tab_id=tab_id, dry_run=dry_run, index_map=indices, from_home_file=from_home_file
            )
        except (TargetNotFoundError, ApiNotFoundError) as exc:
            out = {"output_state": "not_found", "changed": False, "document_id": doc_id, "reasons": [" ".join(str(exc).split())], "warnings": []}
        except RevisionConflictError as exc:
            out = {"output_state": "conflict", "changed": False, "document_id": doc_id, "reasons": [" ".join(str(exc).split())], "warnings": []}
        except FileHomeRefusedError as exc:
            out = {"output_state": "refused", "changed": False, "document_id": doc_id, "reasons": [str(exc)], "warnings": []}
        except WriteUnconfirmedError as exc:
            out = {"output_state": "error", "changed": None, "document_id": doc_id, "reasons": [str(exc)], "warnings": []}
        except Exception as exc:  # noqa: BLE001 - one doc's failure must not hide what the other docs did
            out = {
                "output_state": "error",
                "changed": False,
                "document_id": doc_id,
                "reasons": [f"{type(exc).__name__}: {' '.join(str(exc).split())}"],
                "warnings": [],
            }
        if key in titles:
            out = {"output_state": out["output_state"], **dict(zip(FOUND_DOC_FIELDS, (titles[key], doc_id), strict=True)), **out}
        docs.append(out)
    _settle_waiting(client, docs)
    states = {d["output_state"] for d in docs}
    if "error" in states:
        state = "error"
    elif states == {"applied"}:
        state = "applied"
    elif not states & {"applied", "partly_applied"}:
        state = "refused"
    else:
        state = "partly_applied"
    return {
        "output_state": state,
        "changed": True if any(d["changed"] for d in docs) else None if any(d["changed"] is None for d in docs) else False,
        "dry_run": dry_run,
        "docs": docs,
        "reasons": [f"{d['document_id']}: {r}" if d["document_id"] else r for d in docs for r in d.get("reasons", [])],
    }


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs doc_change_list_apply --help\n")
    sys.exit(2)
