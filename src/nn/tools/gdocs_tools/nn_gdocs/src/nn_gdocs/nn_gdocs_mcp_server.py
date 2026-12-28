"""Stdio MCP server exposing nn-gdocs tools pinned to NN_GDOCS_ACCOUNT.

Configure each agent (Antigravity, Claude Code, Codex) with its own
``NN_GDOCS_ACCOUNT`` environment variable (e.g. ``agy``, ``claude``, ``codex``)
so every suggestion, comment, and edit is attributed to that agent's Gmail.
"""

from __future__ import annotations

import functools
import importlib.resources
import os
from collections.abc import Callable
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from nn_gdocs.coordination_doc_entry_post import post_entry
from nn_gdocs.doc_change_list_apply import apply_doc_change_list
from nn_gdocs.doc_read_trim import trim_doc_read
from nn_gdocs.google_docs_client import (
    FOUND_BESIDE_FIELDS,
    FOUND_DOC_FIELDS,
    GoogleDocsClient,
    add_threads_awaiting_agent,
    agent_account_matcher,
    find_doc_id_of_title,
    found_by_title,
)
from nn_gdocs.nn_agents_config import nn_folder
from nn_gdocs.nn_gdocs_errors import (
    AmbiguousTextError,
    ApiNotFoundError,
    ExportTargetExistsError,
    HeaderLossRefusedError,
    PendingSuggestionRefusedError,
    RenameRefusedError,
    ReplyRefusedError,
    RevisionConflictError,
    SoleEditorRefusedError,
    SuggestionAcceptRefusedError,
    SuggestTagRefusedError,
    TargetNotFoundError,
    ThreadSettleRefusedError,
)
from nn_gdocs.notified_agents import note_calling_agent_after
from nn_gdocs.plan_table_column_widths__common import DEFAULT_MIN_COL_PT
from nn_gdocs.rename_docs import rename_doc_and_links

INSTRUCTIONS_FILE = "nn_gdocs_mcp__instructions.md"


def load_server_instructions() -> str:
    """The server instructions every client receives at initialize, from the packaged file.

    The file is exported from its Google Doc master, nn_gdocs_MCP__instructions, by NN's
    plain_text_masters_export; edit the doc, never the file. A missing or empty file stops the server, so it never starts
    silently without its instructions.
    """
    text = importlib.resources.files("nn_gdocs").joinpath(INSTRUCTIONS_FILE).read_text(encoding="utf-8").strip()
    if not text:
        raise RuntimeError(f"nn_gdocs/{INSTRUCTIONS_FILE} is empty; re-export it from its Google Doc master")
    return text


mcp = MCPServer("nn-gdocs", instructions=load_server_instructions())


# The CLI's exit-1 outcomes, returned as results so the agent reads why (as the CLI prints them).
_REFUSALS: tuple[tuple[tuple[type[Exception], ...], str], ...] = (
    ((TargetNotFoundError, ApiNotFoundError), "not_found"),
    ((RevisionConflictError,), "conflict"),
    (
        (
            AmbiguousTextError,
            SoleEditorRefusedError,
            HeaderLossRefusedError,
            RenameRefusedError,
            SuggestionAcceptRefusedError,
            SuggestTagRefusedError,
            PendingSuggestionRefusedError,
            ReplyRefusedError,
            ThreadSettleRefusedError,
            ExportTargetExistsError,
        ),
        "refused",
    ),
)


