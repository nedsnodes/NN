"""Google Docs API v1 + Drive API v3 client with native Suggested Edits and anchored comments."""

from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import functools
import json
import os
import random
import re
import shlex
import ssl
import sys
import uuid
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from time import sleep
from typing import Any, Literal, NamedTuple, Self

import httpx

from nn_gdocs import log_unusual_event
from nn_gdocs.agent_oauth_tokens import load_credentials, resolve_account
from nn_gdocs.agent_written_lines__common import keep_agent_edit, note_agent_write, read_before_watched_edit
from nn_gdocs.build_insertion__common import _body_start_after_first_hr, build_append_requests, build_insertion, build_replace_all_requests, split_append
from nn_gdocs.build_text_requests__common import build_link_requests, build_list_restyle_requests, build_list_spacing_requests
from nn_gdocs.build_thread_requests__common import (
    build_delete_suggestion_requests,
    build_insert_comment_requests,
    build_reject_suggestion_requests,
    build_reply_comment_requests,
    reply_refusal_reason,
)
from nn_gdocs.cold_read_check import check_cold_read, cold_read_line, cold_read_text
from nn_gdocs.comment_text_gone import comments_with_text_gone
from nn_gdocs.doc_activity__common import read_doc_activity
from nn_gdocs.doc_and_folder_ids__common import doc_url, extract_doc_and_tab, extract_doc_id, extract_folder_id, is_doc_title
from nn_gdocs.doc_body_elements__common import TextRange, _tab_body, select_tab
from nn_gdocs.doc_change_parts__common import _overlaps
from nn_gdocs.doc_drive_values import DriveValues, parse_drive_values, shown_doc_values, text_fingerprint
from nn_gdocs.doc_header_edit import (
    HEADER_DIRECT_REASON,
    drop_notified_entry,
    is_calling_agent_settled,
    may_accept_in_header,
    may_edit_header_directly,
    suggestion_is_header_only,
)
from nn_gdocs.doc_header_lines__common import _first_horizontal_rule_index, loses_header_lines, resolve_write_mode
from nn_gdocs.doc_name_links import DocNameLinker, NameFinder, delete_kept_titles, guess_doc_id_of_title, load_doc_titles, load_folder_ids, load_glossary_terms
from nn_gdocs.doc_paragraph_place__common import ParagraphPlace, TextAround, paragraph_at, text_around, with_new_bullet_on_new_line
from nn_gdocs.doc_read_trim import threads_awaiting_agent
from nn_gdocs.doc_text_index import body_end_index, body_ends_in_link, build_char_index_map, find_text_range
from nn_gdocs.doc_write_mark import mark_doc_write, marks_doc_write
from nn_gdocs.drive_changes import LAST_MODIFYING_USER_FIELD, last_modifying_user
from nn_gdocs.export_doc_markdown import render_accepted_markdown
from nn_gdocs.find_new_suggestions__common import _suggestion_spans, suggestion_ids_at
from nn_gdocs.google_api_errors import (
    _api_error_reasons,
    _is_precondition_refusal,
    _is_rate_limit,
    _is_revision_mismatch_response,
    _is_unshared_doc,
    _not_found_message,
    _safe_api_error_message,
)
from nn_gdocs.ignored_accounts__common import IgnoredAccounts, resolve_ignored_accounts
from nn_gdocs.junk_doc_check import junk_refusals
from nn_gdocs.nn_agents_config import green_glossary_ids, nn_folder, website_docs
from nn_gdocs.nn_gdocs_errors import (
    ApiNotFoundError,
    ApiPreconditionError,
    ApiServerError,
    DocFullError,
    ExportTargetExistsError,
    HeaderLossRefusedError,
    PendingSuggestionRefusedError,
    RenameRefusedError,
    ReplyRefusedError,
    RevisionConflictError,
    SoleEditorRefusedError,
    SuggestionAcceptRefusedError,
    TargetNotFoundError,
    ThreadSettleRefusedError,
    WriteUnconfirmedError,
)
from nn_gdocs.numbered_lines import settle_insertion, settle_whole_text
from nn_gdocs.page_words__common import PageBeforeChange, TextEdit, WordChange, count_words, words_replaced
from nn_gdocs.pages_kept_elsewhere import (
    UNDECIDED_TEXT_IN_FILE,
    kept_elsewhere_warnings,
    page_file_of,
    read_frozen_page,
    refuse_if_kept_elsewhere,
    revision_of,
    text_from,
    with_page_file,
    with_text_of_file,
    with_times_of_files,
)
from nn_gdocs.pages_with_file_as_home import page_list_warnings, refuse_if_home_is_file
from nn_gdocs.parse_new_text__common import heading_lines_after_write, parse_new_text
from nn_gdocs.plan_replacement__common import plan_replacement
from nn_gdocs.plan_table_column_widths__common import (
    build_pageless_request,
    plan_table_column_widths,
)
from nn_gdocs.prepare_markdown_import__common import keep_angle_brackets
from nn_gdocs.render_doc_read__common import collect_tab_suggestion_ids, render_document_markdown
from nn_gdocs.suggestion_answers__common import ANSWER_NOTES, AnswerNotes, parse_answer_notes, suggestion_statuses, with_answered_by
from nn_gdocs.write_contained_file import _validate_contained_relative_parts, _write_contained_file
from nn_gdocs.write_mode__common import DirectWriteMode, RequestedWriteMode, WriteMode, _pick_write_mode, _refuse_direct_on_suggest, how_to_change

DOCS_API = "https://docs.googleapis.com/v1/documents"
DRIVE_API = "https://www.googleapis.com/drive/v3/files"
DRIVE_VALUES_TIMEOUT_S = 3.0  # Drive answered in 0.14 s in the median (2026-12-27)
_PROPERTIES_ONLY = {"fields": "properties", "supportsAllDrives": "true"}
_PROPERTIES_AND_SHARING = {"fields": "properties,permissionIds", "supportsAllDrives": "true"}
DRIVE_UPLOAD_API = "https://www.googleapis.com/upload/drive/v3/files"
USERINFO_API = "https://www.googleapis.com/oauth2/v2/userinfo"
# Inside the NN folder, trash accepts only docs whose titles mark them as an agent's throwaway.
NN_FOLDER_TRASHABLE_TITLE_PREFIXES = ("NN Test \u2014", "trial_", "[EXP COPY]")
# trash's user-approved path appends one JSON line here before each trash it makes.
TRASH_APPROVED_BY_USER_LOG = Path.home() / ".local" / "state" / "nn-gdocs" / "trash-approved-by-user.jsonl"
TRASH_JUNK_LOG = TRASH_APPROVED_BY_USER_LOG.with_name("trash-junk.jsonl")
TRASHED_DOCS_DIR = Path.home() / ".local" / "state" / "NN_logs" / "tools" / "gdocs_tools" / "trashed_docs"  # kept for good
# One line for each doc that create made. Most agents share a Google account, so Drive can't say which agent made a doc.
CREATED_DOCS_LOG = Path.home() / ".local" / "state" / "nn-gdocs" / "created_docs.jsonl"
_MAX_FOLDER_DEPTH = 32
APPEND_REVISION_CONFLICT_ATTEMPTS = 3
READ_BEFORE_RETRY = "Read the doc before trying again, or the change may be made twice."
LOOK_BEFORE_CREATING_AGAIN = "Look for the title in the folder before trying again, or there may be two docs."
# Google counts each account's reads and its writes by the minute. Together the waits for one request stay under the 60 seconds after which NN's programs stop nn-gdocs.
RATE_LIMIT_WAITS_S = (5, 15, 25)
NO_CONNECTION_ERRORS = (httpx.ConnectTimeout, httpx.ConnectError)  # nothing was sent; a failed TLS handshake is one of these too
NO_CONNECTION_WAITS_S = (1, 3)
READ_NO_ANSWER_WAITS_S = (1,)
# Google gives no reason when it refuses an insert into a full doc. A doc was refused at 1.55 million
# characters, so a precondition refusal on a doc past this size is reported as a full doc.
FULL_DOC_MIN_CHARS = 1_000_000
GOOGLE_DOC_MIME_TYPE = "application/vnd.google-apps.document"
DOCX_MIME_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DOCX_EXPORT_TIMEOUT_S = 120.0
GOOGLE_FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"
FOLDERS_PER_LIST_QUERY = 40  # keeps the files.list query well under Drive's length limit
PERMISSION_IDS_OF_ANYONE = frozenset({"anyoneWithLink", "anyone"})  # the IDs that Drive gives to a sharing with anyone: by link, and also found by a search


def _direct_in_header(
    raw: dict[str, Any], start: int, end: int, text: str, *, at_start: bool, place: ParagraphPlace, tab_id: str | None, tab_id_only: bool
) -> bool:
    """Return whether writing text over [start, end) is a header change an agent may make directly on a #suggest doc."""
    new = parse_new_text(text, place, at_start=at_start)
    return not new.marked_lines and may_edit_header_directly(_tab_body(raw, tab_id, tab_id_only), [(start, end, new.plain)])


def _same_in_accepted_text(raw: dict[str, Any], find: str, target: TextRange, *, occurrence: int | None, tab_id: str | None, tab_id_only: bool) -> bool:
    """Return whether find is at the same place when pending insertions are left out, as a direct edit reads the doc."""
    try:
        live = find_text_range(raw, find, occurrence=occurrence, tab_id=tab_id, tab_id_only=tab_id_only, skip_suggested_insertions=True)
    except ValueError:  # not there, or split by a pending insertion
        return False
    return (live.start_index, live.end_index) == (target.start_index, target.end_index)


class _OpenEdit(NamedTuple):
    """A doc as an edit read it, with the text that the edit is about."""

    doc_id: str
    effective_tab: str | None
    tab_id_only: bool
    raw: dict[str, Any]
    how_to_change: str
    write_mode: WriteMode
    mode_reason: str | None
    found: TextRange


@dataclasses.dataclass(kw_only=True)
class WriteResult:
    output_state: str = "ok"
    changed: bool = True
    dry_run: bool = False
    document_id: str
    url: str
    write_mode: str
    revision_id: str | None = None
    comment_update_state: str | None = None
    replies: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    cold_read: str | None = None  # a reminder, when the doc needs a cold read as it stood just before this write
    mode_reason: str | None = None  # set when the mode was picked from the doc's tag (AUTO)
    warnings: list[str] = dataclasses.field(default_factory=list)
    page_words: dict[str, int] | None = None  # this and the next one: see page_words__common.py; to_dict leaves them out when they don't apply
    page_growth: str | None = None
    how_to_change: str | None = None  # only the command prints it, so to_dict leaves it out
    is_agent_settled: bool = False  # not in to_dict either: by the read before this write, notified_agents.py needn't note the calling agent

    def to_dict(self) -> dict[str, Any]:
        """The result as commands print it and MCP tools return it."""
        without = {"how_to_change", "is_agent_settled", *(name for name in ("page_words", "page_growth") if getattr(self, name) is None)}
        shown = {name: value for name, value in dataclasses.asdict(self).items() if name not in without}
        return {**shown, "revision_id": revision_of({"documentId": self.document_id, "revisionId": self.revision_id})}


_NO_NN_FOLDER = (
    "no NN folder is configured, so it cannot tell whether the doc is in it. NN_GDOCS_DEFAULT_FOLDER names the folder, "
    "or folder_id in ~/.config/nn-agents/nn-agents.json if that variable is not set at all (set but empty, it means no folder)."
)
# In a result, the title that a doc was found by, and the doc's ID: of the doc itself, and of the doc that a new one goes beside.
FOUND_DOC_FIELDS = ("resolved_from_title", "document_id")
FOUND_BESIDE_FIELDS = ("beside_resolved_from_title", "beside_document_id")
# These fields for the docs that the running command or MCP tool has found by title so far. They go into its result, or its error.
found_by_title: contextvars.ContextVar[dict[str, str]] = contextvars.ContextVar("found_by_title")


def note_found_by_title(title: str, doc_id: str) -> None:
    found_by_title.set(dict(zip(FOUND_DOC_FIELDS, (title, doc_id), strict=True)))


def find_doc_id_of_title(doc_ref: str, open_client: Callable[[], GoogleDocsClient]) -> tuple[str, str | None]:
    """``(doc ID or URL, title it was found by)``; a client is opened only for a title."""
    if not is_doc_title(doc_ref, nn_folder()):
        return doc_ref, None
    with open_client() as client:
        return client.resolve_doc_title(doc_ref, nn_folder())


def read_doc_by_ID_or_title(
    client: GoogleDocsClient, doc_ref: str, *, note_found: Callable[[str, str], None] = note_found_by_title, **options: Any
) -> dict[str, Any]:
    """``client.read_doc`` with these options, for a doc's ID, URL or exact title. ``note_found`` gets the title and the ID before the read can fail.

    While Drive looks up the title, the doc that the kept list of titles names is read already. That read counts only if Drive finds the same doc.
    """
    folder = nn_folder()
    if not is_doc_title(doc_ref, folder):
        return client.read_doc(doc_ref, **options)
    assert folder is not None
    guessed_id = guess_doc_id_of_title(extract_folder_id(folder), doc_ref.strip())
    client._headers()  # renews an old sign-in once, before two threads need it
    with ThreadPoolExecutor(1) as pool:
        early_read = pool.submit(client.read_doc, guessed_id, **options) if guessed_id else None
        doc_id, _ = client.resolve_doc_title(doc_ref, folder)
        note_found(doc_ref.strip(), doc_id)
        if early_read and doc_id == guessed_id:
            return early_read.result()
    return client.read_doc(doc_id, **options)


