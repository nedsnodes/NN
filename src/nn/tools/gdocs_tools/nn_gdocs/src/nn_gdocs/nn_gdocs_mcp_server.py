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

from nn_gdocs.doc_change_list_apply import apply_doc_change_list
from nn_gdocs.doc_read_trim import trim_doc_read
from nn_gdocs.google_docs_client import (
    FOUND_DOC_FIELDS,
    GoogleDocsClient,
    PendingSuggestions,
    add_threads_awaiting_agent,
    agent_account_matcher,
    find_doc_id_of_title,
    found_by_title,
    note_found_by_title,
    read_doc_by_ID_or_title,
)
from nn_gdocs.nn_agents_config import nn_folder
from nn_gdocs.nn_gdocs_errors import (
    AmbiguousTextError,
    ApiNotFoundError,
    ExportTargetExistsError,
    FileHomeRefusedError,
    HeaderLossRefusedError,
    PendingSuggestionRefusedError,
    ReplyRefusedError,
    RevisionConflictError,
    SoleEditorRefusedError,
    SuggestionAcceptRefusedError,
    SuggestTagRefusedError,
    TargetNotFoundError,
    ThreadSettleRefusedError,
)
from nn_gdocs.notified_agents import note_calling_agent_after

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
            FileHomeRefusedError,
            SoleEditorRefusedError,
            HeaderLossRefusedError,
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
            if (doc_ref := kwargs.get("doc_id_or_url")) and fn not in (gdocs_doc_change_list_apply, gdocs_read):  # they find their docs themselves
                doc_id, title = find_doc_id_of_title(doc_ref, _client)
                if title:
                    kwargs["doc_id_or_url"] = doc_id
                    note_found_by_title(title, doc_id)
            result = fn(*args, **kwargs)
            return {**found_by_title.get(), **result}
        except ToolError:
            raise
        except Exception as exc:
            msg = " ".join(str(exc).split()) or type(exc).__name__
            for kinds, state in _REFUSALS:
                if isinstance(exc, kinds):
                    return {**found_by_title.get(), "output_state": state, "reasons": [msg]}
            if found := found_by_title.get():
                title, doc_id = (found[field] for field in FOUND_DOC_FIELDS)
                msg += f" ({title!r} is the doc {doc_id}.)"
            raise ToolError(msg) from exc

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


@_tool
def gdocs_whoami() -> dict[str, Any]:
    """Return the agent handle and Google email currently active for this MCP server."""
    with _client() as client:
        return client.whoami()


@_tool
def gdocs_list_folder(folder_id_or_url: str | None = None, include_links: bool = False) -> dict[str, Any]:
    """List files in the shared folder (default: the NN folder) and every folder below it as {"output_state": "ok", "folder_id": ..., "files": [...]}; include_links adds mimeType and webViewLink."""
    folder = folder_id_or_url or nn_folder()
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
    pending_suggestions: PendingSuggestions | None = None,
) -> dict[str, Any]:
    """Read a Google Doc's text (pending suggestions applied) plus counts of open comments and suggestion threads.

    By default the text is as if every pending suggestion were accepted ("apply"), because agents follow a page that way. That isn't the user's approval.
    A doc that anyone with its link can open, or for which Drive doesn't say who can, comes without them ("exclude"). pending_suggestions_note says how
    many there are and which of the two it was. Before you change such a page, read it with pending_suggestions="mark", which shows them as
    [+SUGGESTED_INS:...] and [-SUGGESTED_DEL:...]. include_suggestions alone means "mark", and doesn't go with the other two.

    threads_awaiting_agent lists every open comment or suggestion thread in the whole doc whose last
    message is from a person: read it first, and reply on each thread you act on, unless a suggestion of yours answers it.
    It leaves out a comment that a suggestion answers already (answered_by in the comment: suggestion_ids, and state pending or accepted; with void, the suggestion no longer answers it).
    owner is the agent that looks after the doc. last_full_review and user_approval have time, and text_changed: whether the text has changed since (null: not known).
    When a count is nonzero and you will act on the doc, read again with include_comments or
    include_suggestions (open threads only). include_links lists links with their addresses. Narrow the text
    with section (a heading's words), outline_only (headings only) or tail_chars (the end); outline_only
    with include_comments fetches the threads without re-reading the text. In every tool, doc_id_or_url may also be a
    doc's exact title in the NN folder; the result then names it in resolved_from_title.
    A real list item reads as ``- item`` or with its number, ``3. item``, and a heading as ``# ``; every write tool turns those line starts
    back into a real list item or heading, but numbered lines only if they count up from 1 right below each other, or stand beside an item
    that they join; else they stay typed text, and warnings says so. [[TITLE]] is a link to the NN doc with that title, in text you read and in text you write; include_links shows its address instead. Exception: in a doc titled ...__prompt,
    ...__instructions or ...__messages only gdocs_overwrite_body_below_rule makes headings and new numbered lists, but a line that replaces a heading found by its ``# `` marks is a heading there too. ``<chip: WORDS>`` is a smart chip (a date, person,
    file or dropdown), which can't be found or changed as text. code_blocks, given only
    when there are any, holds the [start, end] in text of each of Google's own code blocks.
    """
    if include_suggestions and pending_suggestions in ("apply", "exclude"):
        raise ValueError(f'include_suggestions lists the marked suggestions, and pending_suggestions="{pending_suggestions}" leaves no marks. Use one of them.')
    with _client() as client:
        result = read_doc_by_ID_or_title(
            client,
            doc_id_or_url,
            tab_id=tab_id,
            short_links=not include_links,
            drive_values=True,
            pending_suggestions=pending_suggestions or ("mark" if include_suggestions else None),
        )
        result = add_threads_awaiting_agent(result)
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
    include_comments: bool = False,
) -> dict[str, Any]:
    """Lightweight Drive probe returning version, modified_time, last_modifying_user, and with ``include_comments=True`` all comments."""
    with _client() as client:
        return client.probe_doc(doc_id_or_url, include_comments=include_comments)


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
        return note_calling_agent_after(client, res).to_dict()