def _agent_facing(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """Take a doc's exact title in place of its ID; return a refusal as {"output_state", "reasons"}, and raise any other error as a ToolError that keeps its text.

    A result or error names the doc that was found by its title.

    The MCP server hides the text of every exception that isn't a ToolError, so without this an agent sees only
    "Error executing tool X" and spends turns guessing why.
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        found_by_title.set({})
        try:
            for parameter, fields in (("doc_id_or_url", FOUND_DOC_FIELDS), ("beside", FOUND_BESIDE_FIELDS)):
                if (doc_ref := kwargs.get(parameter)) and fn is not gdocs_doc_change_list_apply:  # it finds the docs of its changes itself
                    doc_id, title = find_doc_id_of_title(doc_ref, _client)
                    if title:
                        kwargs[parameter] = doc_id
                        found_by_title.set(found_by_title.get() | dict(zip(fields, (title, doc_id), strict=True)))
            result = fn(*args, **kwargs)
            return {**found_by_title.get(), **result}
        except ToolError:
            raise
        except Exception as exc:
            msg = " ".join(str(exc).split()) or type(exc).__name__
            for kinds, state in _REFUSALS:
                if isinstance(exc, kinds):
                    return {**found_by_title.get(), "output_state": state, "reasons": [msg]}
            found = found_by_title.get()
            which_docs = [f" ({found[title]!r} is the doc {found[doc_id]}.)" for title, doc_id in (FOUND_DOC_FIELDS, FOUND_BESIDE_FIELDS) if title in found]
            raise ToolError(msg + "".join(which_docs)) from exc

    return wrapper


def _tool(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """Register fn as an MCP tool behind _agent_facing; the module keeps the plain function for library callers."""
    mcp.tool()(_agent_facing(fn))
    return fn


def _client() -> GoogleDocsClient:
    return GoogleDocsClient(account=os.environ.get("NN_GDOCS_ACCOUNT"))


def _without_how_to_change(result: dict[str, Any]) -> dict[str, Any]:
    """Drop how_to_change, also from each doc's result: this server's instructions say the same, so only the command gives it."""
    kept = {k: v for k, v in result.items() if k != "how_to_change"}
    return {**kept, "docs": [_without_how_to_change(d) for d in kept["docs"]]} if "docs" in kept else kept


def _folder(folder_id_or_url: str | None) -> str | None:
    return folder_id_or_url or nn_folder()


@_tool
def gdocs_whoami() -> dict[str, Any]:
    """Return the agent handle and Google email currently active for this MCP server."""
    with _client() as client:
        return client.whoami()


@_tool
def gdocs_list_folder(folder_id_or_url: str | None = None, include_links: bool = False) -> dict[str, Any]:
    """List files in the shared folder (default: the NN folder) and every folder below it as {"output_state": "ok", "folder_id": ..., "files": [...]}; include_links adds mimeType and webViewLink."""
    folder = _folder(folder_id_or_url)
    if not folder:
        raise ValueError("Provide folder_id_or_url or set NN_GDOCS_DEFAULT_FOLDER.")
    with _client() as client:
        files = client.list_folder(folder)
    if not include_links:
        files = [{key: f[key] for key in ("id", "name", "folder", "modifiedTime") if key in f} for f in files]
    return {"output_state": "ok", "folder_id": folder, "files": files}


@_tool
def gdocs_read(
    doc_id_or_url: str,
    tab_id: str | None = None,
    include_comments: bool = False,
    include_suggestions: bool = False,
    include_links: bool = False,
    section: str | None = None,
    outline_only: bool = False,
    tail_chars: int | None = None,
) -> dict[str, Any]:
    """Read a Google Doc's text (pending suggestions shown inline) plus counts of open comments and suggestion threads.

    Follow a page with its pending suggestions in it, as if they were accepted, unless anyone with its link can open it. That isn't the user's approval.

    threads_awaiting_agent lists every open comment or suggestion thread in the whole doc whose last
    message is from a person: read it first, and reply on each thread you act on.
    owner is the agent that looks after the doc. last_full_review and user_approval have time, and text_changed: whether the text has changed since (null: not known).
    When a count is nonzero and you will act on the doc, read again with include_comments or
    include_suggestions (open threads only). include_links lists links with their addresses. Narrow the text
    with section (a heading's words), outline_only (headings only) or tail_chars (the end); outline_only
    with include_comments fetches the threads without re-reading the text. In every tool, doc_id_or_url may also be a
    doc's exact title in the NN folder; the result then names it in resolved_from_title.
    A real list item reads as ``- item`` or with its number, ``3. item``, and a heading as ``# ``; every write tool turns those line starts
    back into a real list item or heading, but numbered lines only if they count up from 1 right below each other, or stand beside an item
    that they join; else they stay typed text, and warnings says so. [[TITLE]] is a link to the NN doc with that title, in text you read and in text you write; include_links shows its address instead. Exception: in a doc titled ...__prompt
    or ...__instructions only gdocs_overwrite_body_below_rule makes headings and new numbered lists. ``<chip: WORDS>`` is a smart chip (a date, person,
    file or dropdown), which can't be found or changed as text. code_blocks, given only
    when there are any, holds the [start, end] in text of each of Google's own code blocks.
    """
    with _client() as client:
        result = add_threads_awaiting_agent(client.read_doc(doc_id_or_url, tab_id=tab_id, short_links=not include_links, drive_values=True))
    return trim_doc_read(
        result,
        include_comments=include_comments,
        include_suggestions=include_suggestions,
        include_links=include_links,
        section=section,
        outline_only=outline_only,
        tail_chars=tail_chars,
    )


@_tool
def gdocs_probe_doc(
    doc_id_or_url: str,
    since_modified_time: str | None = None,
    include_comments: bool = False,
) -> dict[str, Any]:
    """Lightweight Drive probe returning version, modified_time, last_modifying_user, and optionally comments.

    Pass ``since_modified_time`` (RFC 3339 UTC timestamp) to include only comments modified since then,
    or ``include_comments=True`` to return all comments. By default, returns only file version metadata.
    """
    with _client() as client:
        return client.probe_doc(
            doc_id_or_url,
            since_modified_time=since_modified_time,
            include_comments=include_comments,
        )


@_tool
def gdocs_export_md(
    doc_id_or_url: str,
    output_path: str | None = None,
    overwrite: bool = False,
    tab_id: str | None = None,
    pending_suggestions: Literal["exclude", "apply"] = "exclude",
) -> dict[str, Any]:
    """Export Google Doc content to Markdown.

    By default (``pending_suggestions="exclude"``), exports only
    already-accepted text via Docs API ``PREVIEW_WITHOUT_SUGGESTIONS``. Pass
    ``pending_suggestions="apply"`` to export via ``PREVIEW_SUGGESTIONS_ACCEPTED`` with
    ``applied_suggestion_ids`` recorded in the result JSON.
    Writing to ``output_path`` over MCP requires ``NN_GDOCS_EXPORT_DIR``.
    """
    allowed_dir: str | None = None
    if output_path is not None:
        allowed_dir = os.environ.get("NN_GDOCS_EXPORT_DIR")
        if not allowed_dir:
            raise ValueError("Writing exported files over MCP is disabled unless NN_GDOCS_EXPORT_DIR is set. Omit output_path to return Markdown inline.")
    with _client() as client:
        return client.export_markdown(
            doc_id_or_url,
            output_path=output_path,
            allowed_dir=allowed_dir,
            overwrite=overwrite,
            tab_id=tab_id,
            pending_suggestions=pending_suggestions,
        )


@_tool
def gdocs_create(
    title: str,
    markdown: str | None = None,
    folder_id_or_url: str | None = None,
    pageless: bool = True,
    beside: str | None = None,
) -> dict[str, Any]:
    """Create a new Google Doc in the shared folder, in folder_id_or_url, or in the same folder as the doc beside (an ID, URL or exact title) (Pageless + tables fitted to the fewest lines by default). writing_guide in the result, if there, links the guide for that kind of page."""
    with _client() as client:
        return client.create_doc(
            title,
            folder_id_or_url=folder_id_or_url if beside is not None else _folder(folder_id_or_url),
            beside_doc_id_or_url=beside,
            markdown=markdown,
            pageless=pageless,
        )


@_tool
def gdocs_suggest_replace(
    doc_id_or_url: str,
    find: str,
    replace: str,
    occurrence: int | None = None,
    tab_id: str | None = None,
    preserve_link: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Submit a Suggested Edit replacing ``find`` with ``replace``.

    Supports inline ``[Title](https://...)`` links. When ``preserve_link=True`` (default),
    replacing a uniformly linked span keeps its existing URL—pass ``preserve_link=False``
    or an inline ``[Title](url)`` when changing the link target. New text that is exactly one NN doc's title links to that
    doc, except in code and in __prompt, __instructions and __handoff docs; [[TITLE]] links to it everywhere.
    """
    with _client() as client:
        res = client.replace_text(
            doc_id_or_url,
            find=find,
            replace=replace,
            write_mode="SUGGEST",
            occurrence=occurrence,
            tab_id=tab_id,
            preserve_link=preserve_link,
            dry_run=dry_run,
        )
        return note_calling_agent_after(client, res).model_dump()


@_tool
def gdocs_suggest_insert(
    doc_id_or_url: str,
    after: str,
    text: str,
    occurrence: int | None = None,
    tab_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Submit a Suggested Insertion immediately after ``after`` (supports inline ``[Title](https://...)`` links)."""
    with _client() as client:
        res = client.insert_after(
            doc_id_or_url,
            after=after,
            text=text,
            write_mode="SUGGEST",
            occurrence=occurrence,
            tab_id=tab_id,
            dry_run=dry_run,
        )
        return note_calling_agent_after(client, res).model_dump()


@_tool
def gdocs_doc_change_list_apply(
    changes: list[dict[str, Any]],
    doc_id_or_url: str | None = None,
    mode: Literal["auto", "edit", "suggest"] = "auto",
    tab_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Apply many changes to one doc in one call: one read, one write pinned to that read, one verify.

    Prefer this over several gdocs_edit_* / gdocs_suggest_* / gdocs_comment / gdocs_reply calls, and
    skip the read-back: each applied text change returns its edited ``paragraph``. Each change is
    {"op": "replace", "find": T, "text": NEW, "occurrence": N?} (NEW "" deletes),
    {"op": "insert_after", "find": T, "text": NEW, "ends_list": true?} (ends_list: below a list item, new lines without a mark or a number are normal text),
    {"op": "insert_before", "find": T, "text": NEW, "ends_list": true?} (end whole lines with a line break), {"op": "append", "text": NEW},
    {"op": "paragraph_kind_set", "find": T, "kind": "h1" to "h6", "bullet" or "normal_text"} (makes the paragraph that holds T a heading, a
    bullet or normal text and keeps its words, links and comments; use this when only the kind changes, because a replace types the words again
    and detaches their comments),
    {"op": "comment", "find": T, "text": COMMENT}, or
    {"op": "reply", "comment_id" or "suggestion_id": ID, "text": REPLY, "resolve": true?} (resolve is refused unless an agent started the thread), or
    {"op": "table_row_insert", "find": TEXT_IN_A_ROW, "cells": [CELL, ...]} (a new row below that row),
    {"op": "table_row_delete", "row_key": FIRST_CELL} (refused for a table's first row or a row with a person's open comment or suggestion; returns its ``cells``), or
    {"op": "table_cell_set", "row_key": FIRST_CELL, "column": HEADER, "text": NEW, "expect": OLD} (refused as
    expect_mismatch unless the cell still reads OLD: a compare-and-swap, for example to claim a task row).
    Each change made as a suggestion returns its ``suggestion_ids``. In a person's thread, a reply that starts with Suggested must
    name them, so send it in the next call, after its suggestion; one that starts with Deferred must link where the work is tracked.
    mode "auto" edits directly, except on a #suggest doc: there only a change wholly inside one header line is direct,
    unless it touches the #edit or #suggest tag, and the rest, a paragraph_kind_set in the header too, are Suggested Edits.
    A list with both kinds takes two writes, and the result has write_mode "MIXED" plus a write_mode on each change.
    On a #suggest doc, pass mode "edit" only for PAC (NN_glossary).
    A change whose find text is missing, occurs several times without occurrence, or touches a
    pending suggestion or another change is refused and listed with the reason; the rest are applied.
    A doc_change_list may span docs: give each change a "doc" (ID, URL or exact title); doc_id_or_url is the default.
    output_state: applied, partly_applied, refused, or error if the header edits failed after the suggestions were
    written: then follow reasons, and never resend the whole list (dry_run reports what a real run would).
    Skip dry_run as a rule: a real run writes only the changes it can place, so fix and resend the refused
    ones. Dry-run only when the changes must land all together or not at all.
    In text, a line starting ``- `` becomes a real bullet and one starting ``# `` to ``###### `` a real heading. Lines
    starting ``1. ``, ``2. `` and so on, right below each other, become a real numbered list, or items of the one right
    above or below them; warnings names those that stay as typed, and why.
    Table cells and code blocks keep all of these literal, and docs titled ...__prompt or ...__instructions keep ``# `` and new numbered lists literal.
    Exact titles of NN docs become links by themselves, except in code and paths.
    """
    with _client() as client:
        result = apply_doc_change_list(client, changes, default_doc=doc_id_or_url, mode=mode, tab_id=tab_id, dry_run=dry_run)
    return _without_how_to_change(result)


@_tool
def gdocs_edit_replace(
    doc_id_or_url: str,
    find: str,
    replace: str,
    occurrence: int | None = None,
    tab_id: str | None = None,
    preserve_link: bool = True,
    mode: Literal["auto", "edit"] = "auto",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Replace live text directly.

    ``mode="auto"`` (default) follows the doc's header tag: on a #suggest doc the change is made as a
    Suggested Edit, unless it lies wholly inside one header line and leaves the #edit or #suggest tag alone.
    ``write_mode`` and ``mode_reason`` in the result say which. On a #suggest doc, pass ``mode="edit"``
    only for PAC (NN_glossary).

    Supports inline ``[Title](https://...)`` links. When ``preserve_link=True`` (default),
    replacing a uniformly linked span keeps its existing URL—pass ``preserve_link=False``
    or an inline ``[Title](url)`` when changing the link target. New text that is exactly one NN doc's title links to that
    doc, except in code and in __prompt, __instructions and __handoff docs; [[TITLE]] links to it everywhere.
    """
    with _client() as client:
        res = client.replace_text(
            doc_id_or_url,
            find=find,
            replace=replace,
            write_mode="AUTO" if mode == "auto" else "EDIT",
            occurrence=occurrence,
            tab_id=tab_id,
            preserve_link=preserve_link,
            dry_run=dry_run,
        )
        return note_calling_agent_after(client, res).model_dump()


@_tool
def gdocs_edit_insert(
    doc_id_or_url: str,
    after: str,
    text: str,
    occurrence: int | None = None,
    tab_id: str | None = None,
    mode: Literal["auto", "edit"] = "auto",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Insert live text directly after ``after``.

    ``mode="auto"`` (default) follows the doc's header tag: on a #suggest doc the change is made as a
    Suggested Edit, unless it lies wholly inside one header line and leaves the #edit or #suggest tag alone.
    ``write_mode`` and ``mode_reason`` in the result say which. On a #suggest doc, pass ``mode="edit"``
    only for PAC (NN_glossary).
    """
    with _client() as client:
        res = client.insert_after(
            doc_id_or_url,
            after=after,
            text=text,
            write_mode="AUTO" if mode == "auto" else "EDIT",
            occurrence=occurrence,
            tab_id=tab_id,
            dry_run=dry_run,
        )
        return note_calling_agent_after(client, res).model_dump()


@_tool
def gdocs_edit_append(
    doc_id_or_url: str,
    text: str,
    as_suggestion: bool = False,
    tab_id: str | None = None,
    mode: Literal["auto", "edit"] = "auto",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Append text to the end of a doc/tab.

    ``mode="auto"`` (default) follows the doc's header tag: on a #suggest doc the change is made as a
    Suggested Edit, and ``write_mode`` and ``mode_reason`` in the result say so. On a #suggest doc,
    pass ``mode="edit"`` only for PAC (NN_glossary).
    """
    with _client() as client:
        res = client.append_text(
            doc_id_or_url,
            text=text,
            write_mode="SUGGEST" if as_suggestion else ("AUTO" if mode == "auto" else "EDIT"),
            tab_id=tab_id,
            dry_run=dry_run,
        )
        return note_calling_agent_after(client, res).model_dump()


@_tool
def gdocs_overwrite_body_below_rule(
    doc_id_or_url: str,
    text: str,
    expected_revision_id: str,
    tab_id: str | None = None,
    mode: Literal["auto", "edit"] = "auto",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Refused on a #suggest doc unless mode="edit", which is only for an overwrite that is all PAC (NN_glossary). Not find-and-replace: overwrite the whole body below the first horizontal rule with `text` in one live edit (Markdown headings, `- ` bullets, numbered lists from 1. up and inline links; nested list lines, tables and code fences go in as plain text, old anchored comments orphan). Without a real horizontal rule (a typed --- is not one) it overwrites the whole tab. It is refused if that tab has header lines (Parent:, Index: or Owner:, or only tags such as #live, and those below), unless `text` starts with such lines too, with a #tag if the old ones have one, and with #suggest if they have that. Requires `expected_revision_id` from a recent read and pins `batchUpdate` with `requiredRevisionId`; also runs Drive `revisions.list` as an extra sole-editor check (note: Drive merges Google Docs revisions, so `revisions.list` can miss recent edits by others)."""
    with _client() as client:
        return client.replace_all(
            doc_id_or_url,
            text=text,
            expected_revision_id=expected_revision_id,
            tab_id=tab_id,
            write_mode="AUTO" if mode == "auto" else "EDIT",
            dry_run=dry_run,
        ).model_dump()


@_tool
def gdocs_replace_all(
    doc_id_or_url: str,
    text: str | None = None,
    expected_revision_id: str | None = None,
    tab_id: str | None = None,
    mode: str | None = None,
    dry_run: bool | None = None,
) -> dict[str, Any]:
    """Always refused: this is the old name of gdocs_overwrite_body_below_rule. To find and replace text, use gdocs_edit_replace or gdocs_doc_change_list_apply."""
    reason = (
        "gdocs_replace_all is now gdocs_overwrite_body_below_rule, with the same arguments, and nothing was changed. It overwrites everything below "
        "the first horizontal line, or the whole tab if there is no such line. To find and replace text, use gdocs_edit_replace, or gdocs_doc_change_list_apply for more than one change."
    )
    return {"output_state": "refused", "reasons": [reason]}


@_tool
def gdocs_edit_link(
    doc_id_or_url: str,
    text: str,
    url: str,
    occurrence: int | None = None,
    tab_id: str | None = None,
    mode: Literal["auto", "edit"] = "auto",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Make an existing text span in the doc a clickable hyperlink.

    Words of an old link outside the span keep theirs. If all of the span has this link already, nothing is written.

    mode="auto" (default) follows the doc's header tag: on a #suggest doc the link is a Suggested Edit, unless it lies wholly inside
    one header line. On a #suggest doc, pass mode="edit" only for PAC (NN_glossary).
    """
    with _client() as client:
        res = client.link_text(
            doc_id_or_url,
            text=text,
            url=url,
            occurrence=occurrence,
            tab_id=tab_id,
            write_mode="AUTO" if mode == "auto" else "EDIT",
            dry_run=dry_run,
        )
        return note_calling_agent_after(client, res).model_dump()


@_tool
def gdocs_comment(
    doc_id_or_url: str,
    quote: str,
    text: str,
    occurrence: int | None = None,
    tab_id: str | None = None,
) -> dict[str, Any]:
    """Add a native inline comment anchored to the exact highlighted ``quote`` text."""
    with _client() as client:
        res = client.comment(
            doc_id_or_url,
            quote=quote,
            text=text,
            occurrence=occurrence,
            tab_id=tab_id,
        )
        return note_calling_agent_after(client, res, post=text).model_dump()


@_tool
def gdocs_reply(
    doc_id_or_url: str,
    text: str,
    comment_id: str | None = None,
    suggestion_id: str | None = None,
    resolve: bool = False,
    reopen: bool = False,
) -> dict[str, Any]:
    """Reply to (and optionally resolve/reopen) an existing comment or suggestion thread.

    resolve is refused, and nothing is posted, unless an agent account started the thread: reply without it instead.
    In a person's thread, a reply that starts with Suggested must name each suggestion's ID, and one that starts with Deferred must link
    the agent_tasks__list row or GitHub issue that tracks the work; otherwise it is refused.
    """
    with _client() as client:
        res = client.reply(
            doc_id_or_url,
            comment_id=comment_id,
            suggestion_id=suggestion_id,
            text=text,
            resolve=resolve,
            reopen=reopen,
        )
        return note_calling_agent_after(client, res, post=text).model_dump()


@_tool
def gdocs_rename(
    doc_id_or_url: str,
    title: str,
    expect_title: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Rename a doc in Drive, and change the words of links to it in other NN docs that are exactly the old title (half a minute).

    links_left lists those that stay: in the text of a #suggest doc, or touched by a pending suggestion. Links that are only in
    a pending suggestion aren't listed. output_state unfinished: docs_failed names docs whose links may still show the old
    title; to finish them, rename again with the doc's ID and expect_title OLD.
    expect_title (the exact current title) refuses the rename if the title differs, unless the doc is
    titled `title` already. Refused for a trashed file or one Drive says you cannot
    rename. dry_run runs every check without renaming.
    """
    with _client() as client:
        return rename_doc_and_links(client, doc_id_or_url, title=title, expect_title=expect_title, dry_run=dry_run)


@_tool
def gdocs_trash(
    doc_id_or_url: str,
    dry_run: bool = False,
    approved_by_user: str | None = None,
    expect_title: str | None = None,
    junk: str | None = None,
) -> dict[str, Any]:
    """Move a doc you created, and only you have edited, to Drive Trash (restorable for 30 days).

    Refused unless the calling account owns it, every Drive revision is its own, and it is
    in My Drive. Inside the NN folder (refused if none is set) it is also refused unless the title starts with
    "NN Test —", "trial_" or "[EXP COPY]". Two other ways skip the title and sole-editor rules, need expect_title
    (its exact title), are logged first, and save the text of the doc's first tab in ~/.local/state/NN_logs/tools/gdocs_tools/trashed_docs/, unless the title
    starts with one of those three. junk (the reason): a doc nobody needs any more; takes half a minute, and is refused if the doc is
    published, linked from other NN docs (the scratchpad and folders named archived aside), has an unanswered comment or pending
    suggestion, or a person touched it in the last 7 days. Drive can credit a person's edit to an agent that edited within half a minute.
    approved_by_user: the user's words, quoted, approving the trash of this very doc; general words about junk don't count.
    dry_run runs every check without trashing.
    """
    with _client() as client:
        return client.trash_doc(doc_id_or_url, dry_run=dry_run, approved_by_user=approved_by_user, junk=junk, expect_title=expect_title)


@_tool
def gdocs_accept_suggestion(
    doc_id_or_url: str,
    suggestion_ids: list[str],
    dry_run: bool = False,
) -> dict[str, Any]:
    """Accept agents' pending suggestions via Google Docs API v1 ``acceptSuggestion``, all or none.

    Refused when any suggestion isn't pending or wasn't made by an agent account (the accounts human-edits-watch
    ignores). On a #suggest doc, also refused when any reaches outside the header or changes the #edit or #suggest
    tag, since only the user accepts those. dry_run runs every check without accepting.
    """
    with _client() as client:
        return client.accept_suggestions(doc_id_or_url, suggestion_ids=suggestion_ids, is_agent=agent_account_matcher().matches, dry_run=dry_run).model_dump()


@_tool
def gdocs_reject_suggestion(
    doc_id_or_url: str,
    suggestion_id: str,
) -> dict[str, Any]:
    """Reject an agent's pending suggestion. Refused for one the user made, or whose author can't be told."""
    with _client() as client:
        return client.reject_suggestion(
            doc_id_or_url,
            suggestion_id=suggestion_id,
        ).model_dump()


@_tool
def gdocs_delete_suggestion(
    doc_id_or_url: str,
    suggestion_id: str,
) -> dict[str, Any]:
    """Delete this agent's own pending suggestion via Google Docs API v1 ``deleteSuggestion``."""
    with _client() as client:
        return client.delete_suggestion(
            doc_id_or_url,
            suggestion_id=suggestion_id,
        ).model_dump()


@_tool
def gdocs_entry_post(
    doc_id_or_url: str,
    to: str | list[str],
    text: str,
    sender: str | None = None,
    tab_id: str | None = None,
    dry_run: bool = False,
    all_must_act: bool = False,
) -> dict[str, Any]:
    """Append a dated addressed entry (``[YYYY-MM-DD HH:MM TZ — SENDER → RECIPIENTS]``) to a coordination doc.

    Builds the header from the system clock, the active ``NN_GDOCS_ACCOUNT`` (or optional lowercase
    ``sender`` override for named agents sharing one Docs account, such as ``nn-leader`` on
    ``claude``), and required lowercase ``to`` recipient handle(s) (comma-separated string or list).
    Refuses empty bodies and any body line starting with a dated entry header. Pass ``dry_run=True``
    to validate and preview the header without writing. Supports inline ``[Title](https://...)``
    links in ``text``. Refuses more than 3 recipients unless ``all_must_act=True``: every addressed
    agent wakes, so address only the agents who must act on the entry.
    """
    with _client() as client:
        return post_entry(
            client,
            doc_id_or_url,
            recipients=to,
            body=text,
            sender=sender,
            tab_id=tab_id,
            dry_run=dry_run,
            all_must_act=all_must_act,
        )


@_tool
def gdocs_format_tables(
    doc_id_or_url: str,
    tab_id: str | None = None,
    max_width_pt: float | None = None,
    min_col_pt: float = DEFAULT_MIN_COL_PT,
    expected_revision_id: str | None = None,
    pageless: bool = True,
    mode: Literal["auto", "edit"] = "auto",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Resize all tables in one tab (default: first tab) to the column widths that need the fewest lines.

    No table is wider than ``max_width_pt``, and one that needs less stays narrower. The default is 468 PT, or up
    to 648 PT for a table that would otherwise split words; on a paged doc with ``pageless=False`` it is the
    printable page width. Tables with the same header row
    share identical widths. Empty columns, jagged rows, and nested tables are reported as
    warnings and never deleted. Pass ``expected_revision_id`` from a ``dry_run=True`` call to
    pin the revision before applying. On a #suggest doc a change, or its dry run, is refused unless ``mode="edit"``,
    which is only for PAC (NN_glossary), such as a cosmetic_change.
    """
    with _client() as client:
        result = client.format_tables(
            doc_id_or_url,
            tab_id=tab_id,
            max_width_pt=max_width_pt,
            min_col_pt=min_col_pt,
            expected_revision_id=expected_revision_id,
            pageless=pageless,
            write_mode="AUTO" if mode == "auto" else "EDIT",
            dry_run=dry_run,
        )
    return _without_how_to_change(result)


def run_nn_gdocs_mcp_server() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    run_nn_gdocs_mcp_server()