@functools.cache
def _shared_ssl_context() -> ssl.SSLContext:
    """One TLS context for every client: each new one leaves about 0.6 MB behind once it has connected, and a watch makes thousands of clients."""
    return httpx.create_ssl_context()


def doc_name_linker(client: GoogleDocsClient, *, doc_id: str | None, doc_title: str, colors_terms: bool = True) -> DocNameLinker:
    """The linker for one command's writes to one doc. Without an NN folder it links nothing, and without glossaries it colors nothing."""
    folder = nn_folder()

    def load_titles() -> dict[str, str]:
        assert folder is not None
        folder_id = extract_folder_id(folder)
        return load_doc_titles(folder_id, lambda: {f["id"]: f["name"] for f in client.list_folder(folder_id) if f.get("mimeType") == GOOGLE_DOC_MIME_TYPE})

    glossaries = green_glossary_ids(doc_id) if colors_terms else []

    def load_terms(glossary: str) -> list[str]:
        return load_glossary_terms(glossary, lambda: client.get_raw_doc(glossary, include_comments=False))

    def forget_titles() -> None:
        assert folder is not None
        delete_kept_titles(extract_folder_id(folder))

    return DocNameLinker(
        load_titles if folder else None,
        doc_id=doc_id,
        doc_title=doc_title,
        load_terms=load_terms,
        glossaries=glossaries,
        forget_titles=forget_titles if folder else None,
    )


@contextlib.contextmanager
def _titles_change() -> Iterator[None]:
    """Drop the kept list of titles after a write that changes a title, also when it is unclear whether the write landed."""
    try:
        yield
    finally:
        folder = nn_folder()
        if folder:
            with contextlib.suppress(ValueError):  # the write itself doesn't depend on this folder
                delete_kept_titles(extract_folder_id(folder))


def _warn_of_unverified_revision(preview: dict[str, Any], inline: dict[str, Any]) -> list[str]:
    """A warning if Google didn't say which version of a doc two reads gave, as it does for an account that may only comment."""
    if preview.get("revisionId") and inline.get("revisionId"):
        return []
    warning = (
        "Google gave no revisionId, because this account can't edit the doc. If someone edited the doc during this read, "
        "the text may not fit the rest of the result, such as applied_suggestion_ids."
    )
    return [warning]


def _is_open_to_anyone(file: dict[str, Any]) -> bool | None:
    """Whether anyone with its link can open a Drive file that was asked for permissionIds. None if Drive doesn't tell this account who can."""
    permission_ids = file.get("permissionIds")
    return None if permission_ids is None else not PERMISSION_IDS_OF_ANYONE.isdisjoint(permission_ids)


PendingSuggestions = Literal["mark", "apply", "exclude"]
SettledSuggestions = Literal["apply", "exclude"]
_PREVIEWS: dict[SettledSuggestions, str] = {"apply": "PREVIEW_SUGGESTIONS_ACCEPTED", "exclude": "PREVIEW_WITHOUT_SUGGESTIONS"}
TEXT_HAS_MARKS = (
    "The doc changed twice while it was read, so its text comes with its pending suggestions marked, as with --pending_suggestions mark "
    '(MCP: pending_suggestions="mark"): [+SUGGESTED_INS:...] is text that is only suggested, and [-SUGGESTED_DEL:...] is text that a suggestion deletes. '
    "To get the text without marks, read it again in a few minutes."
)


class _SettledDoc(NamedTuple):
    """What _get_raw_doc_with_suggestions_settled gives: one version of a doc twice."""

    inline: dict[str, Any]
    shown: dict[str, Any] | None  # with the tab's suggestions accepted or rejected; None if the doc changed twice during the read
    pending_ids: list[str]  # the tab's
    warnings: list[str]
    settled_as: SettledSuggestions | None = None  # None if nothing was pending


def _changed_twice(doc_id: str) -> RevisionConflictError:
    return RevisionConflictError(
        f"Doc {doc_id} changed twice while it was read, so its text with the suggestions accepted or left out and its list of suggestions don't fit together. "
        "Run the same command again once. If it fails the same way, someone may be editing the doc: try once more after some minutes."
    )


def _pending_suggestions_note(count: int, settled_as: SettledSuggestions) -> str:
    how = {"apply": "The text has them applied, as if they were accepted.", "exclude": "The text leaves them out, as if they were rejected."}[settled_as]
    return (
        f"This tab has {count} pending suggestion{'' if count == 1 else 's'}. {how} "
        'Before you change the page, read it with --pending_suggestions mark (MCP: pending_suggestions="mark"), which shows them.'
    )