@_tool
def gdocs_doc_change_list_apply(
    changes: list[dict[str, Any]],
    doc_id_or_url: str | None = None,
    mode: Literal["auto", "edit", "suggest"] = "auto",
    tab_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Apply many changes to one doc in one call: one read, one write pinned to that read, one verify.

    Prefer this over several gdocs_edit_* / gdocs_suggest_insert / gdocs_reply calls, and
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
    {"op": "table_row_delete", "row_key": FIRST_CELL} or, with the texts of the whole row as gdocs_read shows them, so that a row that someone has changed stays,
    {"op": "table_row_delete", "cells": [CELL, ...]} (refused for a table's first row or a row with a person's open comment or suggestion; returns its ``cells``), or
    {"op": "table_cell_set", "row_key": FIRST_CELL, "column": HEADER, "text": NEW, "expect": OLD} (refused as
    expect_mismatch unless the cell still reads OLD: a compare-and-swap, for example to claim a task row).
    Each change made as a suggestion returns its ``suggestion_ids``. If a suggestion of yours answers a person's comment, don't reply there, but
    name the comment, so that it no longer counts as unanswered: give the change two more fields, "answers_comment": COMMENT_ID,
    "last_message_time": TIME. For suggestions that exist already, send
    {"op": "note_answer", "comment_id": ID, "last_message_time": TIME, "suggestion_ids": [ID, ...]} (it changes nothing in the doc).
    TIME is the time of the last message in the thread that you have read, as threads_awaiting_agent in gdocs_read gives it; if the person has
    written since, the change is invalid, and the reason gives the new message. In a person's thread, a reply that starts with Suggested or holds a suggestion's ID is refused, and one that starts with Deferred must link where the work is tracked.
    mode "auto" edits directly, except on a #suggest doc: there only a change wholly inside one header line is direct,
    unless it touches the #edit or #suggest tag, and the rest, a paragraph_kind_set in the header too, are Suggested Edits.
    A list with both kinds takes two writes, and the result has write_mode "MIXED" plus a write_mode on each change.
    On a #suggest doc, pass mode "edit" only for PAC (NN_glossary).
    A change whose find text is missing, occurs several times without occurrence, or touches a
    pending suggestion or another change is refused and listed with the reason; the rest are applied.
    A doc_change_list may span docs: give each change a "doc" (ID, URL or exact title); doc_id_or_url is the default.
    output_state: applied, partly_applied, refused, or error if the header edits failed after the suggestions were
    written: then follow reasons, and never resend the whole list (dry_run reports what a real run would).
    Skip dry_run as a rule: a real run writes only the changes it can place, so do with each refused
    one what its reason says. Dry-run only when the changes must land all together or not at all.
    In text, a line starting ``- `` becomes a real bullet and one starting ``# `` to ``###### `` a real heading. Lines
    starting ``1. ``, ``2. `` and so on, right below each other, become a real numbered list, or items of the one right
    above or below them; warnings names those that stay as typed, and why.
    Table cells and code blocks keep all of these literal, and docs titled ...__prompt, ...__instructions or ...__messages keep ``# `` and new numbered lists literal,
    except that a line that replaces a heading found by its ``# `` marks is a heading there too.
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
    doc, except in code and in __prompt, __instructions and __messages docs; [[TITLE]] links to it everywhere.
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
        return note_calling_agent_after(client, res).to_dict()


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
        return note_calling_agent_after(client, res).to_dict()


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
        ).to_dict()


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
    In a person's thread, a reply that starts with Suggested or holds a suggestion's ID is refused, because the user sees the suggestion in the text:
    if yours answers the thread, don't reply. One that starts with Deferred must link the agent_tasks__list row or GitHub issue that tracks the work.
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
        return note_calling_agent_after(client, res, post=text).to_dict()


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
        return client.accept_suggestions(doc_id_or_url, suggestion_ids=suggestion_ids, is_agent=agent_account_matcher().matches, dry_run=dry_run).to_dict()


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
        ).to_dict()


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
        ).to_dict()


def run_nn_gdocs_mcp_server() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    run_nn_gdocs_mcp_server()