class GoogleDocsClient:
    """HTTP client for Google Docs v1 + Drive v3 authenticated as one named agent."""

    def __init__(
        self,
        account: str | None = None,
        *,
        http_client: httpx.Client | None = None,
        force_refresh: bool = False,
    ) -> None:
        self.account = resolve_account(account)
        self._creds = load_credentials(self.account, force_refresh=force_refresh)
        self._owns_http = http_client is None
        self._http = http_client or httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0), verify=_shared_ssl_context())

    def close(self) -> None:
        """Close the underlying httpx.Client if owned by this GoogleDocsClient."""
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _headers(self) -> dict[str, str]:
        if getattr(self._creds, "valid", True) is False:
            self._creds = load_credentials(self.account)
        return {"Authorization": f"Bearer {self._creds.token}"}

    def _send(self, method: str, url: str, *, operation: str, **kwargs: Any) -> httpx.Response:
        """Send one request, and again after a failure that is safe to repeat. Each kind of failure has its own waits, one for each new try.

        Safe for a write too: Google does no part of a request that it refuses for its rate limit (HTTP 429 or 403), and without a
        connection nothing was sent. Safe only for a read (GET): no answer, or a broken one. A write may then have been done,
        so only the caller may send it again.
        """
        extra_headers = kwargs.pop("headers", {})
        rate_limit_waits = iter(RATE_LIMIT_WAITS_S)
        no_connection_waits = iter(NO_CONNECTION_WAITS_S)
        no_answer_waits = iter(READ_NO_ANSWER_WAITS_S if method == "GET" else ())
        while True:
            try:
                resp = self._http.request(method, url, headers={**self._headers(), **extra_headers}, **kwargs)
            except (httpx.LocalProtocolError, httpx.UnsupportedProtocol):
                # Its text can quote the Authorization header, so neither show it nor chain it.
                raise RuntimeError(f"{operation} wasn't sent: the request was malformed, for example by a line break in the access token.") from None
            except httpx.TransportError as exc:
                if (wait := next(no_connection_waits if isinstance(exc, NO_CONNECTION_ERRORS) else no_answer_waits, None)) is None:
                    raise
            else:
                if not _is_rate_limit(resp) or (wait := next(rate_limit_waits, None)) is None:
                    return resp
                wait += random.uniform(0, 2)  # keeps agents that share an account from trying again together
            sleep(wait)

    def _request(self, method: str, url: str, *, operation: str, if_unconfirmed: str = READ_BEFORE_RETRY, **kwargs: Any) -> dict[str, Any]:
        """Send one request. A write (any method but GET) that gets no clear answer raises WriteUnconfirmedError, ending in if_unconfirmed."""
        is_write = method != "GET"
        try:
            resp = self._send(method, url, operation=operation, **kwargs)
        except httpx.TransportError as exc:
            if not is_write:
                raise
            why = " ".join(f"{type(exc).__name__}: {exc}".split())
            if not isinstance(exc, NO_CONNECTION_ERRORS):
                raise WriteUnconfirmedError(f"Google gave no clear answer to {operation} ({why}), so it may have landed", if_unconfirmed) from exc
            raise RuntimeError(f"Nothing was sent, because no connection to Google came about for {operation} ({why}).") from exc
        if resp.status_code == 404 or not is_write and url.startswith(DOCS_API) and _is_unshared_doc(resp):
            raise ApiNotFoundError(_not_found_message(operation, resp, url, self.account))
        if _is_revision_mismatch_response(resp):
            raise RevisionConflictError(f"The doc changed after it was read, so nothing was written ({operation}, HTTP 400). Read it again before retrying.")
        if _is_precondition_refusal(resp):
            raise ApiPreconditionError(_safe_api_error_message(operation, resp))
        if resp.status_code >= 500:
            message = _safe_api_error_message(operation, resp)
            if is_write:
                raise WriteUnconfirmedError(f"Google gave no clear answer ({message}), so the write may have landed", if_unconfirmed)
            raise ApiServerError(message)
        if resp.status_code >= 400:
            raise RuntimeError(_safe_api_error_message(operation, resp))
        return resp.json() if resp.content else {}

    def _resolve_doc_and_tab(self, doc_id_or_url: str, tab_id: str | None) -> tuple[str, str | None, bool]:
        doc_id, url_tab = extract_doc_and_tab(doc_id_or_url)
        if tab_id is not None:
            if not tab_id.strip():
                raise ValueError("Tab selector must not be empty.")
            return doc_id, tab_id, False
        if url_tab is not None:
            return doc_id, url_tab, True
        return doc_id, None, False

    def export_markdown(
        self,
        doc_id_or_url: str,
        *,
        output_path: str | Path | None = None,
        allowed_dir: str | Path | None = None,
        overwrite: bool = True,
        tab_id: str | None = None,
        pending_suggestions: Literal["exclude", "apply"] = "exclude",
    ) -> dict[str, Any]:
        """Export a Google Doc to Markdown.

        By default (``pending_suggestions="exclude"``), fetches the document through
        Docs API v1 with ``suggestionsViewMode=PREVIEW_WITHOUT_SUGGESTIONS`` so only already-accepted text is exported. Pass ``pending_suggestions="apply"`` to
        export via ``PREVIEW_SUGGESTIONS_ACCEPTED`` with every pending suggestion cleanly
        applied (recording ``applied_suggestion_ids`` from the selected tab in the result JSON).
        """
        if pending_suggestions not in ("exclude", "apply"):
            raise ValueError(f"Invalid pending_suggestions {pending_suggestions!r}; expected 'exclude' or 'apply'.")

        doc_id, effective_tab, tab_id_only = self._resolve_doc_and_tab(doc_id_or_url, tab_id)
        validated_root_and_parts: tuple[Path, tuple[str, ...]] | None = None
        if output_path is not None and allowed_dir is not None:
            validated_root_and_parts = _validate_contained_relative_parts(output_path, allowed_dir)

        extra_fields: dict[str, Any] = {}
        applied_suggestion_ids: list[str] | None = None
        warnings: list[str] = []
        frozen = read_frozen_page(doc_id)
        if frozen:
            raw = with_text_of_file(with_page_file(self.get_raw_doc(doc_id, include_comments=False), frozen))
            applied_suggestion_ids = [] if pending_suggestions == "apply" else None
            extra_fields |= text_from(raw)
        elif pending_suggestions == "apply":
            settled = self._get_raw_doc_with_suggestions_settled(doc_id, effective_tab, tab_id_only, lambda: "apply", include_comments=False)
            if settled.shown is None:
                raise _changed_twice(doc_id)
            raw = settled.shown
            warnings += settled.warnings
            applied_suggestion_ids = settled.pending_ids
        else:
            raw = self.get_raw_doc(doc_id, include_comments=False, suggestions_view_mode="PREVIEW_WITHOUT_SUGGESTIONS")
        warnings += [UNDECIDED_TEXT_IN_FILE] if frozen and pending_suggestions == "exclude" else []
        warnings += kept_elsewhere_warnings()
        drop_notified_entry(raw)
        rendered = render_accepted_markdown(raw, tab_id=effective_tab, tab_id_only=tab_id_only)
        markdown = frozen.markdown if frozen else rendered.markdown
        export_mode = "docs_suggestions_applied" if pending_suggestions == "apply" else "docs_accepted"
        extra_fields["pending_suggestions"] = pending_suggestions
        extra_fields["tab_id"] = rendered.tab_id
        extra_fields["tab_count"] = rendered.tab_count
        extra_fields["dropped_elements"] = rendered.dropped_elements
        if applied_suggestion_ids is not None:
            extra_fields["applied_suggestion_ids"] = applied_suggestion_ids
        if rendered.skipped_tabs:
            extra_fields["skipped_tabs"] = rendered.skipped_tabs
            warnings.append(
                f"Exported tab {rendered.tab_id!r} (1 of {rendered.tab_count} tabs); "
                f"skipped {len(rendered.skipped_tabs)} other tab(s). Pass --tab to export another tab."
            )
        if rendered.dropped_elements:
            parts = [f"{k}={v}" for k, v in sorted(rendered.dropped_elements.items())]
            warnings.append(f"Dropped non-Markdown element(s): {', '.join(parts)}.")
        if warnings:
            extra_fields["warnings"] = warnings

        result: dict[str, Any] = {
            "output_state": "ok",
            "document_id": doc_id,
            "url": doc_url(doc_id),
            "export_mode": export_mode,
            **extra_fields,
            "bytes": len(markdown.encode()),
        }
        if output_path is not None:
            if validated_root_and_parts is not None:
                root, rel_parts = validated_root_and_parts
                written = _write_contained_file(root, rel_parts, markdown, overwrite=overwrite)
            else:
                dest = Path(output_path).expanduser()
                dest.parent.mkdir(parents=True, exist_ok=True)
                data = markdown.encode("utf-8")
                if not overwrite:
                    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                    if hasattr(os, "O_NOFOLLOW"):
                        flags |= os.O_NOFOLLOW
                    try:
                        fd = os.open(dest, flags, 0o600)
                    except FileExistsError as exc:
                        raise ExportTargetExistsError(f"Refusing to overwrite existing file at {dest}. Pass overwrite=True to replace it.") from exc
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(data)
                        fh.flush()
                        os.fsync(fh.fileno())
                else:
                    tmp_dest = dest.parent / f".nn-gdocs-{uuid.uuid4().hex}.tmp"
                    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                    if hasattr(os, "O_NOFOLLOW"):
                        flags |= os.O_NOFOLLOW
                    fd = os.open(tmp_dest, flags, 0o600)
                    try:
                        with os.fdopen(fd, "wb") as fh:
                            fh.write(data)
                            fh.flush()
                            os.fsync(fh.fileno())
                        os.replace(tmp_dest, dest)
                    except Exception:
                        try:
                            tmp_dest.unlink(missing_ok=True)
                        except OSError:
                            pass
                        raise
                written = dest
            result["output_path"] = str(written)
        else:
            result["markdown"] = markdown
        return result

    def whoami(self) -> dict[str, Any]:
        """Return the authenticated Google email and profile for this account."""
        info = self._request("GET", USERINFO_API, operation="oauth2.userinfo")
        return {
            "output_state": "ok",
            "account": self.account,
            "email": info.get("email"),
            "name": info.get("name"),
        }

    def get_drive_user_identity(self) -> dict[str, Any]:
        """Return the authenticated Drive user's displayName, emailAddress, and permissionId."""
        data = self._request(
            "GET",
            "https://www.googleapis.com/drive/v3/about",
            operation="drive.about.get",
            params={"fields": "user(displayName,emailAddress,permissionId)"},
        )
        user = data.get("user") if isinstance(data, dict) else None
        user = user if isinstance(user, dict) else {}
        return {
            "account": self.account,
            "display_name": user.get("displayName"),
            "email": user.get("emailAddress"),
            "permission_id": user.get("permissionId"),
        }

    def probe_file_version(self, doc_id_or_url: str) -> dict[str, Any]:
        """Lightweight Drive metadata probe returning version, modifiedTime, and lastModifyingUser."""
        doc_id = extract_doc_id(doc_id_or_url)
        data = self._request(
            "GET",
            f"{DRIVE_API}/{doc_id}",
            operation="drive.files.get(version)",
            params={
                "fields": f"id,name,version,modifiedTime,{LAST_MODIFYING_USER_FIELD}",
                "supportsAllDrives": "true",
            },
        )
        return {
            "document_id": data.get("id") or doc_id,
            "name": data.get("name"),
            "version": str(data["version"]) if data.get("version") is not None else None,
            "modified_time": data.get("modifiedTime"),
            "last_modifying_user": last_modifying_user(data),
        }

    def list_comments_since(
        self,
        doc_id_or_url: str,
        *,
        start_modified_time: str | None = None,
        page_size: int = 100,
    ) -> list[dict[str, Any]]:
        """List non-deleted Drive comments (and replies) modified at or after ``start_modified_time``."""
        doc_id = extract_doc_id(doc_id_or_url)
        comments: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            params: dict[str, Any] = {
                "includeDeleted": "false",
                "pageSize": page_size,
                "fields": (
                    "nextPageToken,comments(id,createdTime,modifiedTime,resolved,deleted,"
                    "quotedFileContent/value,author(displayName,emailAddress,permissionId,me),"
                    "content,replies(id,createdTime,modifiedTime,deleted,action,"
                    "author(displayName,emailAddress,permissionId,me),content))"
                ),
            }
            if start_modified_time:
                params["startModifiedTime"] = start_modified_time
            if page_token:
                params["pageToken"] = page_token
            data = self._request(
                "GET",
                f"{DRIVE_API}/{doc_id}/comments",
                operation="drive.comments.list",
                params=params,
            )
            comments.extend(data.get("comments") or [])
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        return comments

    def probe_doc(
        self,
        doc_id_or_url: str,
        *,
        include_comments: bool = False,
    ) -> dict[str, Any]:
        """Single-shot lightweight probe returning Drive version metadata and optional recent comments.

        Comments are fetched only when ``include_comments=True``,
        so default metadata probes stay tiny and never dump every comment into agent context.
        """
        meta = self.probe_file_version(doc_id_or_url)
        result: dict[str, Any] = {
            "output_state": "ok",
            **meta,
            "url": doc_url(str(meta["document_id"])),
        }
        if include_comments:
            result["comments"] = self.list_comments_since(doc_id_or_url)
        return result

    def list_folder(self, folder_id_or_url: str, *, page_size: int = 100) -> list[dict[str, Any]]:
        """List all non-trashed files in a Drive folder and every folder below it, newest first.

        Each file gets ``folder``, its path below the listed folder ("" at the top, ``merge/docs`` deeper).
        Folders themselves are not listed; list_folder_tree gives them too.
        """
        return self.list_folder_tree(folder_id_or_url, page_size=page_size)[0]

    def list_folder_tree(
        self, folder_id_or_url: str, *, page_size: int = 100, drive_values: bool = False, open_to_anyone: bool = False, only_folders: bool = False
    ) -> tuple[list[dict[str, Any]], dict[str, str]]:
        """The files as ``list_folder`` gives them, and the path of each folder below the listed one, by its ID.

        With ``drive_values``, each Google Doc has what its Drive properties hold (see doc_drive_values). With ``open_to_anyone``,
        each file says whether anyone with its link can open it: None if Drive doesn't tell this account who can. ``only_folders`` leaves out the files.
        """
        more_fields = (",properties" if drive_values else "") + (",permissionIds" if open_to_anyone else "")
        paths = {extract_folder_id(folder_id_or_url): ""}
        level = list(paths)
        files: list[dict[str, Any]] = []
        while level:
            next_level: list[str] = []
            for start in range(0, len(level), FOLDERS_PER_LIST_QUERY):
                batch = level[start : start + FOLDERS_PER_LIST_QUERY]
                for item in self._list_folder_children(batch, page_size, more_fields, only_folders=only_folders):
                    parent = next((p for p in item.pop("parents", []) if p in batch), batch[0])
                    if item.get("mimeType") != GOOGLE_FOLDER_MIME_TYPE:
                        values: dict[str, Any] = (
                            {"drive_values": parse_drive_values(item).as_JSON()} if drive_values and item.get("mimeType") == GOOGLE_DOC_MIME_TYPE else {}
                        )
                        item.pop("properties", None)
                        if open_to_anyone:
                            values["open_to_anyone"] = _is_open_to_anyone(item)
                            item.pop("permissionIds", None)
                        files.append({**item, "folder": paths[parent], **values})
                    elif item["id"] not in paths:
                        paths[item["id"]] = f"{paths[parent]}/{item['name']}".lstrip("/")
                        next_level.append(item["id"])
            level = next_level
        files = with_times_of_files(files)
        return sorted(files, key=lambda f: f.get("modifiedTime", ""), reverse=True), {folder: path for folder, path in paths.items() if path}

    def _list_folder_children(self, folder_ids: list[str], page_size: int, more_fields: str, *, only_folders: bool) -> list[dict[str, Any]]:
        """Every non-trashed file and folder directly inside any of ``folder_ids``."""
        parents = " or ".join(f"'{folder_id}' in parents" for folder_id in folder_ids)
        kind = f" and mimeType = '{GOOGLE_FOLDER_MIME_TYPE}'" if only_folders else ""
        return self._list_files(f"({parents}) and trashed = false{kind}", f"id,name,mimeType,modifiedTime,webViewLink,parents{more_fields}", page_size)

    def _list_files(self, query: str, fields: str, page_size: int = 100) -> list[dict[str, Any]]:
        """Every file that matches a query of Drive, from all pages of the answer."""
        params: dict[str, Any] = {
            "q": query,
            "fields": f"nextPageToken,files({fields})",
            "orderBy": "createdTime",  # an order that edits don't change, so no file moves between pages during the listing
            "pageSize": page_size,
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        files: list[dict[str, Any]] = []
        while True:
            data = self._request("GET", DRIVE_API, operation="drive.files.list", params=params)
            files.extend(data.get("files", []))
            if not data.get("nextPageToken"):
                return files
            params = {**params, "pageToken": data["nextPageToken"]}

    def resolve_doc_title(self, doc_id_or_url: str, folder_id_or_url: str | None) -> tuple[str, str | None]:
        """Return ``(doc ID or URL, title it was resolved from)``.

        A doc ID or URL passes through untouched, with no Drive call. For anything else (is_doc_title), Drive is asked for the Google Docs
        with exactly that title, and those in ``folder_id_or_url`` (the NN folder) or a folder below it count; no match or more than one
        is refused, so a read or a write never lands on a guess.
        """
        if not is_doc_title(doc_id_or_url, folder_id_or_url):
            return doc_id_or_url, None
        title = doc_id_or_url.strip()
        assert folder_id_or_url is not None  # without a folder nothing is a title
        folder_id = extract_folder_id(folder_id_or_url)
        name = title.replace("\\", r"\\").replace("'", r"\'")
        found = self._list_files(f"name = '{name}' and mimeType = '{GOOGLE_DOC_MIME_TYPE}' and trashed = false", "id,name,parents")
        docs = [f for f in found if f.get("name") == title]  # Drive ignores letter case
        if docs:
            parents = {parent for f in docs for parent in f.get("parents") or []}
            folder_ids = load_folder_ids(folder_id, parents, lambda: {folder_id, *self.list_folder_tree(folder_id, only_folders=True)[1]})
            docs = [f for f in docs if not folder_ids.isdisjoint(f.get("parents") or [])]
        if not docs:
            raise TargetNotFoundError(
                f"{title!r} is not a doc ID or URL, and no Google Doc in the NN folder has exactly that title. "
                "Pass a doc ID, URL or exact title; list-folder (MCP gdocs_list_folder) lists the folder's titles and IDs."
            )
        if len(docs) > 1:
            ids = ", ".join(f["id"] for f in docs)
            raise ValueError(f"{len(docs)} Google Docs in the NN folder are titled {title!r} ({ids}); pass the ID of the one you mean.")
        return docs[0]["id"], title

    def get_raw_doc(
        self,
        doc_id_or_url: str,
        *,
        include_comments: bool = True,
        suggestions_view_mode: str = "SUGGESTIONS_INLINE",
    ) -> dict[str, Any]:
        """Fetch raw Google Doc JSON including tabs, suggestions view mode, and optional comments."""
        doc_id = extract_doc_id(doc_id_or_url)
        params: dict[str, str] = {
            "suggestionsViewMode": suggestions_view_mode,
            "includeTabsContent": "true",
        }
        if include_comments:
            params["commentsViewMode"] = "COMMENTS_VIEW_MODE_INCLUDED"
        return self._request("GET", f"{DOCS_API}/{doc_id}", operation="docs.documents.get", params=params)

    def _get_raw_doc_with_suggestions_settled(
        self, doc_id: str, tab_id: str | None, tab_id_only: bool, choose: Callable[[], SettledSuggestions], *, include_comments: bool
    ) -> _SettledDoc:
        """The same version of a doc twice: as it is, with the suggestions inline, and with every pending suggestion accepted or rejected, as ``choose`` says.

        The second is asked for only if the tab has pending suggestions. Only the first can have the comments: Google refuses to give them
        with a preview (HTTP 400).
        """
        for _ in range(2):  # once more if someone edited the doc between the two reads
            inline = self.get_raw_doc(doc_id, include_comments=include_comments)
            pending_ids = collect_tab_suggestion_ids(inline, tab_id=tab_id, tab_id_only=tab_id_only)
            if not pending_ids:
                return _SettledDoc(inline, inline, [], [])
            settled_as = choose()
            preview = self.get_raw_doc(doc_id, include_comments=False, suggestions_view_mode=_PREVIEWS[settled_as])
            if preview.get("revisionId") == inline.get("revisionId"):
                return _SettledDoc(inline, preview, pending_ids, _warn_of_unverified_revision(preview, inline), settled_as)
        return _SettledDoc(inline, None, pending_ids, [])

    def read_doc(
        self,
        doc_id_or_url: str,
        *,
        tab_id: str | None = None,
        short_links: bool = False,
        drive_values: bool = False,
        pending_suggestions: PendingSuggestions | None = None,
    ) -> dict[str, Any]:
        """Read a Google Doc and return text, links, comments, threads, and what became of its pending suggestions.

        With ``short_links``, a link to an NN doc by its title reads as [[TITLE]], and ``links`` leaves it out. With ``drive_values``, the
        result also has the doc's owner, last full review, approval and notified agents, which Drive is asked for while Google Docs gives the text.

        ``pending_suggestions`` says how the text, and all that is taken from it, shows the tab's pending suggestions: "mark" with marks, "apply" as if
        they were accepted, and "exclude" as if they were rejected. The comments and threads are the same in all three. None is the default: "exclude"
        for a doc that anyone with its link can open, or when Drive doesn't say who can, and otherwise "apply", also when Drive doesn't answer.
        Only then does a doc that keeps changing during the read give its text with marks and a warning; otherwise that is a conflict.
        """
        if pending_suggestions not in (None, "mark", "apply", "exclude"):
            raise ValueError(f"Invalid pending_suggestions {pending_suggestions!r}; expected 'mark', 'apply' or 'exclude'.")
        doc_id, effective_tab, tab_id_only = self._resolve_doc_and_tab(doc_id_or_url, tab_id)
        self._headers()  # renews an old sign-in once, before two threads need it
        with ThreadPoolExecutor(1) as pool:
            ask_drive = functools.cache(lambda: pool.submit(self._try_drive_file, doc_id))
            if drive_values:
                ask_drive()

            def choose() -> SettledSuggestions:
                if pending_suggestions in ("apply", "exclude"):
                    return pending_suggestions
                file, _ = ask_drive().result()
                return "apply" if file is None or _is_open_to_anyone(file) is False else "exclude"

            frozen = read_frozen_page(doc_id)
            if frozen:
                raw = with_page_file(self.get_raw_doc(doc_id, include_comments=True), frozen)
                settled = _SettledDoc(raw, with_text_of_file(raw), [], [])
            elif pending_suggestions == "mark":
                raw = self.get_raw_doc(doc_id, include_comments=True)
                settled = _SettledDoc(raw, None, [], [])
            else:
                settled = self._get_raw_doc_with_suggestions_settled(doc_id, effective_tab, tab_id_only, choose, include_comments=True)
                raw = settled.inline
                if settled.shown is None and pending_suggestions is not None:
                    raise _changed_twice(doc_id)
            values: dict[str, Any] = {}
            if drive_values:
                file, why_not = ask_drive().result()
                values = shown_doc_values(raw, None if file is None else parse_drive_values(file), why_not)
                if notes := parse_answer_notes(file or {}):
                    values[ANSWER_NOTES] = (notes, suggestion_statuses(raw))
        short = {"is_short_link": doc_name_linker(self, doc_id=doc_id, doc_title="").is_short_link} if short_links else {}
        shown = raw if settled.shown is None else settled.shown
        out = render_document_markdown(shown, tab_id=effective_tab, tab_id_only=tab_id_only, **short)
        if frozen:
            out |= {"text": frozen.markdown, "header_before_first_hr": frozen.header, "links": frozen.links, **text_from(raw)}
        if settled.settled_as:
            out = {"pending_suggestions_note": _pending_suggestions_note(len(settled.pending_ids), settled.settled_as), **out}
        if settled.shown is not None:
            out["applied_suggestion_ids"] = settled.pending_ids if settled.settled_as == "apply" else []
            out["suggestion_threads"] = raw.get("suggestions", [])
            if settled.warnings:
                out["warnings"] = settled.warnings
        elif pending_suggestions is None:
            out["warnings"] = [TEXT_HAS_MARKS]
        out["comments"] = comments_with_text_gone(raw)
        out["output_state"] = "ok"
        out["url"] = doc_url(str(out["document_id"]))
        out["cold_read"] = cold_read_line(raw)
        out["how_to_change"] = how_to_change(raw, effective_tab, tab_id_only)
        # A caller that asks for the marks, or for the text without suggestions, wants to know what the user has decided on.
        of_file = [UNDECIDED_TEXT_IN_FILE] if frozen and pending_suggestions in ("mark", "exclude") else []
        if more_warnings := [*of_file, *page_list_warnings()]:
            out["warnings"] = [*out.get("warnings", []), *more_warnings]
        return {**out, **values}

    def get_drive_values(self, doc_id: str) -> DriveValues:
        """What Drive's file properties hold of the doc (see doc_drive_values)."""
        return parse_drive_values(self._get_drive_properties(doc_id))

    def get_answer_notes(self, doc_id: str) -> AnswerNotes:
        """Which suggestion answers which comment of the doc, as Drive's file properties have it (see suggestion_answers__common)."""
        return parse_answer_notes(self._get_drive_properties(doc_id))

    def _get_drive_properties(self, doc_id: str) -> dict[str, Any]:
        return self._request("GET", f"{DRIVE_API}/{doc_id}", operation="drive.files.get(properties)", params=_PROPERTIES_ONLY)

    def _try_drive_file(self, doc_id: str) -> tuple[dict[str, Any] | None, str | None]:
        """The doc's file in Drive, with its properties and permissionIds, or None and why not. It is only an extra to a read, so it is asked once, and not for long."""
        try:
            resp = self._http.request("GET", f"{DRIVE_API}/{doc_id}", headers=self._headers(), params=_PROPERTIES_AND_SHARING, timeout=DRIVE_VALUES_TIMEOUT_S)
            if resp.status_code == 200:
                return resp.json(), None
            why = f"HTTP {resp.status_code}"
        except (httpx.HTTPError, ValueError) as exc:
            why = type(exc).__name__
        return (
            None,
            f"Drive didn't give the doc's owner, last full review, approval and notified agents ({why}), so they aren't known. Read again if you need them.",
        )

    def set_drive_properties(self, doc_id: str, properties: dict[str, str | None]) -> None:
        """Set some of the file's Drive properties, and take away those that are None. The others stay."""
        self._request(
            "PATCH",
            f"{DRIVE_API}/{doc_id}",
            operation="drive.files.update(properties)",
            if_unconfirmed="",
            params=_PROPERTIES_ONLY,
            json={"properties": properties},
        )

    def cold_read_check(self, doc_id_or_url: str, *, folder_id_or_url: str | None, with_text: bool = False, with_activity: bool = False) -> dict[str, Any]:
        """Say whether a doc has changed since its last cold read (see ``cold_read_check``); a doc outside the folder is exempt.

        ``with_activity`` adds ``activity``, when the doc was last changed and commented on (see ``read_doc_activity``).
        """
        doc_id = extract_doc_id(doc_id_or_url)
        raw = with_page_file(self.get_raw_doc(doc_id, include_comments=True))

        def in_nn_folder() -> bool | None:
            if not folder_id_or_url:
                return None
            fields = {"fields": "parents", "supportsAllDrives": "true"}
            meta = self._request("GET", f"{DRIVE_API}/{doc_id}", operation="drive.files.get(cold-read check)", params=fields)
            return self._is_in_folder(meta.get("parents") or [], extract_folder_id(folder_id_or_url))

        result = {
            **check_cold_read(raw, in_nn_folder=in_nn_folder),
            "doc_id": doc_id,
            "title": raw.get("title"),
            "revision_id": revision_of(raw),
            **text_from(raw),
            "fingerprint": text_fingerprint(raw, suggestions_accepted=True),
        }
        if warnings := kept_elsewhere_warnings():
            result["warnings"] = warnings
        if with_text:
            result["text"] = cold_read_text(raw)
        if with_activity:
            result["activity"], why_unknown = read_doc_activity(self, doc_id, raw.get("suggestions") or [], agent_account_matcher)
            result["reasons"] = [*result["reasons"], *why_unknown]
            if frozen := page_file_of(raw):
                result["activity"]["text_changed_at"] = frozen.written_at.strftime("%Y-%m-%dT%H:%M:%SZ")
        return result

    def _folder_of(self, doc_id: str) -> str:
        meta = self._request(
            "GET", f"{DRIVE_API}/{doc_id}", operation="drive.files.get(folder)", params={"fields": "parents,trashed", "supportsAllDrives": "true"}
        )
        if meta.get("trashed") or not meta.get("parents"):
            why = "it is in the trash" if meta.get("trashed") else "this account can't see its folder"
            raise ValueError(f"Can't create a doc beside {doc_id}: {why}. Nothing was created; pass the folder instead.")
        return str(meta["parents"][0])

    def create_doc(
        self,
        title: str,
        *,
        folder_id_or_url: str | None = None,
        beside_doc_id_or_url: str | None = None,
        markdown: str | None = None,
        pageless: bool = True,
    ) -> dict[str, Any]:
        """Create a Google Doc (optionally seeded from Markdown and formatted Pageless with tables fitted to the fewest lines).

        ``beside_doc_id_or_url`` puts it in that doc's folder; it can't be combined with ``folder_id_or_url``.
        """
        if beside_doc_id_or_url is not None:
            folder_id_or_url = self._folder_of(extract_doc_id(beside_doc_id_or_url))
        metadata: dict[str, Any] = {
            "name": title,
            "mimeType": "application/vnd.google-apps.document",
        }
        if folder_id_or_url:
            metadata["parents"] = [extract_folder_id(folder_id_or_url)]

        names = doc_name_linker(self, doc_id=None, doc_title=title)
        if markdown is not None:
            markdown = names.color_terms_in_markdown(names.link_names_in_markdown(names.write_out_short_links(markdown, markdown=True)))
            markdown = keep_angle_brackets(markdown)  # last, because the steps before it skip text between < and >
        guide = names.writing_guide()  # before the new doc makes the kept list of titles out of date
        with _titles_change():
            created = self._create_file(metadata, markdown)

        doc_id = created["id"]
        created_url = doc_url(doc_id)
        created_title = created.get("name", title)
        try:
            self._record_created_doc(doc_id, created_title)
        except OSError as exc:
            names.warnings.append(f"The doc was created, but {CREATED_DOCS_LOG} doesn't say who made it, because it can't be written ({exc}).")
        table_warnings: list[str] = []
        if pageless or markdown:
            try:
                raw_doc = self.get_raw_doc(doc_id, include_comments=False) if markdown else None
                requests: list[dict[str, Any]] = []
                if raw_doc is not None:
                    # Markdown import makes "-" glyph bullets with no space between items.
                    requests.extend(build_list_restyle_requests(raw_doc))
                    requests.extend(build_list_spacing_requests(raw_doc))
                if pageless and raw_doc is not None:
                    plan = plan_table_column_widths(raw_doc, pageless=True)
                    table_warnings = plan["warnings"]
                    requests = [build_pageless_request(plan["tab_id"]), *plan["requests"], *requests]
                elif pageless:
                    requests = [build_pageless_request(None)]
                payload: dict[str, Any] = {"requests": requests}
                if raw_doc is not None:  # the positions in the requests fit only the version that was read
                    payload["writeControl"] = {"requiredRevisionId": raw_doc["revisionId"]}
                if requests:
                    self.batch_update(doc_id, payload)
            except (RuntimeError, ValueError, httpx.HTTPError) as exc:
                raise RuntimeError(
                    f"Created Google Doc {doc_id} ({created_url}), but failed to apply "
                    f"Pageless/table/list formatting (do not retry create blindly or you will create a duplicate): {exc}"
                ) from exc

        result: dict[str, Any] = {
            "output_state": "ok",
            "changed": True,
            "document_id": doc_id,
            "title": created_title,
            "url": created_url,
            "folder_id": metadata.get("parents", [None])[0],  # None: the account's own Drive
            "pageless": pageless,
            "warnings": names.warnings,
        }
        if table_warnings:
            result["table_warnings"] = table_warnings
        if guide:
            result["writing_guide"] = guide
        return result

    def _record_created_doc(self, doc_id: str, title: str) -> None:
        entry = {
            "doc_id": doc_id,
            "title": title,
            "account": self.account,
            "agent": os.environ.get("NN_AGENT_NAME") or None,  # named_agent_start sets it
            "created_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        CREATED_DOCS_LOG.parent.mkdir(parents=True, exist_ok=True)
        with CREATED_DOCS_LOG.open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _create_file(self, metadata: dict[str, Any], markdown: str | None) -> dict[str, Any]:
        """Create the Drive file, with ``markdown`` imported as its text if given."""
        fields = {"fields": "id,name,webViewLink", "supportsAllDrives": "true"}
        if markdown is not None:
            boundary = f"nn_gdocs_{uuid.uuid4().hex}"
            body = (
                f"--{boundary}\r\n"
                "Content-Type: application/json; charset=UTF-8\r\n\r\n"
                f"{json.dumps(metadata)}\r\n"
                f"--{boundary}\r\n"
                "Content-Type: text/markdown; charset=UTF-8\r\n\r\n"
                f"{markdown}\r\n"
                f"--{boundary}--\r\n"
            ).encode()
            created = self._request(
                "POST",
                DRIVE_UPLOAD_API,
                operation="drive.files.create",
                if_unconfirmed=LOOK_BEFORE_CREATING_AGAIN,
                params={"uploadType": "multipart", **fields},
                headers={"Content-Type": f"multipart/related; boundary={boundary}"},
                content=body,
            )
        else:
            created = self._request("POST", DRIVE_API, operation="drive.files.create", if_unconfirmed=LOOK_BEFORE_CREATING_AGAIN, params=fields, json=metadata)
        mark_doc_write(created["id"])
        return created

    def batch_update(self, doc_id_or_url: str, payload: dict[str, Any]) -> WriteResult:
        """Send a raw documents.batchUpdate payload. If Google saved none of its comments or suggestions, raise WriteUnconfirmedError."""
        doc_id = extract_doc_id(doc_id_or_url)
        req_wc = payload.get("writeControl")
        if isinstance(req_wc, dict) and req_wc.get("writeMode"):
            write_mode = str(req_wc["writeMode"])
        elif all(isinstance(r, dict) and ("insertComment" in r or "addCommentReply" in r) for r in (payload.get("requests") or [])) and (
            payload.get("requests") or []
        ):
            write_mode = "COMMENT"
        else:
            write_mode = "EDIT"

        def read_doc() -> dict[str, Any]:
            return self.get_raw_doc(doc_id, include_comments=False)

        def send(body: dict[str, Any]) -> dict[str, Any]:
            with marks_doc_write(doc_id):
                return self._request("POST", f"{DOCS_API}/{doc_id}:batchUpdate", operation="docs.documents.batchUpdate", json=body)

        control = req_wc if isinstance(req_wc, dict) else {}
        required = control.get("requiredRevisionId")
        before = read_before_watched_edit(read_doc, doc_id, required) if write_mode == "EDIT" else None
        note_agent_write(doc_id)
        resp = None
        for is_retry in (False, True):
            if is_retry:
                before = read_before_watched_edit(read_doc, doc_id, None)
            if required or before is None:
                break
            try:  # a write that requires no revision, such as a plain append, gets the one that was read
                resp = send({**payload, "writeControl": {**control, "requiredRevisionId": before["revisionId"]}})
                break
            except RevisionConflictError:
                before = None
        if resp is None:
            resp = send(payload)
        note_agent_write(doc_id)
        comment_state = resp.get("commentUpdateState")
        if comment_state == "ALL_FAILED_UNKNOWN_REASON":
            raise WriteUnconfirmedError(
                f"Google didn't save the comments or suggestions in a write to {doc_id} (commentUpdateState={comment_state}), "
                "but the rest of that write may have landed",
                READ_BEFORE_RETRY,
            )
        resp_wc = resp.get("writeControl")
        rev_id = resp_wc.get("requiredRevisionId") if isinstance(resp_wc, dict) else None
        if write_mode == "EDIT":
            keep_agent_edit(read_doc, doc_id, before, rev_id)
        return WriteResult(
            document_id=doc_id,
            url=doc_url(doc_id),
            write_mode=write_mode,
            revision_id=rev_id,
            comment_update_state=comment_state,
            replies=resp.get("replies", []),
        )

    def _open_for_edit(
        self, doc_id_or_url: str, tab_id: str | None, requested: RequestedWriteMode, *, find: str, occurrence: int | None, finds_suggested_text: bool = True
    ) -> _OpenEdit:
        """Read the doc, pick the write mode and find the text that the edit is about. Only a suggestion can be about text that is itself only suggested."""
        doc_id, effective_tab, tab_id_only = self._resolve_doc_and_tab(doc_id_or_url, tab_id)
        refuse_if_home_is_file(doc_id)
        raw = self.get_raw_doc(doc_id, include_comments=False)
        how = how_to_change(raw, effective_tab, tab_id_only)
        write_mode, mode_reason = _pick_write_mode(raw, requested, effective_tab, tab_id_only)
        found = find_text_range(
            raw,
            find,
            occurrence=occurrence,
            tab_id=effective_tab,
            tab_id_only=tab_id_only,
            skip_suggested_insertions=write_mode == "EDIT" or not finds_suggested_text,
        )
        return _OpenEdit(doc_id, effective_tab, tab_id_only, raw, how, write_mode, mode_reason, found)

    def replace_text(
        self,
        doc_id_or_url: str,
        *,
        find: str,
        replace: str,
        write_mode: RequestedWriteMode = "SUGGEST",
        occurrence: int | None = None,
        tab_id: str | None = None,
        preserve_link: bool = True,
        dry_run: bool = False,
    ) -> WriteResult:
        """Replace text either as a native Suggested Edit (default) or direct Edit."""
        requested = write_mode
        doc_id, effective_tab, tab_id_only, raw, how, write_mode, mode_reason, target = self._open_for_edit(
            doc_id_or_url, tab_id, requested, find=find, occurrence=occurrence
        )
        doc_tab, _ = select_tab(raw, tab_id=effective_tab, id_only=tab_id_only)
        if any(_overlaps((target.start_index, target.end_index), pending) for pending in _suggestion_spans(doc_tab)):
            raise PendingSuggestionRefusedError(find, suggestion_ids_at(doc_tab, (target.start_index, target.end_index)))
        names = doc_name_linker(self, doc_id=doc_id, doc_title=str(raw.get("title") or ""))
        replacement = plan_replacement(
            raw, target, find=find, text=replace, preserve_link=preserve_link, names=names, tab_id=effective_tab, tab_id_only=tab_id_only
        )
        if (
            requested == "AUTO"
            and write_mode == "SUGGEST"
            and _same_in_accepted_text(raw, find, target, occurrence=occurrence, tab_id=effective_tab, tab_id_only=tab_id_only)
            and _direct_in_header(
                raw,
                target.start_index,
                target.end_index,
                replacement.text,
                at_start=replacement.first.at_start,
                place=replacement.place,
                tab_id=effective_tab,
                tab_id_only=tab_id_only,
            )
        ):
            write_mode, mode_reason = "EDIT", HEADER_DIRECT_REASON
        requests = replacement.build_requests(write_mode)
        warnings = [*names.warnings, *replacement.number_warnings(write_mode)]
        warnings += (
            [font.warning(self.account, doc_id, effective_tab and target.tab_id, write_mode, dry_run=dry_run)] if (font := replacement.font_to_tell) else []
        )
        if not requests:
            return WriteResult(
                changed=False,
                dry_run=dry_run,
                document_id=doc_id,
                url=doc_url(doc_id),
                write_mode=write_mode,
                revision_id=raw.get("revisionId"),
                mode_reason=mode_reason,
                warnings=replacement.number_warnings(write_mode),
                how_to_change=how,
            )
        edit = TextEdit(target.start_index, target.end_index, replace)
        words = PageBeforeChange(raw, effective_tab, tab_id_only).fields(words_replaced(find, replace), [edit])
        if dry_run:
            return WriteResult(
                changed=True,
                dry_run=True,
                document_id=doc_id,
                url=doc_url(doc_id),
                write_mode=write_mode,
                revision_id=raw.get("revisionId"),
                mode_reason=mode_reason,
                warnings=warnings,
                how_to_change=how,
                **words,
            )
        result = self.batch_update(doc_id, {"requests": requests, "writeControl": {"writeMode": write_mode, "requiredRevisionId": raw.get("revisionId")}})
        return dataclasses.replace(
            result,
            how_to_change=how,
            is_agent_settled=is_calling_agent_settled(raw),
            mode_reason=mode_reason,
            cold_read=cold_read_line(raw),
            warnings=warnings,
            **words,
        )

    def insert_after(
        self,
        doc_id_or_url: str,
        *,
        after: str,
        text: str,
        write_mode: RequestedWriteMode = "SUGGEST",
        occurrence: int | None = None,
        tab_id: str | None = None,
        dry_run: bool = False,
    ) -> WriteResult:
        """Insert text immediately after ``after`` as a Suggested Edit (default) or direct Edit."""
        requested, given_text = write_mode, text
        doc_id, effective_tab, tab_id_only, raw, how, write_mode, mode_reason, anchor = self._open_for_edit(
            doc_id_or_url, tab_id, requested, find=after, occurrence=occurrence
        )
        place = paragraph_at(raw, anchor.end_index, tab_id=effective_tab, tab_id_only=tab_id_only)
        at_start = place.at_start
        text = with_new_bullet_on_new_line(text, place)
        names = doc_name_linker(self, doc_id=doc_id, doc_title=str(raw.get("title") or ""))
        around = text_around(_tab_body(raw, effective_tab, tab_id_only), anchor.end_index, anchor.end_index)
        settled = settle_insertion(raw, anchor.end_index, text, tab_id=effective_tab, tab_id_only=tab_id_only)
        text = settled.text = names.write_out_short_links(settled.text, around=around)
        if (
            requested == "AUTO"
            and write_mode == "SUGGEST"
            and _same_in_accepted_text(raw, after, anchor, occurrence=occurrence, tab_id=effective_tab, tab_id_only=tab_id_only)
            and _direct_in_header(raw, anchor.end_index, anchor.end_index, text, at_start=at_start, place=place, tab_id=effective_tab, tab_id_only=tab_id_only)
        ):
            write_mode, mode_reason = "EDIT", HEADER_DIRECT_REASON
        body = _tab_body(raw, effective_tab, tab_id_only)
        payload: dict[str, Any] = {
            "requests": build_insertion(
                raw,
                settled,
                anchor,
                write_mode=write_mode,
                find_names_at=lambda index: names.at(text_around(body, index, index)),
                tab_id=effective_tab,
                tab_id_only=tab_id_only,
            ),
            "writeControl": {"writeMode": write_mode, "requiredRevisionId": raw.get("revisionId")},
        }
        warnings = [*names.warnings, *settled.warnings()]
        edit = TextEdit(anchor.end_index, anchor.end_index, given_text)
        words = PageBeforeChange(raw, effective_tab, tab_id_only).fields(WordChange(added=count_words(given_text)), [edit])
        if dry_run:
            return WriteResult(
                changed=True,
                dry_run=True,
                document_id=doc_id,
                url=doc_url(doc_id),
                write_mode=write_mode,
                revision_id=raw.get("revisionId"),
                mode_reason=mode_reason,
                warnings=warnings,
                how_to_change=how,
                **words,
            )
        result = self.batch_update(doc_id, payload)
        return dataclasses.replace(
            result,
            how_to_change=how,
            is_agent_settled=is_calling_agent_settled(raw),
            mode_reason=mode_reason,
            cold_read=cold_read_line(raw),
            warnings=warnings,
            **words,
        )

    def _build_append_payload(
        self,
        raw: dict[str, Any],
        *,
        text: str,
        write_mode: WriteMode,
        effective_tab: str | None,
        tab_id_only: bool,
        names: DocNameLinker,
    ) -> tuple[dict[str, Any], list[str]]:
        """The write, and why numbered lines stay typed or get other numbers."""
        end_idx, _ = body_end_index(raw, tab_id=effective_tab, tab_id_only=tab_id_only)
        place = paragraph_at(raw, end_idx, tab_id=effective_tab, tab_id_only=tab_id_only)
        at_start, ends_in_list_item = place.at_start, place.bulleted
        body = _tab_body(raw, effective_tab, tab_id_only)
        around = text_around(body, end_idx, end_idx)
        settled = settle_insertion(raw, end_idx, text, tab_id=effective_tab, tab_id_only=tab_id_only, is_append=True)
        settled.text = names.write_out_short_links(settled.text, around=around)
        trailing_link = body_ends_in_link(raw, tab_id=effective_tab, tab_id_only=tab_id_only)

        def find_names_at(index: int) -> NameFinder:
            return names.at(text_around(body, index, index))

        find_names = find_names_at(end_idx)
        at_item_above, text = split_append(raw, settled, write_mode=write_mode, find_names_at=find_names_at, tab_id=effective_tab, tab_id_only=tab_id_only)
        new = parse_new_text(text, place, at_start=at_start)
        in_headings = heading_lines_after_write(
            new.plain, list_lines=new.list_lines | new.numbers.lines, headings=new.headings, place=place, last_line_ends_paragraph=True
        )
        names_found = find_names(new.plain, new.links, in_headings)
        base_pinned = bool(
            at_item_above
            or new.links
            or names_found
            or trailing_link
            or new.marked_lines
            or ((ends_in_list_item or place.in_heading or place.has_pending_kind or place.is_only_suggested) and "\n" in new.plain)
        )
        if base_pinned:
            insert_idx, resolved_tab = body_end_index(raw, tab_id=effective_tab, tab_id_only=tab_id_only)
            payload = build_append_requests(
                text,
                write_mode=write_mode,
                tab_id=resolved_tab,
                insert_index=insert_idx,
                required_revision_id=raw.get("revisionId"),
                ends_in_link=trailing_link,
                at_paragraph_start=at_start,
                ends_in_list_item=ends_in_list_item,
                place=place,
                find_names=find_names,
                at_item_above=at_item_above,
            )
        else:
            _, resolved_tab = select_tab(raw, tab_id=effective_tab, id_only=tab_id_only)
            payload = build_append_requests(text, write_mode=write_mode, tab_id=resolved_tab, at_paragraph_start=at_start, place=place)
        return payload, settled.warnings()

    def append_text(
        self,
        doc_id_or_url: str,
        *,
        text: str,
        write_mode: RequestedWriteMode = "EDIT",
        tab_id: str | None = None,
        dry_run: bool = False,
    ) -> WriteResult:
        """Append text to the end of a doc/tab (supports inline ``[label](https://...)`` links)."""
        doc_id, effective_tab, tab_id_only = self._resolve_doc_and_tab(doc_id_or_url, tab_id)
        refuse_if_home_is_file(doc_id)
        requested = write_mode
        number_warnings: list[str] = []
        names: DocNameLinker | None = None  # kept for the retries, so that they load the titles once
        words: dict[str, Any] = {}

        def read_and_plan() -> tuple[dict[str, Any], WriteMode, str | None, dict[str, Any]]:
            nonlocal names, number_warnings, words
            raw = self.get_raw_doc(doc_id, include_comments=False)
            if names is None:
                names = doc_name_linker(self, doc_id=doc_id, doc_title=str(raw.get("title") or ""))
            mode, reason = _pick_write_mode(raw, requested, effective_tab, tab_id_only)
            payload, number_warnings = self._build_append_payload(
                raw,
                text=text,
                write_mode=mode,
                effective_tab=effective_tab,
                tab_id_only=tab_id_only,
                names=names,
            )
            if requested == "AUTO" and raw.get("revisionId"):  # the tag that chose the mode must still be there when the write lands
                payload.setdefault("writeControl", {})["requiredRevisionId"] = raw["revisionId"]
            end, _ = body_end_index(raw, tab_id=effective_tab, tab_id_only=tab_id_only)
            words = PageBeforeChange(raw, effective_tab, tab_id_only).fields(WordChange(added=count_words(text)), [TextEdit(end, end, f"\n{text}")])
            return raw, mode, reason, payload

        raw, write_mode, mode_reason, payload = read_and_plan()
        if dry_run:
            return WriteResult(
                changed=True,
                dry_run=True,
                document_id=doc_id,
                url=doc_url(doc_id),
                write_mode=write_mode,
                revision_id=raw.get("revisionId"),
                mode_reason=mode_reason,
                warnings=[*(names.warnings if names else []), *number_warnings],
                how_to_change=how_to_change(raw, effective_tab, tab_id_only),
                **words,
            )
        # An append pins requiredRevisionId whenever it follows the doc's tag or needs indices (links, list lines, headings, a
        # last list item or heading). Appends from several agents must not block
        # one another, so a revision conflict re-reads, picks the mode again, rebuilds at the new end and retries.
        for attempt in range(APPEND_REVISION_CONFLICT_ATTEMPTS):
            try:
                result = self.batch_update(doc_id, payload)
                break
            except ApiPreconditionError as exc:
                doc_chars = body_end_index(raw, tab_id=effective_tab, tab_id_only=tab_id_only)[0]
                if doc_chars < FULL_DOC_MIN_CHARS:
                    raise
                raise DocFullError(
                    f"Nothing was appended: {doc_url(doc_id)} is full. It holds {doc_chars:,} characters, and Google refuses appends to a doc "
                    f"that large ({exc}) Retrying won't help: move old text to another doc first, or start a new doc."
                ) from exc
            except RevisionConflictError:
                if attempt == APPEND_REVISION_CONFLICT_ATTEMPTS - 1:
                    raise
                raw, write_mode, mode_reason, payload = read_and_plan()
        return dataclasses.replace(
            result,
            how_to_change=how_to_change(raw, effective_tab, tab_id_only),
            is_agent_settled=is_calling_agent_settled(raw),
            mode_reason=mode_reason,
            cold_read=cold_read_line(raw),
            warnings=[*(names.warnings if names else []), *number_warnings],
            **words,
        )

    def export_html(self, doc_id: str) -> str:
        """Drive's HTML export of a doc: all its tabs with their links, without pending suggestions.

        The callers take every failure for Drive's refusal of a doc with big pictures and go on in another way, so any other failure is logged here.
        """
        operation = "drive.files.export"
        url = f"{DRIVE_API}/{doc_id}/export"
        resp: httpx.Response | None = None
        try:
            resp = self._send("GET", url, operation=operation, params={"mimeType": "text/html"})
            if resp.status_code == 404:
                raise ApiNotFoundError(_not_found_message(operation, resp, url, self.account))
            if resp.status_code >= 400:
                raise RuntimeError(_safe_api_error_message(operation, resp))
        except (RuntimeError, httpx.HTTPError) as error:
            reasons = _api_error_reasons(resp) if resp is not None else []
            if "exportSizeLimitExceeded" not in reasons:
                values: dict[str, Any] = {"status": resp.status_code} if resp is not None else {}
                if reasons:
                    values["reason"] = reasons[0]
                log_unusual_event("0a35f176ff8addbbb4b36ce0c2dc0fc1", "outside_service_failed", "Drive's HTML export of a doc failed", error, **values)
            raise
        return resp.text

    def export_revision_docx(self, doc_id: str, revision: dict[str, Any]) -> bytes:
        """The .docx export of a revision that list_revisions gave with its export links: all tabs, with pending suggestions as tracked changes."""
        operation = f"export of version {revision['id']} of {doc_id}"
        resp = self._send("GET", revision["exportLinks"][DOCX_MIME_TYPE], operation=operation, follow_redirects=True, timeout=DOCX_EXPORT_TIMEOUT_S)
        if resp.status_code != 200:
            raise RuntimeError(_safe_api_error_message(operation, resp))
        return resp.content

    def list_revisions(self, doc_id: str, *, with_export_links: bool = False) -> list[dict[str, Any]]:
        """Drive's history of a doc, oldest first: each revision's id, modifiedTime and lastModifyingUser, and exportLinks if asked for.

        Drive merges revisions of Google Docs, so one account's edit can sit in a revision credited to another.
        """
        revisions: list[dict[str, Any]] = []
        params: dict[str, Any] = {
            "fields": f"nextPageToken,revisions(id,modifiedTime,lastModifyingUser(displayName,emailAddress,permissionId,me){',exportLinks' if with_export_links else ''})",
            "pageSize": 200,
        }
        while True:
            data = self._request("GET", f"{DRIVE_API}/{doc_id}/revisions", params=params, operation=f"Drive revisions.list on {doc_id}")
            revisions.extend(data.get("revisions") or [])
            if not data.get("nextPageToken"):
                return revisions
            params = {**params, "pageToken": data["nextPageToken"]}

    def _verify_sole_editor(self, doc_id: str, *, action: str = "body overwrite", what_to_do: str = "Use Suggested Edits or targeted edits instead.") -> None:
        """Extra check: refuse if Drive ``revisions.list`` names another account on ``doc_id``. ``what_to_do`` ends that refusal.

        Note: Google Drive merges revisions for Google Docs, so recent edits by another
        account can sit inside a merged revision credited to the caller. Do not treat
        this check as a safety guarantee; ``replace_all`` always requires
        ``expected_revision_id`` and pins ``writeControl.requiredRevisionId``.
        """
        caller_email = str(self.whoami().get("email") or "").strip().lower()
        if not caller_email:
            raise SoleEditorRefusedError(f"Refusing {action} on {doc_id}: could not determine calling account email.")
        revisions = self.list_revisions(doc_id)
        if not revisions:
            raise SoleEditorRefusedError(f"Refusing {action} on {doc_id}: Drive returned no revision history (fail closed).")
        other_editors: list[str] = []
        seen: set[str] = set()
        for rev in revisions:
            user = rev.get("lastModifyingUser") if isinstance(rev, dict) else None
            email = str((user or {}).get("emailAddress") or "").strip().lower()
            name = str((user or {}).get("displayName") or "").strip()
            if not email or email != caller_email:
                label = f"{name} <{email}>".strip() if (name and email) else (email or name or "unknown editor")
                if label not in seen:
                    seen.add(label)
                    other_editors.append(label)
        if other_editors:
            raise SoleEditorRefusedError(
                f"Refusing {action} on {doc_id}: document was edited by other account(s) "
                f"({', '.join(other_editors)}) rather than solely by {caller_email}. {what_to_do}"
            )

    def _is_in_folder(self, parents: list[str], folder_id: str) -> bool:
        """True if ``folder_id`` is any ancestor along ``parents``.

        A parent the caller cannot see (404) ends that branch: Drive access is inherited
        downward, so a folder hidden from the caller cannot sit inside one it can open.
        A chain deeper than ``_MAX_FOLDER_DEPTH`` counts as inside (fail closed).
        """
        seen: set[str] = set()
        frontier = list(parents)
        for _ in range(_MAX_FOLDER_DEPTH):
            frontier = [p for p in frontier if p not in seen]
            if not frontier:
                return False
            if folder_id in frontier:
                return True
            seen.update(frontier)
            next_frontier: list[str] = []
            for parent in frontier:
                try:
                    meta = self._request(
                        "GET",
                        f"{DRIVE_API}/{parent}",
                        operation="drive.files.get(folder ancestry)",
                        params={"fields": "id,parents", "supportsAllDrives": "true"},
                    )
                except ApiNotFoundError:
                    continue
                next_frontier.extend(meta.get("parents") or [])
            frontier = next_frontier
        return True

    def rename_doc(
        self,
        doc_id_or_url: str,
        *,
        title: str,
        expect_title: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Rename a Drive file (its Drive title only; the doc's body is untouched).

        With ``expect_title``, refuses (``RenameRefusedError``) unless the current title is exactly
        that, so a stale caller never renames the wrong doc. A file already titled ``title`` reports
        renamed with ``changed: false`` and writes nothing, so a retry after a timeout is safe.
        Also refuses an empty title, a trashed file, or one Drive says the caller cannot rename.
        Renames are reversible (rename it back), so no owner or sole-editor rule applies.
        """
        if not title.strip():
            raise ValueError("title is empty; pass the new title.")
        doc_id = extract_doc_id(doc_id_or_url)
        refuse_if_kept_elsewhere(doc_id)
        meta = self._request(
            "GET",
            f"{DRIVE_API}/{doc_id}",
            operation="drive.files.get(rename check)",
            params={"fields": "id,name,mimeType,trashed,capabilities(canRename)", "supportsAllDrives": "true"},
        )
        old = meta.get("name")
        result = {
            "output_state": "would_rename" if dry_run else "renamed",
            "changed": True,
            "dry_run": dry_run,
            "document_id": doc_id,
            "old_title": old,
            "title": title,
        }
        if old == title:
            return {**result, "output_state": "renamed", "changed": False}
        if expect_title is not None and old != expect_title:
            raise RenameRefusedError(
                f"Refusing rename of {doc_id}: its title is {old!r}, not the expected {expect_title!r}. Check it is the doc you mean, then rerun with --expect-title set to its current title."
            )
        if meta.get("trashed"):
            raise RenameRefusedError(f"Refusing rename of {doc_id} ({old!r}): it is in the trash. Its owner can restore it from Drive Trash first.")
        if (meta.get("capabilities") or {}).get("canRename") is not True:
            raise RenameRefusedError(
                f"Refusing rename of {doc_id} ({old!r}): Drive says the calling account cannot rename it. Ask its owner (or the user) to rename it or give this account edit access."
            )
        if not dry_run:
            is_doc = meta.get("mimeType") == GOOGLE_DOC_MIME_TYPE  # and not a folder, which rename takes too
            with _titles_change(), marks_doc_write(doc_id) if is_doc else contextlib.nullcontext():
                self._request(
                    "PATCH",
                    f"{DRIVE_API}/{doc_id}",
                    operation="drive.files.update(name)",
                    params={"supportsAllDrives": "true", "fields": "id,name"},
                    json={"name": title},
                    if_unconfirmed=f"{READ_BEFORE_RETRY} Then run the same rename again, but name the doc by its ID, {doc_id}, and give its old title, {old!r}, as the expected title: that also finishes the links, unless it has --titles_only.",
                )
        return result

    def trash_doc(
        self,
        doc_id_or_url: str,
        *,
        dry_run: bool = False,
        approved_by_user: str | None = None,
        junk: str | None = None,
        expect_title: str | None = None,
    ) -> dict[str, Any]:
        """Move a doc the calling account created, and only it has edited, to Drive Trash.

        Refuses (``SoleEditorRefusedError``) unless the file is a Google Doc in My Drive (not a shared
        drive), is owned by the caller, Drive says the caller can trash it, and every
        revision is the caller's. A doc the caller owns that is already in the trash is
        reported as trashed with ``changed: false``. Drive keeps a trashed file restorable
        for 30 days.

        Inside the NN folder (``nn_folder``; refused if there is none), at any depth, it also refuses unless the title starts with
        one of ``NN_FOLDER_TRASHABLE_TITLE_PREFIXES``: every Claude agent shares one account,
        so the title stands in for "an agent made it as a throwaway".

        A doc that nobody needs any more (trash_junk in NN_glossary, which the user pre-approved): pass ``junk``, the reason, and
        ``expect_title``, the doc's exact current title; it is also refused for what ``_refuse_unless_junk`` finds. A doc whose
        trashing the user approved: pass ``approved_by_user``, the user's words about that very doc, and ``expect_title``. In both cases the doc must still be a Google Doc in
        My Drive that the caller owns and can trash, and its title must match exactly; the NN-folder
        title rule and the sole-editor check are skipped, since others may have edited it. Each real trash
        of these two kinds first saves the doc's text in ``TRASHED_DOCS_DIR``, unless its title is a throwaway one, and appends a line to ``TRASH_JUNK_LOG``
        or ``TRASH_APPROVED_BY_USER_LOG``.
        """
        if approved_by_user is not None and not approved_by_user.strip():
            raise ValueError("approved_by_user must quote the user's approval; it is empty.")
        if junk is not None and not junk.strip():
            raise ValueError("junk must say why nobody needs the doc any more; it is empty.")
        doc_id = extract_doc_id(doc_id_or_url)
        refuse_if_kept_elsewhere(doc_id)
        meta = self._request(
            "GET",
            f"{DRIVE_API}/{doc_id}",
            operation="drive.files.get(trash check)",
            params={
                "fields": "id,name,mimeType,trashed,ownedByMe,driveId,createdTime,parents,owners(emailAddress),capabilities(canTrash)",
                "supportsAllDrives": "true",
            },
        )
        name = meta.get("name")
        if meta.get("mimeType") != "application/vnd.google-apps.document":
            raise SoleEditorRefusedError(f"Refusing trash on {doc_id} ({name!r}): it is a {meta.get('mimeType')}, not a Google Doc.")
        if meta.get("driveId"):
            raise SoleEditorRefusedError(f"Refusing trash on {doc_id} ({name!r}): it is in a shared drive, which has no creator-owner to check.")
        if meta.get("ownedByMe") is not True:
            owners = ", ".join(str(o.get("emailAddress")) for o in meta.get("owners") or []) or "unknown"
            raise SoleEditorRefusedError(f"Refusing trash on {doc_id} ({name!r}): the calling account does not own it (owner: {owners}).")
        if expect_title is not None:
            if name != expect_title:
                raise SoleEditorRefusedError(f"Refusing trash on {doc_id}: its title is {name!r}, not the expected {expect_title!r}.")
            if junk is not None:
                if not meta.get("trashed"):
                    self._refuse_unless_junk(doc_id, meta)
                return self._trash_with_log(doc_id, meta, {"junk": junk.strip()}, TRASH_JUNK_LOG, dry_run=dry_run)
            return self._trash_with_log(doc_id, meta, {"approved_by_user": str(approved_by_user).strip()}, TRASH_APPROVED_BY_USER_LOG, dry_run=dry_run)
        folder = nn_folder()
        if not folder:
            raise SoleEditorRefusedError(f"Refusing trash on {doc_id} ({name!r}): {_NO_NN_FOLDER}")
        is_in_nn_folder = self._is_in_folder(meta.get("parents") or [], extract_folder_id(folder))
        if_junk = (
            f"If nobody needs it any more, and what is still useful in it is where it belongs, pass --junk REASON --expect-title {shlex.quote(str(name))}."
        )
        if is_in_nn_folder and not str(name or "").startswith(NN_FOLDER_TRASHABLE_TITLE_PREFIXES):
            raise SoleEditorRefusedError(
                f"Refusing trash on {doc_id} ({name!r}): it is in the NN folder and its title does not start with "
                + " or ".join(repr(p) for p in NN_FOLDER_TRASHABLE_TITLE_PREFIXES)
                + f". {if_junk}"
            )
        result = self._trash_result(doc_id, meta, dry_run=dry_run)
        if meta.get("trashed"):
            # A repeat run (or a retry after a timeout): already done, so write nothing.
            return {**result, "output_state": "trashed", "changed": False}
        if (meta.get("capabilities") or {}).get("canTrash") is not True:
            raise SoleEditorRefusedError(f"Refusing trash on {doc_id} ({name!r}): Drive says the calling account cannot trash it.")
        if_not_junk = (
            "leave the doc, unless the user has said that this very doc may be trashed: then pass --approved-by-user with those words, and --expect-title "
            f"{shlex.quote(str(name))}."
        )
        self._verify_sole_editor(doc_id, action="trash", what_to_do=f"{if_junk} Otherwise {if_not_junk}" if is_in_nn_folder else f"So {if_not_junk}")
        if not dry_run:
            self._patch_trashed(doc_id)
        return result

    @staticmethod
    def _trash_result(doc_id: str, meta: dict[str, Any], *, dry_run: bool) -> dict[str, Any]:
        return {
            "output_state": "would_trash" if dry_run else "trashed",
            "changed": True,
            "dry_run": dry_run,
            "document_id": doc_id,
            "name": meta.get("name"),
            "mime_type": meta.get("mimeType"),
            "created_time": meta.get("createdTime"),
            "restore": "Drive keeps it in the owner's Trash for 30 days; restore it from drive.google.com/drive/trash.",
        }

    def _patch_trashed(self, doc_id: str) -> None:
        with _titles_change(), marks_doc_write(doc_id):
            self._request(
                "PATCH",
                f"{DRIVE_API}/{doc_id}",
                operation="drive.files.update(trashed)",
                params={"supportsAllDrives": "true", "fields": "id,trashed"},
                json={"trashed": True},
            )

    def _refuse_unless_junk(self, doc_id: str, meta: dict[str, Any]) -> None:
        """Refuse a doc outside the NN folder or on a website, and one that junk_refusals finds still in use."""
        refusing = f"Refusing trash on {doc_id} ({meta.get('name')!r})"
        folder = nn_folder()
        if not folder:
            raise SoleEditorRefusedError(f"{refusing}: {_NO_NN_FOLDER}")
        if not self._is_in_folder(meta.get("parents") or [], extract_folder_id(folder)):
            raise SoleEditorRefusedError(
                f"{refusing}: --junk is only for docs in the NN folder, and this doc isn't in it, as far as this account can see. "
                "Without --junk and --expect-title, trash takes a doc that only this account has edited."
            )
        if doc_id in website_docs():
            raise SoleEditorRefusedError(f"{refusing}: it is published on a website.")
        if reasons := junk_refusals(self, doc_id, folder, agent_account_matcher()):
            raise SoleEditorRefusedError(f"{refusing}: {' '.join(reasons)}")

    def _trash_with_log(self, doc_id: str, meta: dict[str, Any], why: dict[str, str], log_path: Path, *, dry_run: bool) -> dict[str, Any]:
        """Trash a junk doc, or one the user approved trashing: owner rules only, with its text saved and ``why`` logged before the write."""
        name = meta.get("name")
        result = {**self._trash_result(doc_id, meta, dry_run=dry_run), **why, "log": str(log_path)}
        if meta.get("trashed"):
            return {**result, "output_state": "trashed", "changed": False}
        if (meta.get("capabilities") or {}).get("canTrash") is not True:
            raise SoleEditorRefusedError(f"Refusing trash on {doc_id} ({name!r}): Drive says the calling account cannot trash it.")
        if dry_run:
            return result
        now = datetime.now(UTC)
        copy: str | None = None
        warnings: list[str] = []
        if not str(name or "").startswith(NN_FOLDER_TRASHABLE_TITLE_PREFIXES):
            file_title = re.sub(r"[^\w.-]+", "_", str(name))
            copy = str(TRASHED_DOCS_DIR / f"{file_title}__{doc_id}__{now:%Y-%m-%dT%H%M%S}Z.md")  # a restored doc can be trashed again
            warnings = self.export_markdown(doc_id, output_path=copy).get("warnings", [])
        log_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "time": now.isoformat(timespec="seconds"),
            "account": self.account,
            "agent": os.environ.get("NN_AGENT_NAME") or None,
            "owner": ", ".join(str(owner.get("emailAddress")) for owner in meta.get("owners") or []),
            "document_id": doc_id,
            "name": name,
            **why,
            "copy": copy,
        }
        with log_path.open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._patch_trashed(doc_id)
        return {**result, "copy": copy, "warnings": warnings}

    def replace_all(
        self,
        doc_id_or_url: str,
        *,
        text: str,
        expected_revision_id: str,
        tab_id: str | None = None,
        write_mode: DirectWriteMode = "AUTO",
        dry_run: bool = False,
    ) -> WriteResult:
        """Replace a working doc/tab body in one live edit (writeMode=EDIT).

        Refused (``SuggestTagRefusedError``) on a #suggest doc unless write_mode is EDIT, for an edit that is all PAC.

        Refused (``HeaderLossRefusedError``) on a tab with header lines but no horizontal rule, unless ``text`` starts with header lines,
        with a #tag if the old ones have one, and with #suggest if they have that.

        Requires ``expected_revision_id`` from a recent read and pins the ``batchUpdate``
        with ``writeControl.requiredRevisionId`` so any edit since that read causes a
        clean refusal. Also runs Drive ``revisions.list`` as an extra sole-editor check,
        but because Drive merges Google Docs revisions, that check can miss recent edits
        by others and is not a safety guarantee on its own.

        Preserves everything up to and including the first horizontal rule (keeping the
        header block intact) and replaces only the body below it. Line-start ``- `` lines
        become real bullets with 6 pt below, and a run of numbered lines from 1 up a numbered list (nested list lines stay literal),
        tables are not supported, and comments anchored in the old body become orphaned.
        """
        if not isinstance(expected_revision_id, str) or not expected_revision_id.strip():
            raise ValueError("Overwriting the body requires a non-empty expected_revision_id from a recent read.")
        expected_rev = expected_revision_id.strip()
        doc_id, effective_tab, tab_id_only = self._resolve_doc_and_tab(doc_id_or_url, tab_id)
        refuse_if_home_is_file(doc_id)
        self._verify_sole_editor(doc_id)
        raw = self.get_raw_doc(doc_id, include_comments=False)
        current_rev = raw.get("revisionId")
        if current_rev is None:
            raise PermissionError(
                f"Cannot overwrite the body of {doc_id}: Google Docs API omitted revisionId, "
                "which indicates commenter-only or read-only access without edit permission."
            )
        if current_rev != expected_rev:
            raise RevisionConflictError(
                f"Revision mismatch on {doc_id}: expected {expected_rev!r}, current is {current_rev!r}. Nothing was written. Re-read the document before overwriting."
            )
        how = how_to_change(raw, effective_tab, tab_id_only)
        _refuse_direct_on_suggest(raw, write_mode, f"replace the body of {doc_id}", tab_id=effective_tab, tab_id_only=tab_id_only)
        body = _tab_body(raw, effective_tab, tab_id_only)
        start_idx = _body_start_after_first_hr(raw, tab_id=effective_tab, tab_id_only=tab_id_only)
        end_idx, resolved_tab = body_end_index(raw, tab_id=effective_tab, tab_id_only=tab_id_only)
        names = doc_name_linker(self, doc_id=doc_id, doc_title=str(raw.get("title") or ""))
        doc_text, starts, *_ = build_char_index_map(body)
        old_body = "".join(char for char, start in zip(doc_text, starts, strict=True) if start >= start_idx)
        settled = settle_whole_text(text)
        payload = build_replace_all_requests(
            names.write_out_short_links(settled.text, replaced=old_body),
            body_end=end_idx,
            body_start=start_idx,
            tab_id=resolved_tab,
            required_revision_id=expected_rev,
            find_names=names.at(TextAround(is_whole_text=True)),
        )
        warnings = [*names.warnings, *settled.warnings()]
        if _first_horizontal_rule_index(body) is None and loses_header_lines(body, text):
            raise HeaderLossRefusedError(
                f"Refusing to replace the body of {doc_id}: the tab has header lines, such as Parent: or #live · #suggest, but no horizontal line below them, so "
                "they would be replaced too, and the new text lacks header lines, or the #tags that the old ones have, above all #suggest. Nothing was written. To change "
                "parts of the text, use doc_change_list_apply (MCP: gdocs_doc_change_list_apply). To replace the whole text, start the new text with the "
                "page's header lines, with any #tags in them, as a read shows them."
            )
        page = PageBeforeChange(raw, effective_tab, tab_id_only)
        words = page.fields(words_replaced(page.text(below_rule=True), text), [TextEdit(start_idx, end_idx, text)])
        if dry_run:
            return WriteResult(
                changed=True,
                dry_run=True,
                document_id=doc_id,
                url=doc_url(doc_id),
                write_mode="EDIT",
                revision_id=current_rev,
                warnings=warnings,
                how_to_change=how,
                **words,
            )
        result = self.batch_update(doc_id, payload)
        return dataclasses.replace(result, how_to_change=how, cold_read=cold_read_line(raw), warnings=warnings, **words)

    def accept_suggestions(
        self,
        doc_id_or_url: str,
        *,
        suggestion_ids: list[str],
        is_agent: Callable[[dict[str, Any]], bool],
        dry_run: bool = False,
    ) -> WriteResult:
        """Accept agent suggestions via Google Docs API v1 ``acceptSuggestion``, all or none.

        Refuses (``SuggestionAcceptRefusedError``) when any ID isn't pending or its author fails ``is_agent``. On a
        #suggest doc it also refuses any suggestion not wholly inside the header, or that would change the edit-mode tag:
        only the user accepts those. Pinned to the read's revision.
        """
        sids = list(dict.fromkeys(s.strip() for s in suggestion_ids))
        if not sids or "" in sids:
            raise ValueError("Pass one or more non-empty suggestion IDs.")
        doc_id = extract_doc_id(doc_id_or_url)
        refuse_if_home_is_file(doc_id)
        raw = self.get_raw_doc(doc_id, include_comments=True)
        authors = {
            str(t.get("suggestionId")): (t.get("headPost") or {}).get("author") or {}
            for t in raw.get("suggestions") or []
            if isinstance(t, dict) and t.get("status", "OPEN") == "OPEN"
        }
        for sid in sids:
            if sid not in authors:
                raise SuggestionAcceptRefusedError(f"Refusing: {sid} is not a pending suggestion on {doc_id}.")
            if not is_agent(authors[sid]):
                who = authors[sid].get("displayName") or "an unknown account"
                raise SuggestionAcceptRefusedError(
                    f"Refusing: {sid} was made by {who}, not an agent account; only its author or the user settles it. "
                    "Nothing was accepted. Leave that suggestion pending, and if you gave other IDs, run the command again with only those."
                )
        body = _tab_body(raw, None, False)
        in_text = [sid for sid in sids if not suggestion_is_header_only(raw, body, sid)]
        mode, reason = resolve_write_mode(raw, "auto", None, False)
        if mode == "SUGGEST":
            if in_text:
                raise SuggestionAcceptRefusedError(
                    f"Refusing to accept suggestions on {doc_id}: its header carries #suggest, so only the user accepts changes outside the header "
                    f"({', '.join(in_text)}). Nothing was accepted. Leave these pending, and if you gave other IDs, run the command again with only those."
                )
            if not may_accept_in_header(body, sids):
                raise SuggestionAcceptRefusedError(
                    f"Refusing to accept suggestions on {doc_id}: together they would change its #suggest tag or its header lines, which only the user does. "
                    "Nothing was accepted. Leave those that change the tag or the header lines for the user, and run the command again with only the others, if there are any. "
                    "If you can't tell which ones do, leave out all that touch the tag or a header line."
                )
            reason = HEADER_DIRECT_REASON
        if dry_run:
            return WriteResult(
                changed=True,
                dry_run=True,
                document_id=doc_id,
                url=doc_url(doc_id),
                write_mode="EDIT",
                revision_id=raw.get("revisionId"),
                mode_reason=reason,
            )
        payload = {
            "requests": [{"acceptSuggestion": {"suggestionId": sid}} for sid in sids],
            "writeControl": {"requiredRevisionId": raw.get("revisionId")},
        }
        result = self.batch_update(doc_id, payload)
        return dataclasses.replace(result, mode_reason=reason, cold_read=cold_read_line(raw))

    def reject_suggestion(self, doc_id_or_url: str, *, suggestion_id: str) -> WriteResult:
        """Reject an agent's pending suggestion via Google Docs API v1 ``rejectSuggestion``.

        Refuses (``ThreadSettleRefusedError``) a suggestion the user made, or one whose author can't be told.
        """
        payload = build_reject_suggestion_requests(suggestion_id)
        raw = self.get_raw_doc(doc_id_or_url, include_comments=True)
        if refusal := thread_settle_refusals(raw, suggestion_ids=[suggestion_id.strip()]):
            raise ThreadSettleRefusedError(*refusal.values())
        return self.batch_update(doc_id_or_url, payload)

    def delete_suggestion(self, doc_id_or_url: str, *, suggestion_id: str) -> WriteResult:
        """Delete the authenticated agent's own pending suggestion via ``deleteSuggestion``."""
        payload = build_delete_suggestion_requests(suggestion_id)
        return self.batch_update(doc_id_or_url, payload)

    def link_text(
        self,
        doc_id_or_url: str,
        *,
        text: str,
        url: str,
        occurrence: int | None = None,
        tab_id: str | None = None,
        write_mode: RequestedWriteMode = "AUTO",
        dry_run: bool = False,
    ) -> WriteResult:
        """Turn an existing text span into a clickable hyperlink; AUTO suggests it on a #suggest doc, except in the header."""
        requested = write_mode
        doc_id, effective_tab, tab_id_only, raw, how, write_mode, mode_reason, target = self._open_for_edit(
            doc_id_or_url, tab_id, requested, find=text, occurrence=occurrence, finds_suggested_text=False
        )
        main_range = (target.start_index, target.end_index)
        body = _tab_body(raw, effective_tab, tab_id_only)
        if requested == "AUTO" and write_mode == "SUGGEST" and may_edit_header_directly(body, [(*main_range, text)]):
            write_mode, mode_reason = "EDIT", HEADER_DIRECT_REASON
        if target.link_addresses == {url}:
            return WriteResult(
                changed=False,
                dry_run=dry_run,
                document_id=doc_id,
                url=doc_url(doc_id),
                write_mode=write_mode,
                revision_id=raw.get("revisionId"),
                mode_reason=mode_reason,
                how_to_change=how,
            )
        payload = build_link_requests(target, url, write_mode=write_mode, required_revision_id=raw.get("revisionId"))
        if dry_run:
            return WriteResult(
                changed=True,
                dry_run=True,
                document_id=doc_id,
                url=doc_url(doc_id),
                write_mode=write_mode,
                revision_id=raw.get("revisionId"),
                mode_reason=mode_reason,
                how_to_change=how,
            )
        result = self.batch_update(doc_id, payload)
        return dataclasses.replace(
            result, how_to_change=how, is_agent_settled=is_calling_agent_settled(raw), mode_reason=mode_reason, cold_read=cold_read_line(raw)
        )

    def comment(
        self,
        doc_id_or_url: str,
        *,
        quote: str,
        text: str,
        occurrence: int | None = None,
        tab_id: str | None = None,
    ) -> WriteResult:
        """Create a native text-anchored inline comment on ``quote``."""
        doc_id, effective_tab, tab_id_only = self._resolve_doc_and_tab(doc_id_or_url, tab_id)
        refuse_if_kept_elsewhere(doc_id)
        raw = self.get_raw_doc(doc_id, include_comments=False)
        how = how_to_change(raw, effective_tab, tab_id_only)
        anchor = find_text_range(raw, quote, occurrence=occurrence, tab_id=effective_tab, tab_id_only=tab_id_only)
        payload = build_insert_comment_requests(
            anchor,
            text,
            required_revision_id=raw.get("revisionId"),
        )
        result = self.batch_update(doc_id, payload)
        warnings = [*result.warnings, *page_list_warnings()]
        return dataclasses.replace(result, how_to_change=how, is_agent_settled=is_calling_agent_settled(raw), warnings=warnings)

    def reply(
        self,
        doc_id_or_url: str,
        *,
        comment_id: str | None = None,
        suggestion_id: str | None = None,
        text: str,
        resolve: bool = False,
        reopen: bool = False,
    ) -> WriteResult:
        """Reply to (and optionally resolve/reopen) an existing comment or suggestion thread.

        Refuses (``ThreadSettleRefusedError``) to resolve a thread the user started, or one whose starter can't be told.
        Refuses (``ReplyRefusedError``) a reply in a person's thread if ``reply_refusal_reason`` gives a reason.
        """
        action: Literal["RESOLVE", "REOPEN"] | None = None
        if resolve and reopen:
            raise ValueError("Cannot pass both resolve=True and reopen=True.")
        if resolve:
            action = "RESOLVE"
        elif reopen:
            action = "REOPEN"
        payload = build_reply_comment_requests(
            comment_id=comment_id,
            content=text,
            suggestion_id=suggestion_id,
            action=action,
        )
        if resolve and comment_id:
            raw = self.get_raw_doc(doc_id_or_url, include_comments=True)
            if refusal := thread_settle_refusals(raw, comment_ids=[comment_id]):
                raise ThreadSettleRefusedError(*refusal.values())
        warnings: list[str] = []
        refusal_reason = reply_refusal_reason(text)
        if refusal_reason and is_thread_of_a_person(self.get_raw_doc(doc_id_or_url, include_comments=True), str(comment_id or suggestion_id), warnings):
            raise ReplyRefusedError(refusal_reason)
        result = self.batch_update(doc_id_or_url, payload)
        return dataclasses.replace(result, warnings=[*result.warnings, *warnings]) if warnings else result

    def format_tables(
        self,
        doc_id_or_url: str,
        *,
        tab_id: str | None = None,
        expected_revision_id: str | None = None,
        pageless: bool = True,
        write_mode: DirectWriteMode = "AUTO",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Resize the columns of all top-level tables in one tab (default: first tab) so they need the fewest lines.

        A table is at most DEFAULT_MAX_TABLE_WIDTH_PT wide, or WIDE_MAX_TABLE_WIDTH_PT if it would otherwise split words, and on a
        paged doc with ``pageless=False`` as wide as the page minus margins. One that needs less stays narrower. Tables sharing the same
        header row get identical widths.
        Empty columns, jagged rows, and nested tables produce warnings and are never deleted.
        Skips writing when Pageless mode and all column widths already match. A change to a #suggest doc is refused
        (``SuggestTagRefusedError``) unless write_mode is EDIT, for a change that is PAC; so is its dry run.
        """
        doc_id, effective_tab, tab_id_only = self._resolve_doc_and_tab(doc_id_or_url, tab_id)
        refuse_if_home_is_file(doc_id)
        raw = self.get_raw_doc(doc_id, include_comments=False)
        revision_id = raw.get("revisionId")
        if expected_revision_id is not None and revision_id != expected_revision_id:
            raise RevisionConflictError(
                f"Revision mismatch on {doc_id}: expected {expected_revision_id!r}, current is {revision_id!r}. Nothing was written. Re-run dry-run before applying."
            )

        doc_tab, _ = select_tab(raw, tab_id=effective_tab, id_only=tab_id_only)
        plan = plan_table_column_widths(
            raw,
            tab_id=effective_tab,
            tab_id_only=tab_id_only,
            pageless=pageless,
        )
        requests: list[dict[str, Any]] = []
        current_mode = ((doc_tab.get("documentStyle") or {}).get("documentFormat") or {}).get("documentMode")
        if pageless and current_mode != "PAGELESS":
            requests.append(build_pageless_request(plan["tab_id"]))
        requests.extend(plan["requests"])

        changed = bool(requests)
        if requests:
            _refuse_direct_on_suggest(raw, write_mode, f"change the layout of {doc_id}", tab_id=effective_tab, tab_id_only=tab_id_only)
        if not dry_run and requests:
            if not isinstance(revision_id, str) or not revision_id.strip():
                raise ValueError(f"Refusing format_tables on {doc_id}: document response missing revisionId.")
            write_control: dict[str, Any] = {"requiredRevisionId": revision_id}
            payload: dict[str, Any] = {
                "requests": requests,
                "writeControl": write_control,
            }
            res = self.batch_update(doc_id, payload)
            revision_id = res.revision_id or revision_id

        return {
            "output_state": "ok",
            "how_to_change": how_to_change(raw, effective_tab, tab_id_only),
            "document_id": doc_id,
            "url": doc_url(doc_id),
            "tab_id": plan["tab_id"],
            "pageless": pageless,
            "max_width_pt": plan["max_width_pt"],
            "wide_max_width_pt": plan["wide_max_width_pt"],
            "dry_run": dry_run,
            "changed": changed,
            "tables_formatted": len(plan["tables"]),
            "tables": plan["tables"],
            "warnings": plan["warnings"],
            "revision_id": revision_id,
        }


def agent_account_matcher() -> IgnoredAccounts:
    """Return NN's agent accounts: the ones human-edits-watch ignores (its config file, else every local account)."""

    def _resolve_identity(acct: str) -> dict[str, Any]:
        with GoogleDocsClient(account=acct) as c:
            return c.get_drive_user_identity()

    return resolve_ignored_accounts(None, resolve_identity=_resolve_identity)


def is_thread_of_a_person(raw: dict[str, Any], thread_id: str, warnings: list[str]) -> bool:
    """Whether the thread is in ``raw``, which must be read with comments, and someone who is known not to be an agent started it.

    If the agent accounts can't be looked up, the answer is no, and ``warnings`` gets the reason.
    """
    threads = [(t.get("commentId") or t.get("suggestionId"), t) for kind in ("comments", "suggestions") for t in raw.get(kind) or [] if isinstance(t, dict)]
    author = next(((t.get("headPost") or {}).get("author") or {} for tid, t in threads if tid == thread_id), {})
    if not author or author.get("me") is True:
        return False
    try:
        return not agent_account_matcher().matches(author)
    except Exception as exc:  # noqa: BLE001 - a reply isn't held back because the agent accounts can't be looked up
        warnings.append(
            f"The reply in thread {thread_id} wasn't checked for a suggestion's ID or a link to the tracked work, because the agent accounts "
            f"couldn't be looked up ({' '.join(str(exc).split())}). If a person started the thread, check the reply yourself."
        )
        return False


def thread_settle_refusals(raw: dict[str, Any], *, comment_ids: Iterable[str] = (), suggestion_ids: Iterable[str] = ()) -> dict[str, str]:
    """Return why an agent may not resolve these comment threads or reject these suggestions, by ID; those it may are left out.

    ``raw`` must be read with comments. Only a thread that an agent account started may be settled by an agent, so a thread
    that isn't in the read, has no author, or can't be checked because the agent accounts can't be looked up is refused.
    """
    wanted = [("comment", "commentId", tid) for tid in comment_ids] + [("suggestion", "suggestionId", tid) for tid in suggestion_ids]
    if not wanted:
        return {}
    lookup_error = ""
    agents = IgnoredAccounts(ignore_self=False)
    try:
        agents = agent_account_matcher()
    except Exception as exc:  # noqa: BLE001 - whatever the lookup hits, an unknown starter means refuse
        lookup_error = f"the agent accounts couldn't be looked up ({' '.join(str(exc).split())})"
    refusals: dict[str, str] = {}
    for kind, id_key, tid in wanted:
        thread = next((t for t in raw.get(f"{kind}s") or [] if isinstance(t, dict) and t.get(id_key) == tid), None)
        author = ((thread or {}).get("headPost") or {}).get("author") or {}
        if thread is not None and not lookup_error and agents.matches(author):
            continue
        if thread is None:
            why = "it isn't among the doc's threads, so who started it is unknown"
        elif lookup_error:
            why = f"{lookup_error}, so who started it is unknown"
        elif not author:
            why = "Google doesn't say who started it"
        else:
            why = f"{author.get('displayName') or 'an unknown account'} started it, not an agent account"
        action, instead = (
            ("resolve comment thread", "Neither the reply nor the resolution was posted. Send the reply again without resolve, and leave the thread open")
            if kind == "comment"
            else ("reject suggestion", "Reply on the suggestion and leave it pending")
        )
        refusals[tid] = f"Refusing to {action} {tid}: {why}. {instead}; only the user settles their own threads."
    return refusals


def threads_of_people_refusals(threads: dict[str, dict[str, Any] | None]) -> dict[str, str]:
    """Return why each of these comment and suggestion threads counts as a person's, by ID; those with only agents' posts are left out.

    ``threads`` has None for one that isn't in the read. Any doubt about who posted makes a thread a person's.
    """
    if not threads:
        return {}
    try:
        agents = agent_account_matcher()
    except Exception as exc:  # noqa: BLE001 - whatever the lookup hits, an unknown author means refuse
        why = f"the agent accounts couldn't be looked up ({' '.join(str(exc).split())}), so who posted there is unknown"
        return dict.fromkeys(threads, why)
    refusals: dict[str, str] = {}
    for thread_id, thread in threads.items():
        authors = [post.get("author") or {} for post in ((thread or {}).get("headPost") or {}, *((thread or {}).get("replies") or []))]
        if others := [author for author in authors if not agents.matches(author)]:
            name = next((author["displayName"] for author in others if author.get("displayName")), None)
            refusals[thread_id] = f"{name} posted there, not an agent account" if name else "Google doesn't say who posted there"
    return refusals


def add_threads_awaiting_agent(result: dict[str, Any]) -> dict[str, Any]:
    """Return a read_doc result with threads_awaiting_agent placed just before its text, and answered_by in each open comment that has notes.

    The agent accounts are looked up only when some open thread's last message isn't this account's own,
    since without the human-edits-watch config file the lookup calls Google once per local account. If the
    lookup fails, the read still succeeds: other agents' threads are listed too, and a warning says so.
    """
    agents: IgnoredAccounts | None = None
    warning: str | None = None

    def is_agent(author: dict[str, Any]) -> bool:
        nonlocal agents, warning
        if author.get("me") is True:
            return True
        if agents is None:
            try:
                agents = agent_account_matcher()
            except Exception as exc:  # noqa: BLE001 - whatever the lookup hits, a read must not fail over this list
                agents = IgnoredAccounts()
                warning = f"Couldn't look up the agent accounts, so this list may include other agents' messages: {' '.join(str(exc).split())}"
        return agents.matches(author)

    if ANSWER_NOTES in result:
        notes, statuses = result[ANSWER_NOTES]
        comments = with_answered_by(result["comments"], notes, statuses, is_agent)
        result = {**{key: value for key, value in result.items() if key != ANSWER_NOTES}, "comments": comments}
    added: dict[str, Any] = {"threads_awaiting_agent": threads_awaiting_agent(result, is_agent)}
    if warning:
        added["threads_awaiting_agent_warning"] = warning
    before_text = {k: result[k] for k in ("output_state", "document_id", "title", "revision_id", "tab_id", "tabs", "url", "cold_read") if k in result}
    return {**before_text, **added, **{k: v for k, v in result.items() if k not in before_text}}


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
