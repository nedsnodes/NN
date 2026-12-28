"""Google Docs API v1 + Drive API v3 client with native Suggested Edits and anchored comments."""

from __future__ import annotations

import contextlib
import errno
import functools
import itertools
import json
import math
import os
import random
import re
import shlex
import ssl
import sys
import uuid
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from time import sleep
from typing import Any, Literal, NamedTuple, Self
from urllib.parse import parse_qs, urlparse

import httpx
from pydantic import BaseModel, Field

from nn_gdocs.agent_oauth_tokens import load_credentials, resolve_account
from nn_gdocs.cold_read_check import check_cold_read, cold_read_line, cold_read_text
from nn_gdocs.comment_text_gone import comments_with_text_gone
from nn_gdocs.doc_drive_values import DriveValues, parse_drive_values, shown_doc_values, text_fingerprint
from nn_gdocs.doc_header_edit import (
    HEADER_DIRECT_REASON,
    drop_notified_entry,
    is_calling_agent_settled,
    may_accept_in_header,
    may_edit_header_directly,
    notified_agents,
    suggestion_is_header_only,
)
from nn_gdocs.doc_name_links import (
    CodeFontVerdict,
    DocNameLinker,
    InlineLinkSpan,
    NameFinder,
    NamesFound,
    delete_kept_titles,
    find_no_names,
    load_doc_titles,
    load_glossary_terms,
)
from nn_gdocs.doc_read_trim import threads_awaiting_agent
from nn_gdocs.doc_text_index import (
    GREEN_TERM_STYLE,
    LIST_MARKER,
    ParagraphPlace,
    TextAround,
    TextRange,
    _first_horizontal_rule_index,
    body_end_index,
    body_ends_in_link,
    build_char_index_map,
    code_look_at,
    collect_tab_suggestion_ids,
    encode_markdown_url,
    fence_after,
    find_text_range,
    has_code_font,
    has_words_in_code_font,
    is_item_with_mark,
    loses_header_lines,
    paragraph_at,
    render_accepted_markdown,
    render_document_markdown,
    resolve_write_mode,
    select_tab,
    short_links_as_words,
    split_at_line_breaks,
    split_heading_marks,
    split_list_markers,
    styles_not_to_take,
    styles_taken_at,
    text_around,
    utf16_len,
    without_outer_lines,
)
from nn_gdocs.human_edits_watch import IgnoredAccounts, resolve_ignored_accounts
from nn_gdocs.junk_doc_check import junk_refusals
from nn_gdocs.nn_agents_config import green_glossary_id, nn_folder, website_docs
from nn_gdocs.nn_gdocs_errors import (
    ApiNotFoundError,
    ApiPreconditionError,
    ApiServerError,
    DocFullError,
    ExportTargetExistsError,
    HeaderLossRefusedError,
    RenameRefusedError,
    ReplyRefusedError,
    RevisionConflictError,
    SoleEditorRefusedError,
    SuggestionAcceptRefusedError,
    SuggestTagRefusedError,
    TargetNotFoundError,
    ThreadSettleRefusedError,
    WriteUnconfirmedError,
)
from nn_gdocs.numbered_lines import (
    NO_NUMBER_MARKS,
    NUMBER_MARKS,
    ListItem,
    NumberMarks,
    SettledText,
    count_lines_joining_above,
    items_taken,
    list_items,
    settle_insertion,
    settle_replacement,
    settle_whole_text,
    split_number_marks,
)
from nn_gdocs.table_column_widths_fit import CellText, fit_column_widths_with_fewest_splits, measure_cell

DOCS_API = "https://docs.googleapis.com/v1/documents"
DRIVE_API = "https://www.googleapis.com/drive/v3/files"
DRIVE_VALUES_TIMEOUT_S = 3.0  # Drive answered in 0.14 s in the median (2026-12-27)
_PROPERTIES_ONLY = {"fields": "properties", "supportsAllDrives": "true"}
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
# The user's list style: real bullets with half a line (6 pt) below each item.
LIST_BULLET_PRESET = "BULLET_DISC_CIRCLE_SQUARE"
LIST_NUMBER_PRESET = "NUMBERED_DECIMAL_ALPHA_ROMAN"
APPEND_REVISION_CONFLICT_ATTEMPTS = 3
READ_BEFORE_RETRY = "Read the doc before trying again, or the change may be made twice."
LOOK_BEFORE_CREATING_AGAIN = "Look for the title in the folder before trying again, or there may be two docs."
# Google counts each account's reads and its writes by the minute. Together the waits for one request stay under the 60 seconds after which NN's programs stop nn-gdocs.
RATE_LIMIT_WAITS_S = (5, 15, 25)
NO_CONNECTION_ERRORS = (httpx.ConnectTimeout, httpx.ConnectError)  # nothing was sent; a failed TLS handshake is one of these too
NO_CONNECTION_WAITS_S = (1, 3)
READ_NO_ANSWER_WAITS_S = (1,)
# Google gives no reason when it refuses an insert into a full doc. NN's scratchpad was refused at 1.55 million
# characters, so a precondition refusal on a doc past this size is reported as a full doc.
FULL_DOC_MIN_CHARS = 1_000_000
_DISC_GLYPH = "\u25cf"
_ORDERED_GLYPH_TYPES = frozenset({"DECIMAL", "ZERO_DECIMAL", "UPPER_ALPHA", "ALPHA", "UPPER_ROMAN", "ROMAN"})
LIST_ITEM_SPACE_BELOW_PT = 6
PARAGRAPH_KINDS = ("h1", "h2", "h3", "h4", "h5", "h6", "bullet", "normal_text")

_DOC_URL_RE = re.compile(r"/document/d/([A-Za-z0-9_-]+)")
_FOLDER_URL_RE = re.compile(r"/folders/([A-Za-z0-9_-]+)")
_SAFE_DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
GOOGLE_DOC_MIME_TYPE = "application/vnd.google-apps.document"
GOOGLE_FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"
FOLDERS_PER_LIST_QUERY = 40  # keeps the files.list query well under Drive's length limit
PERMISSION_IDS_OF_ANYONE = frozenset({"anyoneWithLink", "anyone"})  # the IDs that Drive gives to a sharing with anyone: by link, and also found by a search
DRIVE_ID_MIN_LENGTH = 25  # Drive file IDs seen so far run 28 to 44 characters
_INLINE_LINK_HEAD_RE = re.compile(r"\[([^\[\]\n]+)\]\((https?://)")
_DOCS_STRIPPED_CTRL_RE = re.compile(r"[\x00-\x08\x0c\x0e-\x1f\x7f\ue000-\uf8ff]")
_ALLOWLISTED_API_STATUSES: set[str] = {
    "INVALID_ARGUMENT",
    "FAILED_PRECONDITION",
    "UNAUTHENTICATED",
    "PERMISSION_DENIED",
    "NOT_FOUND",
    "ALREADY_EXISTS",
    "RESOURCE_EXHAUSTED",
    "ABORTED",
    "UNAVAILABLE",
    "DEADLINE_EXCEEDED",
    "INTERNAL",
}
_ALLOWLISTED_API_REASONS: set[str] = {
    "SERVICE_DISABLED",
    "ACCESS_TOKEN_EXPIRED",
    "ACCESS_TOKEN_SCOPE_INSUFFICIENT",
    "RATE_LIMIT_EXCEEDED",
    "notFound",
    "forbidden",
    "insufficientFilePermissions",
    "authError",
    "invalid",
    "badRequest",
    "failedPrecondition",
    "exportSizeLimitExceeded",
    "fileNotExportable",
    "rateLimitExceeded",
    "userRateLimitExceeded",
    "dailyLimitExceeded",
    "storageQuotaExceeded",
}
# Drive gives its rate limit as HTTP 403 with one of these reasons. Its limits for a day and for sharing have other reasons.
_RATE_LIMIT_403_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded", "RATE_LIMIT_EXCEEDED"})

WriteMode = Literal["EDIT", "SUGGEST"]
# "AUTO" reads the doc's header tag on the write's own read: #suggest gives SUGGEST, anything else EDIT.
RequestedWriteMode = Literal["EDIT", "SUGGEST", "AUTO"]
DirectWriteMode = Literal["EDIT", "AUTO"]  # for a write that can't be a suggestion: AUTO refuses it on a #suggest doc


def extract_doc_and_tab(doc_id_or_url: str) -> tuple[str, str | None]:
    """Extract and validate ``(doc_id, tab_id_from_url)`` from a bare ID or Google Docs URL."""
    raw = doc_id_or_url.strip()
    m = _DOC_URL_RE.search(raw)
    if not m:
        if not _SAFE_DRIVE_ID_RE.match(raw):
            raise ValueError(f"Invalid Google Doc ID or URL: {doc_id_or_url!r}")
        return raw, None
    doc_id = m.group(1)
    if not _SAFE_DRIVE_ID_RE.match(doc_id):
        raise ValueError(f"Invalid Google Doc ID or URL: {doc_id_or_url!r}")
    parsed = urlparse(raw)
    qs = parse_qs(parsed.query, keep_blank_values=True)
    url_tab: str | None = None
    if "tab" in qs:
        raw_tab = qs["tab"][0]
        if not raw_tab.strip():
            raise ValueError("Tab selector in URL must not be empty.")
        url_tab = raw_tab
    return doc_id, url_tab


def extract_doc_id(doc_id_or_url: str) -> str:
    """Accept either a bare Google Doc ID or a docs.google.com URL."""
    doc_id, _ = extract_doc_and_tab(doc_id_or_url)
    return doc_id


def extract_folder_id(folder_id_or_url: str) -> str:
    """Extract and validate a Google Drive folder ID from a bare ID or folder URL."""
    raw = folder_id_or_url.strip()
    m = _FOLDER_URL_RE.search(raw)
    folder_id = m.group(1) if m else raw
    if not _SAFE_DRIVE_ID_RE.match(folder_id):
        raise ValueError(f"Invalid Google Drive folder ID: {folder_id_or_url!r}")
    return folder_id


def doc_url(doc_id: str) -> str:
    return f"https://docs.google.com/document/d/{doc_id}/edit"


def _api_error(resp: httpx.Response) -> dict[str, Any]:
    """The error object in Google's answer, or an empty dict if the answer holds none."""
    try:
        body = resp.json()
    except ValueError:
        return {}
    err = body.get("error") if isinstance(body, dict) else None
    return err if isinstance(err, dict) else {}


def _api_error_reason(resp: httpx.Response) -> str | None:
    """The first allowlisted reason in Google's answer: Drive's own (errors) before the general one (details)."""
    err = _api_error(resp)
    for item in [*(err.get("errors") or []), *(err.get("details") or [])]:
        if isinstance(item, dict) and item.get("reason") in _ALLOWLISTED_API_REASONS:
            return str(item["reason"])
    return None


def _is_rate_limit(resp: httpx.Response) -> bool:
    """True when Google refused the request for its rate limit: HTTP 429, or 403 with a reason that says so."""
    return resp.status_code == 429 or (resp.status_code == 403 and _api_error_reason(resp) in _RATE_LIMIT_403_REASONS)


def _safe_api_error_message(operation: str, resp: httpx.Response) -> str:
    """Build a secret-free API error message using only operation, status code, and allowlisted reason."""
    parts = [f"Google API {operation} failed (HTTP {resp.status_code}"]
    status = _api_error(resp).get("status")
    if isinstance(status, str) and status in _ALLOWLISTED_API_STATUSES:
        parts.append(f", status={status}")
    if reason := _api_error_reason(resp):
        parts.append(f", reason={reason}")
    parts.append(").")
    return "".join(parts)


def _not_found_message(operation: str, resp: httpx.Response, url: str, account: str) -> str:
    """The message for HTTP 404. The missing ID is in the address, except for a thread in a batchUpdate and for a folder that is listed or created in."""
    path = urlparse(url).path
    missing = f"Google found nothing at {path}"
    if path.endswith(":batchUpdate"):
        missing = f"A comment or suggestion that the command names isn't there, or {missing}"
    elif path.endswith("/files"):
        missing = "Google didn't find the folder (the one you gave, or else the configured NN folder)"
    return (
        f"{_safe_api_error_message(operation, resp)} {missing}, or the signed-in account has no access to it. Check each ID you gave "
        f"(a title is not an ID), then the account: nn-gdocs --account {account} auth whoami, or the MCP tool gdocs_whoami, shows it."
    )


def _pick_write_mode(raw: dict[str, Any], requested: RequestedWriteMode, tab_id: str | None, tab_id_only: bool) -> tuple[WriteMode, str | None]:
    """Return the write mode to use and, for AUTO, why: AUTO follows the doc's #edit/#suggest header tag."""
    if requested != "AUTO":
        return requested, None
    mode, reason = resolve_write_mode(raw, "auto", tab_id, tab_id_only)
    return ("SUGGEST" if mode == "SUGGEST" else "EDIT"), reason


def _refuse_direct_on_suggest(raw: dict[str, Any], requested: DirectWriteMode, action: str, *, tab_id: str | None, tab_id_only: bool) -> None:
    """Raise SuggestTagRefusedError if AUTO is asked for a write that can't be a suggestion, on a #suggest doc."""
    if _pick_write_mode(raw, requested, tab_id, tab_id_only)[0] == "SUGGEST":
        raise SuggestTagRefusedError(
            f"Refusing to {action}: the doc's header carries #suggest, and this can't be made as a suggestion. Suggest targeted changes "
            'or comment instead; pass mode "edit" only if all of it is PAC (NN_glossary).'
        )


def _tab_body(raw: dict[str, Any], tab_id: str | None, tab_id_only: bool) -> list[dict[str, Any]]:
    body: list[dict[str, Any]] = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)[0].get("body", {}).get("content", [])
    return body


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


class WriteResult(BaseModel):
    output_state: str = "ok"
    changed: bool = True
    dry_run: bool = False
    document_id: str
    url: str
    write_mode: str
    revision_id: str | None = None
    comment_update_state: str | None = None
    replies: list[dict[str, Any]] = []
    cold_read: str | None = None  # a reminder, when the doc needs a cold read as it stood just before this write
    mode_reason: str | None = None  # set when the mode was picked from the doc's tag (AUTO)
    warnings: list[str] = []
    how_to_change: str | None = Field(default=None, exclude=True)  # only the command prints it, so model_dump leaves it out
    is_agent_settled: bool = Field(default=False, exclude=True)  # by the read before this write, notified_agents.py needn't note the calling agent


def _validate_not_protected_boundary(target: TextRange, *, operation: str) -> None:
    if target.ends_on_protected_boundary or (target.segment_end_index is not None and target.end_index >= target.segment_end_index):
        raise ValueError(
            f"Cannot {operation} text ending on a protected structural newline (body end, "
            f"table-cell terminator, or newline immediately before a table; endIndex={target.end_index}). "
            "Trim the trailing newline from your match text."
        )


def _normalize_docs_text(text: str, *, keeps_number_marks: bool = False) -> str:
    """Normalize newlines and strip control chars that Google Docs drops on ``insertText``."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return _DOCS_STRIPPED_CTRL_RE.sub(lambda char: char[0] if keeps_number_marks and char[0] in NUMBER_MARKS else "", normalized)


def parse_inline_links(text: str) -> tuple[str, list[InlineLinkSpan]]:
    """Strip inline Markdown ``[label](https://...)`` syntax into plain text + UTF-16 link spans.

    Supports balanced parentheses inside URLs (e.g. Wikipedia links) and normalizes
    CRLF/CR newlines plus Docs-stripped control characters first so UTF-16 link offsets
    stay exact after Google Docs ingestion.
    """
    normalized = _normalize_docs_text(text)
    if "](" not in normalized:
        return normalized, []

    parts: list[str] = []
    spans: list[InlineLinkSpan] = []
    cursor_in_src = 0
    utf16_cursor = 0
    n = len(normalized)

    while cursor_in_src < n:
        match = _INLINE_LINK_HEAD_RE.search(normalized, cursor_in_src)
        if not match:
            break
        label = match.group(1)
        url_start = match.start(2)
        # Walk URL allowing balanced parentheses and stopping at whitespace or unmatched ')'.
        idx = url_start
        depth = 0
        closed_at: int | None = None
        while idx < n:
            ch = normalized[idx]
            if ch in " \t\n\r":
                break
            if ch == "(":
                depth += 1
            elif ch == ")":
                if depth == 0:
                    closed_at = idx
                    break
                depth -= 1
            idx += 1

        if closed_at is None or closed_at == url_start:
            # Malformed / unclosed URL: emit up through '](' literally and continue scanning.
            literal_end = match.start(2)
            chunk = normalized[cursor_in_src:literal_end]
            parts.append(chunk)
            utf16_cursor += utf16_len(chunk)
            cursor_in_src = literal_end
            continue

        prefix = normalized[cursor_in_src : match.start()]
        if prefix:
            parts.append(prefix)
            utf16_cursor += utf16_len(prefix)

        url = normalized[url_start:closed_at]
        label_len = utf16_len(label)
        parts.append(label)
        spans.append(InlineLinkSpan(utf16_cursor, utf16_cursor + label_len, url))
        utf16_cursor += label_len
        cursor_in_src = closed_at + 1

    tail = normalized[cursor_in_src:]
    if tail:
        parts.append(tail)
    return "".join(parts), spans


_PLAIN_PLACE = ParagraphPlace()


class NewText(NamedTuple):
    """New text as a write inserts it, without its marks, and what they said. Lines are given by their 0-based number."""

    plain: str
    links: list[InlineLinkSpan]
    list_lines: frozenset[int]  # that become bullets
    headings: dict[int, int]  # line -> level
    numbers: NumberMarks

    @property
    def marked_lines(self) -> frozenset[int]:
        """The lines that aren't just text without a mark."""
        return self.list_lines | self.headings.keys() | self.numbers.lines


def parse_new_text(text: str, place: ParagraphPlace, *, at_start: bool, lists: bool = True) -> NewText:
    """Parse text written at ``place``: its links, ``- `` lines, ``# `` lines and the marks of numbered_lines.py.

    ``at_start`` says whether the text starts its paragraph: for a replacement that is where the old text starts, while
    ``place`` is where it ends, since the new text goes in there. Then ``- `` stays literal in a first line that lands
    mid-paragraph, in a code fence (``place.fence`` is the one open there), in a table and without ``lists``.
    """
    normalized = _normalize_docs_text(text, keeps_number_marks=True)
    headings: dict[int, int] = {}
    if place.takes_headings:
        normalized, headings = split_heading_marks(normalized, first_line=at_start, last_line=place.at_text_end, fence=place.fence)
    list_lines: frozenset[int] = frozenset()
    if lists and not (place.in_table or place.in_code_block):
        normalized, list_lines = split_list_markers(normalized, headings=headings, fence=place.fence)
    if 0 in list_lines and not at_start:
        normalized, list_lines = LIST_MARKER + normalized, list_lines - {0}
    normalized, numbers = split_number_marks(normalized)
    plain, links = parse_inline_links(normalized)
    return NewText(plain, links, list_lines, headings, numbers)


def replace_changes_nothing(
    find: str, text: str, target: TextRange, *, at_paragraph_start: bool, preserve_link: bool = True, place: ParagraphPlace = _PLAIN_PLACE
) -> bool:
    """Say whether replacing ``find``, matched at ``target``, with ``text`` would leave the doc as it is.

    The same characters still change the doc when the write turns them into a link, a bullet or a heading, or drops the old link.
    """
    words = short_links_as_words(find)
    if text not in (find, words) or not preserve_link:
        return False
    # The match may be of find as typed, or with each [[WORDS]] in it as WORDS. In the second case the doc already holds the words.
    for found in dict.fromkeys((text, words)):
        new = parse_new_text(found, place, at_start=at_paragraph_start)
        # A "- " or a number found as the mark of a real item isn't text in the doc, so the match is as long as the words without it.
        is_restyled = new.links or new.headings or new.numbers.new_lists or new.numbers.off_list
        if not is_restyled and target.end_index - target.start_index == utf16_len(new.plain):
            return True
    return False


def _goes_above(lines: list[str], place: ParagraphPlace, *, last_line_ends_paragraph: bool, ends_list: bool = False) -> bool:
    """Whether the text is whole lines right above a heading or a list, or with ends_list any list item, which leave that paragraph as it is."""
    is_whole_lines = len(lines) > 1 and (not last_line_ends_paragraph or not lines[-1])
    return place.at_start and (place.in_heading or place.starts_list or ends_list and place.bulleted) and is_whole_lines


def heading_lines_after_write(
    plain_text: str, *, list_lines: Collection[int], headings: Collection[int], place: ParagraphPlace, last_line_ends_paragraph: bool
) -> set[int]:
    """The lines of the new text that are in a heading or title once build_list_paragraph_requests has run."""
    lines = plain_text.split("\n")
    last = len(lines) - 1
    found = set(headings)
    goes_above = _goes_above(lines, place, last_line_ends_paragraph=last_line_ends_paragraph)
    if place.in_heading and 0 not in list_lines and not goes_above:
        found.add(0)
    keeps_last_line = last == 0 or goes_above or not last_line_ends_paragraph
    if place.in_heading and last not in list_lines and keeps_last_line:
        found.add(last)
    return found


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
    if not (list_lines or headings or numbers.lines or numbers.is_rest or clear_inherited_bullets or ends_list or place.in_heading or goes_above):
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
        has_new_bullet = n not in numbers.lines and bulleted and (is_rebulleted or not place.bulleted)
        bullets = _bullet_requests(rng, starts_list=starts_list) if has_new_bullet else []
        is_restyled = (n in headings or place.in_heading) and (n < last or style != place.named_style)
        reqs += _paragraph_requests(
            rng, named_style=style if is_restyled else None, leaves_list=leaves_list, keeps_indent=not leaves_list, is_item=bulleted, bullets=bullets
        )
        if n in numbers.new_lists:
            first_start = start if n - 1 not in numbers.new_lists else first_start
            if makes_numbered_lists and n + 1 not in numbers.new_lists:
                reqs.append(_numbered_list_request(first_start, rng["endIndex"], tab_id))
    return reqs


def _paragraph_requests(
    rng: dict[str, Any], *, named_style: str | None, leaves_list: bool, keeps_indent: bool, is_item: bool, bullets: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Give a paragraph a new kind. ``named_style`` is None when it has that style already.

    As a suggestion, all of this is one suggestion only in this order, and only if a named style is set where it changes. Otherwise Google makes
    two that both set the indent, and the result depends on which one is accepted first.
    """
    requests = _named_style_requests(rng, named_style) if named_style else []
    if leaves_list:
        requests.append({"deleteParagraphBullets": {"range": rng}})
    spacing = {"spaceBelow": {"magnitude": LIST_ITEM_SPACE_BELOW_PT, "unit": "PT"}} if is_item else {}
    fields = "spaceBelow" if keeps_indent else "spaceBelow,indentStart,indentFirstLine"  # a deleted bullet leaves its indent behind
    requests.append({"updateParagraphStyle": {"range": rng, "paragraphStyle": spacing, "fields": fields}})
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
    **line_options: bool,
) -> list[dict[str, Any]]:
    """Insert text at ``base_index``, which is ``place``, and style it: with ``text_styles`` and as ``build_list_paragraph_requests`` says.

    A named style takes away each look that all words of its paragraph share, such as a font or the green of a term, so text styles come after it.
    Bullets and numbers come after the text styles, because they take their look from the text. But a suggestion gives the paragraph that keeps its old line break, which the last line is in, its style as a suggestion of its own. There, text
    styles come first, or a link loses its blue if that one is accepted first. ``code_styles`` keep the font and color of code, which a named style
    would take away. They come before the links, because a color would also take a link's blue.

    When the text breaks a heading in two, the heading's old line break ends up behind the last new line, which is another kind. As a
    suggestion, the text and that line break's new style are then two, and Google drops the style if the text is accepted first. So:

    - Below the whole heading, the new lines go in above the next paragraph instead (``place.below``). Every character is at the same index
      then, and text and style are one suggestion.
    - Where there is no such paragraph, or the text goes into the heading's middle, the style is set before the lines go in: the new line
      breaks take it over, and the one that now ends the heading gets the heading's style back. A new style also takes away a look that all words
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
        **line_options,
    )
    named = {r["updateParagraphStyle"]["range"]["startIndex"]: r for r in styles if _sets_named_style(r)}
    text_styles = [*code_styles, *text_styles] if named else text_styles

    def without_loss(requests: list[dict[str, Any]], start: int) -> list[dict[str, Any]]:
        """The new kind of the paragraph that starts at ``start`` and keeps its old line break. It has to leave the font of code there."""
        is_restyled = bool(code_styles) and any(r in named.values() for r in requests)
        return _keep_look_of_paragraph(requests, start, tab_id) if is_restyled else requests

    last_line = base_index + utf16_len(plain_text[: plain_text.rfind("\n") + 1])
    if write_mode == "EDIT" or not place.in_heading or last_line == base_index or last_line not in named:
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
        *([] if base_index in named else _named_style_requests(spare, place.named_style)),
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


def _link_request(rng: dict[str, Any], link: dict[str, Any] | None) -> dict[str, Any]:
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
            reqs.append(_link_request(whole, None))
        return [*reqs, _link_request(whole, effective_uniform_link)]
    if boundary_has_link:
        reqs.append(_link_request(whole, None))
    for span in [*inline_links, *names.links]:
        reqs.append(_link_request(_api_range(base_index + span.utf16_start, base_index + span.utf16_end, tab_id), {"url": span.url}))
    return reqs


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
    text: str  # typed_text with its short links written out; both, and find, have the marks of numbered_lines.py for their numbers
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
    ends_list: bool = False  # in narrowed: new lines without a mark below its first list item are normal text, as the unchanged line below it is
    lines_above: int = 0  # how many of those stand above narrowed,
    lines_below: int = 0  # and below it
    added_lines: range | None = None  # with a line of code in the target, if all of its lines that have text stay: the numbers of the new ones
    font_beside: CodeFontVerdict | None = None  # with unchanged lines that can't be left out: what becomes of the font, if code_font can't say it
    only_takes_lines: bool = False  # with a line of code in the target, and all new lines were there before

    @property
    def marked_lines(self) -> frozenset[int]:
        return self.list_lines | self.headings.keys() | self.numbers.lines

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
        if self.is_same or self.only_takes_lines or not self.plain_text.strip() or first.in_code_block or last.in_code_block:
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
        if is_new_kind and self.added_lines is None:  # beside code that stays, a new line says nothing about it
            return "dropped"
        fence, is_all_fenced = first.fence, True
        for line in lines:
            was_open, fence = fence, fence_after(line, fence)
            is_all_fenced &= bool(was_open or fence or not line.strip())
        # New lines between the first and the last one go in at the last paragraph, or below the first one if they join its list.
        joins_first = self.added_lines is not None and len(lines) > 1 < len(words) and (self._continues_list or bool(self._lines_below_first))
        landing = landings[0] if joins_first else landings[-1]
        return "kept" if len(lines) != len(words) and landing in in_code and not is_all_fenced else None

    @functools.cached_property
    def _words(self) -> list[TextRange]:
        """The words that go in each paragraph."""
        return split_at_line_breaks(self.raw, self.target, tab_id=self.tab_id, tab_id_only=self.tab_id_only)

    @functools.cached_property
    def _replaced_lines(self) -> Collection[int] | None:
        """With as many new lines as paragraphs, and more than one: the numbers of those that aren't the same as before."""
        lines = _normalize_docs_text(self.text, keeps_number_marks=True).split("\n")
        return self._lines_that_change(self._words, lines, self._fences(lines)).keys() if 1 < len(lines) == len(self._words) else None

    def _outer_line_stays(self, n: int, old_lines: list[str], new_lines: list[str]) -> bool:
        """Whether new line n, which is the same as the old one in its place from the start or the end, leaves its paragraph as it is."""
        m = n if old_lines[: n + 1] == new_lines[: n + 1] else n + len(old_lines) - len(new_lines)
        words = self._words[m]
        place = replace(self._place_at(words.end_index), fence=self._fences(new_lines)[n])
        found, typed = self.find.split("\n")[m], self.typed_text.split("\n")[n]  # with the marks for their numbers
        return _line_stays(found, typed, typed, words, place, at_start=n > 0 or self.first.at_start, preserve_link=True)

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
        if self.narrowed:
            return self.narrowed.font_to_tell
        if self.font_beside:
            return self.font_beside if self.font_beside.in_doubt else None
        if not self.code_font:
            return None
        new = self._replaced_lines if self.added_lines is None else self.added_lines
        text = "\n".join(line for n, line in enumerate(self.plain_text.split("\n")) if new is None or n in new)
        return CodeFontVerdict(self.code_font, text)

    @property
    def restyles_last_paragraph(self) -> bool:
        """Whether the last line becomes normal text, off its list.

        With - or # in the text, a line without one is a paragraph of its own, not the next item. But where the old text goes from one kind of
        paragraph, list or level to another, the last line keeps what the last paragraph has. With ends_list, it never stays an item.
        """
        first, last = self.first, self.last
        old, new = self.target.text.split("\n"), self.plain_text.split("\n")
        last_line = len(new) - 1
        if len(old) in (1, len(new)) or not last_line or not (old[-1] or new[-1]):
            return False
        is_alike = (first.named_style, first.list_level) == (last.named_style, last.list_level) and not last.in_heading
        return last.bulleted and last.at_text_end and (self.ends_list or is_alike and self.is_marked) and last_line not in self.marked_lines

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
            return self.narrowed.build_requests(write_mode, leaves_list=leaves_list)
        leaves_list = leaves_list or self.ends_list
        old_lines, new_lines = self.target.text.split("\n"), _normalize_docs_text(self.text, keeps_number_marks=True).split("\n")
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
            found, typed = self.find.split("\n"), _normalize_docs_text(self.typed_text, keeps_number_marks=True).split("\n")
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

    def items_gone(self, items: Iterable[ListItem]) -> list[ListItem]:
        """The items that a direct edit takes off their list: their paragraphs go, or become another kind."""
        if self.narrowed:
            return self.narrowed.items_gone(items)
        items = list(items)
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
        return self.first.bulleted and self.last.bulleted and not self.is_marked and not self.ends_list

    def _gives_same_kinds(self, narrowed: Replacement, above: int, below: int) -> bool:
        """Whether each new line gets the same kind of paragraph if the lines that stay, above and below narrowed, are left out.

        Of the whole change, the first new line keeps the kind of the first paragraph, and the last one that of the last. Others without a mark are
        normal text, or items if the change is inside one list.
        """
        old, new = narrowed.target.text.count("\n") + 1, narrowed.plain_text.count("\n") + 1
        if new == 1 and not below:
            return True
        first, last = narrowed.first.kind, narrowed.last.kind
        if self._continues_list:  # at the level of its first item
            return (
                narrowed._continues_list
                and self.first.list_level == narrowed.first.list_level
                and (not below or self.first.list_level == narrowed.last.list_level)
            )
        if new == 1:
            return last == ("normal_text" if above else first) != "" and (above > 0 or narrowed.first.list_level == narrowed.last.list_level)
        keeps_first = not above or first == "normal_text" or 0 in narrowed.marked_lines
        is_normal = old == 1 or narrowed.restyles_last_paragraph  # below the first line in one paragraph, new lines are normal text by themselves
        has_kind = last == "normal_text" or new - 1 in narrowed.marked_lines or is_normal == (below > 0 or self.restyles_last_paragraph)
        return keeps_first and has_kind

    @property
    def _lines_below_first(self) -> int:
        """How many of the lines between the first and the last are numbered ones that go in below the first paragraph, to join its list."""
        return count_lines_joining_above(_normalize_docs_text(self.text, keeps_number_marks=True).split("\n")[1:-1])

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
        lines = _normalize_docs_text(self.text, keeps_number_marks=True).split("\n")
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
        found, typed = self.find.split("\n"), _normalize_docs_text(self.typed_text, keeps_number_marks=True).split("\n")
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


def _same_lines(old: list[str], new: list[str]) -> int:
    """How many lines are the same at the start of both."""
    return len(list(itertools.takewhile(lambda pair: pair[0] == pair[1], zip(old, new, strict=False))))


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
) -> Replacement:
    """Plan to replace ``find``, matched at ``target``, with ``text``. ``names`` finds the names of NN docs to link. ``without_items``: see ``settle_insertion``.

    If lines of code are replaced by another number of lines, the lines that are the same at the start and at the end are left out of the change, so
    that they keep their font. An empty one is there if both texts end with a line break: with it, the last new lines would go in at the start of the
    next paragraph, and take its font.
    """
    first, last = (paragraph_at(raw, index, tab_id=tab_id, tab_id_only=tab_id_only) for index in (target.start_index, target.end_index))
    place = replace(last, fence=first.fence)
    if is_item_with_mark(find, target.text):
        first = replace(first, at_start=True)  # also behind words of the item that are pending deletion
    found, find = find, settle_replacement(raw, target, find, find, tab_id=tab_id, tab_id_only=tab_id_only).text
    typed, settled = text, settle_replacement(raw, target, found, text, tab_id=tab_id, tab_id_only=tab_id_only, without_items=without_items)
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
    )
    old_lines, new_lines = (words.replace("\r\n", "\n").replace("\r", "\n").split("\n") for words in (found, typed))
    is_code = not is_same and has_words_in_code_font(_tab_body(raw, tab_id, tab_id_only), target) and not target.ends_on_protected_boundary
    is_code = is_code and any(planned._is_code(words) for words in planned._words)  # not only a green term
    if is_code and len(old_lines) != len(new_lines) and (preserve_link or not target.link_spans):
        above = _same_lines(old_lines, new_lines)
        below = _same_lines(old_lines[above:][::-1], new_lines[above:][::-1])
        old, new = old_lines[above : len(old_lines) - below], new_lines[above : len(new_lines) - below]
        added = None if "".join(old).strip() else range(above, len(new_lines) - below)
        planned = replace(planned, added_lines=added, only_takes_lines=not new)
        inner = without_outer_lines(raw, target, above, below, tab_id=tab_id, tab_id_only=tab_id_only) if old and new and above + below else None
        if inner:
            options = {"preserve_link": preserve_link, "names": names, "tab_id": tab_id, "tab_id_only": tab_id_only, "without_items": without_items}
            narrowed = plan_replacement(raw, inner, find="\n".join(old), text="\n".join(new), verdict=verdict, **options)
            left_out = {*range(above), *range(len(new_lines) - below, len(new_lines))}
            # Not if a mark in one of them makes new lines without one normal text in place of items or headings, or if a numbered line joins a list
            # only beside one of them. Nor if the doc has such a mark as typed text, which becomes a real one.
            stay = all(planned._outer_line_stays(n, old_lines, new_lines) for n in left_out & planned.marked_lines)
            has_same_numbers = {n + above for n in narrowed.numbers.lines} == planned.numbers.lines - left_out
            joins_list = len(new) > 1 and narrowed._continues_list and not planned._continues_list
            narrowed = replace(narrowed, ends_list=joins_list)  # it does only if the whole change, with the lines that are left out, is inside the list
            is_same_kind = narrowed.is_marked or not left_out & planned.marked_lines or narrowed.first.kind == narrowed.last.kind == "normal_text"
            if stay and has_same_numbers and is_same_kind and planned._gives_same_kinds(narrowed, above, below):
                return replace(planned, narrowed=narrowed, lines_above=above, lines_below=below)
            in_first = not above and planned._is_code(planned._words[0])  # the first new line keeps the font of code there
            if len(new) == 1 and not above and planned.code_font != "dropped":  # it goes in at the first paragraph alone
                planned = replace(planned, font_beside=CodeFontVerdict("kept", narrowed.plain_text, in_doubt=in_first))
            elif narrowed.code_font and not planned.code_font and not planned._lands_in_code(target.end_index, target.end_index):
                losing = "\n".join(narrowed.plain_text.split("\n")[in_first:])
                planned = replace(planned, font_beside=CodeFontVerdict("dropped", losing, at_ordinary_line=narrowed.code_font == "kept"))
    if not names or is_same:
        return planned
    around = planned._around(target.start_index, target.end_index, first.fence)
    written = names.write_out_short_links(text, replaced=target.text, around=around)
    return replace(planned, text=written, plain_text=parse_new_text(written, place, at_start=first.at_start).plain) if written != text else planned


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
        keeps_indent=keeps_bullet,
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
        bulleted=is_bullet,
        numbered=kind == "number",
        nested=is_bullet and place.nested and not place.numbered,
        starts_list=is_bullet,
    )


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

    needs_paragraphs = bool(list_lines or headings or numbers.lines or numbers.is_rest or ((ends_in_list_item or place.in_heading) and "\n" in plain_text))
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
    normalized = _normalize_docs_text(text, keeps_number_marks=True).rstrip("\n")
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


def build_insert_comment_requests(
    anchor: TextRange,
    content: str,
    *,
    required_revision_id: str | None = None,
) -> dict[str, Any]:
    """Build a native Google Docs API v1 InsertCommentRequest payload."""
    if not content:
        raise ValueError("Comment text must not be empty.")
    req: dict[str, Any] = {
        "content": content,
        "range": anchor.to_api_range(),
    }
    payload: dict[str, Any] = {"requests": [{"insertComment": req}]}
    if required_revision_id:
        payload["writeControl"] = {"requiredRevisionId": required_revision_id}
    return payload


def build_reply_comment_requests(
    comment_id: str | None = None,
    content: str = "",
    *,
    suggestion_id: str | None = None,
    action: Literal["RESOLVE", "REOPEN"] | None = None,
) -> dict[str, Any]:
    """Build a native Google Docs API v1 AddCommentReplyRequest payload."""
    if bool(comment_id) == bool(suggestion_id):
        raise ValueError("Provide exactly one of comment_id or suggestion_id.")
    if suggestion_id and action:
        raise ValueError("Google Docs API does not allow resolve/reopen on suggestion-thread replies.")

    if not content.strip():
        raise ValueError("The reply is empty; give its text.")
    post: dict[str, Any] = {"content": content}
    if action:
        post["commentAction"] = action

    reply_req: dict[str, Any] = {"post": post}
    if comment_id:
        reply_req["commentId"] = comment_id
    else:
        reply_req["suggestionId"] = suggestion_id
    return {"requests": [{"addCommentReply": reply_req}]}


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
    take_off = [_link_request(rng, None)] if target.link_starts_before or target.link_goes_on else []
    return {"requests": [*take_off, _link_request(rng, {"url": url})], "writeControl": write_control}


def build_reject_suggestion_requests(suggestion_id: str) -> dict[str, Any]:
    """Build a native Google Docs API v1 RejectSuggestionRequest payload."""
    sid = suggestion_id.strip()
    if not sid:
        raise ValueError("suggestion_id must not be empty.")
    return {"requests": [{"rejectSuggestion": {"suggestionId": sid}}]}


def build_delete_suggestion_requests(suggestion_id: str) -> dict[str, Any]:
    """Build a native Google Docs API v1 DeleteSuggestionRequest payload (author-only)."""
    sid = suggestion_id.strip()
    if not sid:
        raise ValueError("suggestion_id must not be empty.")
    return {"requests": [{"deleteSuggestion": {"suggestionId": sid}}]}


def _cell_plain_text(cell: dict[str, Any]) -> str:
    parts: list[str] = []
    for el in cell.get("content", []):
        if "paragraph" in el:
            for pe in el["paragraph"].get("elements", []):
                tr = pe.get("textRun")
                if tr:
                    parts.append(str(tr.get("content", "")))
    return "".join(parts).strip()


def _normal_text_style(doc_tab: dict[str, Any]) -> dict[str, Any]:
    """The text style that table text has unless its own runs override it."""
    for style in (doc_tab.get("namedStyles") or {}).get("styles", []):
        if style.get("namedStyleType") == "NORMAL_TEXT":
            return style.get("textStyle") or {}
    return {}


def _table_contains_nested_table(table: dict[str, Any]) -> bool:
    for row in table.get("tableRows", []):
        for cell in row.get("tableCells", []):
            if any("table" in el for el in cell.get("content", [])):
                return True
    return False


# The text width of upright US Letter paper: 8.5 inches less two 1-inch margins, at 72 points an inch.
DEFAULT_MAX_TABLE_WIDTH_PT = 612.0 - 2 * 72.0
# The same paper sideways (11 inches wide): the most a Pageless table may take when it would otherwise split words.
WIDE_MAX_TABLE_WIDTH_PT = 792.0 - 2 * 72.0


def _resolve_paged_width_pt(doc_tab: dict[str, Any]) -> float:
    """Compute printable page width minus margins (fallback: DEFAULT_MAX_TABLE_WIDTH_PT)."""
    style = doc_tab.get("documentStyle") if isinstance(doc_tab.get("documentStyle"), dict) else {}
    page_w = float((style.get("pageSize") or {}).get("width", {}).get("magnitude", 612.0))
    margin_l = float((style.get("marginLeft") or {}).get("magnitude", 72.0))
    margin_r = float((style.get("marginRight") or {}).get("magnitude", 72.0))
    usable = page_w - margin_l - margin_r
    return round(usable, 1) if usable >= 150.0 else DEFAULT_MAX_TABLE_WIDTH_PT


DEFAULT_MIN_COL_PT = 40.0
_WIDTH_TOLERANCE_PT = 0.15


def _validate_positive_pt(name: str, value: float) -> None:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a finite positive number of points, got {value!r}.")


def plan_table_column_widths(
    raw_doc: dict[str, Any],
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
    max_width_pt: float | None = None,
    min_col_pt: float = DEFAULT_MIN_COL_PT,
    pageless: bool = True,
) -> dict[str, Any]:
    """Plan, for every top-level table in a tab, the column widths that need the fewest lines (table_column_widths_fit).

    No table is wider than ``max_width_pt``. Without it, a Pageless table gets at most DEFAULT_MAX_TABLE_WIDTH_PT,
    or up to WIDE_MAX_TABLE_WIDTH_PT if it would otherwise split words, and a paged one the page width minus margins.
    Tables sharing the same column count and normalized header row receive identical widths computed across all
    rows in the group. Empty columns, jagged rows, and
    nested tables produce ``warnings`` (nested tables are skipped; nothing is deleted).
    Unchanged column widths (within 0.15 PT) are omitted from ``requests``.
    """
    if max_width_pt is not None:
        _validate_positive_pt("max_width_pt", max_width_pt)
    _validate_positive_pt("min_col_pt", min_col_pt)

    doc_tab, resolved_tab = select_tab(raw_doc, tab_id=tab_id, id_only=tab_id_only)
    current_mode = ((doc_tab.get("documentStyle") or {}).get("documentFormat") or {}).get("documentMode")
    effective_pageless = pageless or current_mode == "PAGELESS"
    if max_width_pt is not None:
        effective_max_pt = wide_max_pt = max_width_pt
    elif effective_pageless:
        effective_max_pt, wide_max_pt = DEFAULT_MAX_TABLE_WIDTH_PT, WIDE_MAX_TABLE_WIDTH_PT
    else:
        effective_max_pt = wide_max_pt = _resolve_paged_width_pt(doc_tab)
    warnings: list[str] = []
    parsed_tables: list[dict[str, Any]] = []
    groups: dict[tuple[int, tuple[str, ...]], list[list[CellText]]] = {}
    normal_text_style = _normal_text_style(doc_tab)

    table_index = 0
    for el in doc_tab.get("body", {}).get("content", []):
        if "table" not in el:
            continue
        table = el["table"]
        rows = table.get("tableRows", [])
        if not rows:
            continue
        rows_texts = [[_cell_plain_text(cell) for cell in r.get("tableCells", [])] for r in rows]
        ncols = max((len(r) for r in rows_texts), default=0)
        if ncols <= 0:
            continue
        table_index += 1

        if _table_contains_nested_table(table):
            warnings.append(f"Table {table_index} contains a nested table; skipped to avoid squeezing nested content.")
            continue

        cell_rows = [[measure_cell(cell, normal_text_style) for cell in r.get("tableCells", [])] for r in rows]

        for ri, row_cells in enumerate(rows_texts):
            if len(row_cells) != ncols:
                warnings.append(f"Table {table_index} row {ri + 1} has {len(row_cells)} cell(s), expected {ncols} (jagged row).")

        for ci in range(ncols):
            if all(ci >= len(r) or not r[ci] for r in rows_texts):
                warnings.append(f"Table {table_index} column {ci + 1} is completely empty (not deleted; review or remove manually).")

        header_row = rows_texts[0]
        header_norm = tuple(" ".join(cell.lower().split()) for cell in header_row)
        group_key: tuple[int, tuple[str, ...]] | None = (ncols, header_norm) if len(header_row) == ncols and any(header_norm) else None
        if group_key is not None:
            groups.setdefault(group_key, []).extend(cell_rows)

        prev_cols = table.get("tableStyle", {}).get("tableColumnProperties", [])[:ncols]
        prev_widths: list[float | None] = []
        prev_fixed: list[bool] = []
        for ci in range(ncols):
            cp = prev_cols[ci] if ci < len(prev_cols) and isinstance(prev_cols[ci], dict) else {}
            w_obj = cp.get("width") if isinstance(cp.get("width"), dict) else {}
            prev_widths.append(float(w_obj["magnitude"]) if "magnitude" in w_obj else None)
            prev_fixed.append(cp.get("widthType") == "FIXED_WIDTH")

        parsed_tables.append(
            {
                "table_index": table_index,
                "start_index": int(el["startIndex"]),
                "header": header_row,
                "rows": len(rows_texts),
                "ncols": ncols,
                "cell_rows": cell_rows,
                "group_key": group_key,
                "previous_widths_pt": prev_widths,
                "previous_fixed": prev_fixed,
            }
        )

    def fit(cell_rows: list[list[CellText]], ncols: int) -> list[float]:
        return fit_column_widths_with_fewest_splits(cell_rows, ncols, max_total_pt=effective_max_pt, wide_max_total_pt=wide_max_pt, min_col_pt=min_col_pt)

    group_widths = {key: fit(cell_rows, key[0]) for key, cell_rows in groups.items()}

    requests: list[dict[str, Any]] = []
    table_summaries: list[dict[str, Any]] = []
    for item in parsed_tables:
        gkey = item["group_key"]
        widths_pt = group_widths[gkey] if gkey is not None else fit(item["cell_rows"], item["ncols"])
        start_loc: dict[str, Any] = {"index": item["start_index"]}
        if resolved_tab:
            start_loc["tabId"] = resolved_tab
        table_changed = False
        for ci, width_pt in enumerate(widths_pt):
            prev_w = item["previous_widths_pt"][ci]
            is_same = item["previous_fixed"][ci] and prev_w is not None and abs(prev_w - width_pt) <= _WIDTH_TOLERANCE_PT
            if is_same:
                continue
            table_changed = True
            requests.append(
                {
                    "updateTableColumnProperties": {
                        "tableStartLocation": start_loc,
                        "columnIndices": [ci],
                        "tableColumnProperties": {
                            "widthType": "FIXED_WIDTH",
                            "width": {"magnitude": width_pt, "unit": "PT"},
                        },
                        "fields": "width,widthType",
                    }
                }
            )
        table_summaries.append(
            {
                "table_index": item["table_index"],
                "start_index": item["start_index"],
                "header": item["header"],
                "rows": item["rows"],
                "ncols": item["ncols"],
                "previous_widths_pt": item["previous_widths_pt"],
                "widths_pt": widths_pt,
                "changed": table_changed,
            }
        )

    return {
        "tab_id": resolved_tab,
        "max_width_pt": effective_max_pt,
        "wide_max_width_pt": wide_max_pt,
        "tables": table_summaries,
        "warnings": warnings,
        "requests": requests,
    }


def build_pageless_and_table_width_requests(
    raw_doc: dict[str, Any] | None = None,
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
    max_width_pt: float | None = None,
    min_col_pt: float = DEFAULT_MIN_COL_PT,
) -> dict[str, Any]:
    """Build a batchUpdate payload enabling Pageless mode and best-fit table columns."""
    doc_style_req: dict[str, Any] = {
        "documentStyle": {"documentFormat": {"documentMode": "PAGELESS"}},
        "fields": "documentFormat",
    }
    if tab_id:
        doc_style_req["tabId"] = tab_id
    requests: list[dict[str, Any]] = [{"updateDocumentStyle": doc_style_req}]

    if raw_doc is None:
        return {"requests": requests}

    plan = plan_table_column_widths(
        raw_doc,
        tab_id=tab_id,
        tab_id_only=tab_id_only,
        max_width_pt=max_width_pt,
        min_col_pt=min_col_pt,
        pageless=True,
    )
    if plan["tab_id"]:
        doc_style_req["tabId"] = plan["tab_id"]
    requests.extend(plan["requests"])
    return {"requests": requests}


_NO_NN_FOLDER = (
    "no NN folder is configured, so it cannot tell whether the doc is in it. NN_GDOCS_DEFAULT_FOLDER names the folder, "
    "or folder_id in ~/.config/nn-agents/nn-agents.json if that variable is not set at all (set but empty, it means no folder)."
)


def _supports_safe_dir_fd() -> bool:
    # Note: CPython omits `os.replace` from `os.supports_dir_fd` on macOS even though
    # `os.replace(..., src_dir_fd=..., dst_dir_fd=...)` works via POSIX `renameat`.
    return (
        os.name == "posix"
        and os.open in os.supports_dir_fd
        and os.link in os.supports_dir_fd
        and os.unlink in os.supports_dir_fd
        and os.mkdir in os.supports_dir_fd
    )


def _validate_contained_relative_parts(output_path: str | Path, allowed_dir: str | Path) -> tuple[Path, tuple[str, ...]]:
    if not _supports_safe_dir_fd():
        raise RuntimeError(
            "Contained MCP file export requires POSIX dir_fd support (not available on this OS). Omit output_path to return Markdown inline instead."
        )
    root = Path(allowed_dir).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(
            f"Nothing was exported: the configured export directory {root} does not exist. Omit output_path to get the Markdown inline instead."
        )
    raw = Path(output_path).expanduser()
    candidate = raw.resolve() if raw.is_absolute() else (root / raw).resolve()
    try:
        rel = candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Export path {output_path!r} escapes configured export directory {root}.") from exc
    if not rel.parts:
        raise ValueError(f"Export path {output_path!r} cannot target the export root directory itself.")
    return root, rel.parts


def _write_contained_file(
    root: Path,
    rel_parts: tuple[str, ...],
    content: str,
    *,
    overwrite: bool,
) -> Path:
    """Safely write ``content`` inside ``root`` via dir_fd + O_NOFOLLOW + 0600 temp-file staging."""
    dir_flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        dir_flags |= os.O_DIRECTORY
    if hasattr(os, "O_NOFOLLOW"):
        dir_flags |= os.O_NOFOLLOW

    current_fd = os.open(root, dir_flags)
    try:
        for segment in rel_parts[:-1]:
            try:
                os.mkdir(segment, 0o700, dir_fd=current_fd)
            except FileExistsError:
                pass
            next_fd = os.open(segment, dir_flags, dir_fd=current_fd)
            os.close(current_fd)
            current_fd = next_fd

        filename = rel_parts[-1]
        data = content.encode()
        tmp_name = f".nn-gdocs-{uuid.uuid4().hex}.tmp"
        tmp_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            tmp_flags |= os.O_NOFOLLOW

        tmp_fd = os.open(tmp_name, tmp_flags, 0o600, dir_fd=current_fd)
        try:
            with os.fdopen(tmp_fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
                if hasattr(os, "fchmod"):
                    os.fchmod(fh.fileno(), 0o600)

            if not overwrite:
                try:
                    os.link(tmp_name, filename, src_dir_fd=current_fd, dst_dir_fd=current_fd)
                except FileExistsError as exc:
                    raise ExportTargetExistsError(
                        f"Refusing to overwrite existing file at {root.joinpath(*rel_parts)}. Pass overwrite=True to replace it."
                    ) from exc
                except OSError as exc:
                    # SMB/CIFS/exFAT/FUSE mounts often reject linkat(); fall back to atomic O_EXCL + O_NOFOLLOW.
                    if exc.errno not in (errno.EOPNOTSUPP, errno.ENOTSUP, errno.EPERM, errno.EINVAL):
                        raise
                    os.unlink(tmp_name, dir_fd=current_fd)
                    try:
                        direct_fd = os.open(filename, tmp_flags, 0o600, dir_fd=current_fd)
                    except FileExistsError as exists_exc:
                        raise ExportTargetExistsError(
                            f"Refusing to overwrite existing file at {root.joinpath(*rel_parts)}. Pass overwrite=True to replace it."
                        ) from exists_exc
                    direct_stat = os.fstat(direct_fd)
                    try:
                        with os.fdopen(direct_fd, "wb") as direct_fh:
                            direct_fh.write(data)
                            direct_fh.flush()
                            os.fsync(direct_fh.fileno())
                            if hasattr(os, "fchmod"):
                                os.fchmod(direct_fh.fileno(), 0o600)
                    except Exception:
                        try:
                            cur_stat = os.lstat(filename, dir_fd=current_fd)
                            if cur_stat.st_dev == direct_stat.st_dev and cur_stat.st_ino == direct_stat.st_ino:
                                os.unlink(filename, dir_fd=current_fd)
                        except OSError:
                            pass
                        raise
                else:
                    os.unlink(tmp_name, dir_fd=current_fd)
            else:
                os.replace(tmp_name, filename, src_dir_fd=current_fd, dst_dir_fd=current_fd)
        except Exception:
            try:
                os.unlink(tmp_name, dir_fd=current_fd)
            except OSError:
                pass
            raise
    finally:
        os.close(current_fd)

    return root.joinpath(*rel_parts)


def _is_revision_mismatch_response(resp: httpx.Response) -> bool:
    """Return True when Google Docs API returns HTTP 400 for a stale requiredRevisionId.

    Live Docs API v1 returns HTTP 400 with ``status="INVALID_ARGUMENT"`` and message
    ``"The required revision ID '...' does not match the latest revision."``; we also match
    ``status="FAILED_PRECONDITION"`` for backwards compatibility with mocks/older surfaces.
    """
    if resp.status_code != 400:
        return False
    try:
        payload = resp.json()
    except ValueError:
        return False
    err = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(err, dict):
        return False
    status = str(err.get("status") or "")
    msg = str(err.get("message") or "").lower()
    if status == "FAILED_PRECONDITION":
        return "revision" in msg
    return "required revision id" in msg and "does not match" in msg


def _is_precondition_refusal(resp: httpx.Response) -> bool:
    """Return True for HTTP 400 FAILED_PRECONDITION, which is how Google refuses an insert into a full doc."""
    if resp.status_code != 400:
        return False
    try:
        payload = resp.json()
    except ValueError:
        return False
    err = payload.get("error") if isinstance(payload, dict) else None
    return isinstance(err, dict) and err.get("status") == "FAILED_PRECONDITION"


def _looks_like_drive_id(text: str) -> bool:
    """True for a long mix of capitals and digits, which every Drive ID is and no NN doc title is."""
    return len(text) >= DRIVE_ID_MIN_LENGTH and any(c.isupper() for c in text) and any(c.isdigit() for c in text)


def is_doc_title(doc_ref: str, folder_id_or_url: str | None) -> bool:
    """Whether a doc argument is to be looked up as a title in the NN folder; if not, it is a doc's ID or URL. A malformed URL is an error.

    Snake_case titles such as ``merge__hld`` use only characters an ID may hold, so plain text counts as an ID only if it also
    looks like one (_looks_like_drive_id), or if there is no folder to look titles up in.
    """
    try:
        extract_doc_and_tab(doc_ref)
    except ValueError as exc:
        if "://" in doc_ref or "docs.google.com" in doc_ref:
            raise
        if not folder_id_or_url:
            raise ValueError(f"Invalid Google Doc ID or URL: {doc_ref!r}. To name a doc by its exact title, set NN_GDOCS_DEFAULT_FOLDER.") from exc
        return True
    return bool(folder_id_or_url) and "/" not in doc_ref and not _looks_like_drive_id(doc_ref.strip())


# In a result, the title that a doc was found by, and the doc's ID: of the doc itself, and of the doc that a new one goes beside.
FOUND_DOC_FIELDS = ("resolved_from_title", "document_id")
FOUND_BESIDE_FIELDS = ("beside_resolved_from_title", "beside_document_id")


def find_doc_id_of_title(doc_ref: str, open_client: Callable[[], GoogleDocsClient]) -> tuple[str, str | None]:
    """``(doc ID or URL, title it was found by)``; a client is opened only for a title."""
    if not is_doc_title(doc_ref, nn_folder()):
        return doc_ref, None
    with open_client() as client:
        return client.resolve_doc_title(doc_ref, nn_folder())


@functools.cache
def _shared_ssl_context() -> ssl.SSLContext:
    """One TLS context for every client: each new one leaves about 0.6 MB behind once it has connected, and a watch makes thousands of clients."""
    return httpx.create_ssl_context()


def doc_name_linker(client: GoogleDocsClient, *, doc_id: str | None, doc_title: str, colors_terms: bool = True) -> DocNameLinker:
    """The linker for one command's writes to one doc. Without an NN folder it links nothing, and without a glossary it colors nothing."""
    folder = nn_folder()

    def load_titles() -> dict[str, str]:
        assert folder is not None
        folder_id = extract_folder_id(folder)
        return load_doc_titles(folder_id, lambda: {f["id"]: f["name"] for f in client.list_folder(folder_id) if f.get("mimeType") == GOOGLE_DOC_MIME_TYPE})

    glossary = green_glossary_id(doc_id) if colors_terms else None

    def load_terms() -> list[str]:
        assert glossary is not None
        return load_glossary_terms(glossary, lambda: client.get_raw_doc(glossary, include_comments=False))

    def forget_titles() -> None:
        assert folder is not None
        delete_kept_titles(extract_folder_id(folder))

    return DocNameLinker(
        load_titles if folder else None,
        doc_id=doc_id,
        doc_title=doc_title,
        load_terms=load_terms if glossary else None,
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


NOTIFIED_HOW = 'nn-gdocs keeps the header entry "Notified of user edits", and a program sends its agents the messages: don\'t edit it by hand, or message them because of it.'


def how_to_change(raw: dict[str, Any], tab_id: str | None, tab_id_only: bool) -> str:
    """What an agent may do to the doc in ``raw``, by the tag that holds for this tab, whatever mode a write was asked for.

    The command prints it with a read, and with each write that places a change in a doc's text, for agents that haven't
    read the doc. The MCP tools leave it out, because their server's instructions say the same.
    """
    is_suggest = resolve_write_mode(raw, "auto", tab_id, tab_id_only)[0] == "SUGGEST"
    tag = (
        "#suggest doc: first sort your changes. PAC (NN_glossary), such as a new name, a link, a typo or another one-line change that alters no rule, "
        "needs no approval: make it directly, with --mode edit, in a call apart from the others. With the edit commands and doc_change_list_apply, "
        "every other change becomes a suggestion by itself, except one inside a header line. A change that alters a rule is PAC there only if the user approved it. In the doc AGENTS, only suggest "
        "changes, even PAC, without --mode edit; a suggestion there needs no yes first. edit-replace-all and format-tables can't make suggestions, so they are refused without --mode edit, which is only for PAC."
        if is_suggest
        else "#edit doc: edit it directly, but use edit-replace-all only if no one else edits or comments on it."
    )
    return (
        f"{tag} Only the user changes the #edit or #suggest tag. Send several changes as one doc_change_list_apply (its --help gives the format). "
        "Reply on every thread you act on, starting with Done, Suggested (then name the suggestion IDs), Question, Deferred or Answered, and never resolve the user's threads. "
        "Before you create, trash or export a doc, change tables, links or layout, or make a change that these lines don't cover, read gdocs_tools__runbook."
        f"{'' if notified_agents(raw) is None else f' {NOTIFIED_HOW}'}"
    )


def _warn_of_unverified_revision(accepted: dict[str, Any], inline: dict[str, Any]) -> list[str]:
    """A warning if Google didn't say which version of a doc two reads gave, as it does for an account that may only comment."""
    if accepted.get("revisionId") and inline.get("revisionId"):
        return []
    warning = (
        "Google gave no revisionId, because this account can't edit the doc. If someone edited the doc during this read, "
        "applied_suggestion_ids may not fit the text."
    )
    return [warning]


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
        if resp.status_code == 404:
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

    def _request_text(self, method: str, url: str, *, operation: str, **kwargs: Any) -> str:
        resp = self._send(method, url, operation=operation, **kwargs)
        if resp.status_code == 404:
            raise ApiNotFoundError(_not_found_message(operation, resp, url, self.account))
        if resp.status_code >= 400:
            raise RuntimeError(_safe_api_error_message(operation, resp))
        return resp.text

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
        if pending_suggestions == "apply":
            raw, raw_inline = self._get_raw_doc_with_suggestions_accepted(doc_id, include_comments=False)
            warnings += _warn_of_unverified_revision(raw, raw_inline)
            applied_suggestion_ids = collect_tab_suggestion_ids(raw_inline, tab_id=effective_tab, tab_id_only=tab_id_only)
        else:
            raw = self.get_raw_doc(doc_id, include_comments=False, suggestions_view_mode="PREVIEW_WITHOUT_SUGGESTIONS")
        drop_notified_entry(raw)
        rendered = render_accepted_markdown(raw, tab_id=effective_tab, tab_id_only=tab_id_only)
        markdown = rendered.markdown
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
                "fields": "id,name,version,modifiedTime,lastModifyingUser(displayName,emailAddress,permissionId)",
                "supportsAllDrives": "true",
            },
        )
        user = data.get("lastModifyingUser") if isinstance(data.get("lastModifyingUser"), dict) else {}
        return {
            "document_id": data.get("id") or doc_id,
            "name": data.get("name"),
            "version": str(data["version"]) if data.get("version") is not None else None,
            "modified_time": data.get("modifiedTime"),
            "last_modifying_user": {
                "display_name": user.get("displayName"),
                "email": user.get("emailAddress"),
                "permission_id": user.get("permissionId"),
            },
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
        since_modified_time: str | None = None,
        include_comments: bool = False,
    ) -> dict[str, Any]:
        """Single-shot lightweight probe returning Drive version metadata and optional recent comments.

        Comments are fetched only when ``since_modified_time`` is provided or ``include_comments=True``,
        so default metadata probes stay tiny and never dump every comment into agent context.
        """
        meta = self.probe_file_version(doc_id_or_url)
        result: dict[str, Any] = {
            "output_state": "ok",
            **meta,
            "url": doc_url(str(meta["document_id"])),
        }
        if since_modified_time is not None or include_comments:
            result["comments"] = self.list_comments_since(doc_id_or_url, start_modified_time=since_modified_time)
        return result

    def list_folder(self, folder_id_or_url: str, *, page_size: int = 100) -> list[dict[str, Any]]:
        """List all non-trashed files in a Drive folder and every folder below it, newest first.

        Each file gets ``folder``, its path below the listed folder ("" at the top, ``merge/docs`` deeper).
        Folders themselves are not listed; list_folder_tree gives them too.
        """
        return self.list_folder_tree(folder_id_or_url, page_size=page_size)[0]

    def list_folder_tree(
        self, folder_id_or_url: str, *, page_size: int = 100, drive_values: bool = False, open_to_anyone: bool = False
    ) -> tuple[list[dict[str, Any]], dict[str, str]]:
        """The files as ``list_folder`` gives them, and the path of each folder below the listed one, by its ID.

        With ``drive_values``, each Google Doc has what its Drive properties hold (see doc_drive_values). With ``open_to_anyone``,
        each file says whether anyone with its link can open it: None if Drive doesn't tell this account who can.
        """
        more_fields = (",properties" if drive_values else "") + (",permissionIds" if open_to_anyone else "")
        paths = {extract_folder_id(folder_id_or_url): ""}
        level = list(paths)
        files: list[dict[str, Any]] = []
        while level:
            next_level: list[str] = []
            for start in range(0, len(level), FOLDERS_PER_LIST_QUERY):
                batch = level[start : start + FOLDERS_PER_LIST_QUERY]
                for item in self._list_folder_children(batch, page_size, more_fields):
                    parent = next((p for p in item.pop("parents", []) if p in batch), batch[0])
                    if item.get("mimeType") != GOOGLE_FOLDER_MIME_TYPE:
                        values: dict[str, Any] = (
                            {"drive_values": parse_drive_values(item).as_JSON()} if drive_values and item.get("mimeType") == GOOGLE_DOC_MIME_TYPE else {}
                        )
                        item.pop("properties", None)
                        if open_to_anyone:
                            permission_ids = item.pop("permissionIds", None)
                            values["open_to_anyone"] = None if permission_ids is None else not PERMISSION_IDS_OF_ANYONE.isdisjoint(permission_ids)
                        files.append({**item, "folder": paths[parent], **values})
                    elif item["id"] not in paths:
                        paths[item["id"]] = f"{paths[parent]}/{item['name']}".lstrip("/")
                        next_level.append(item["id"])
            level = next_level
        return sorted(files, key=lambda f: f.get("modifiedTime", ""), reverse=True), {folder: path for folder, path in paths.items() if path}

    def _list_folder_children(self, folder_ids: list[str], page_size: int, more_fields: str) -> list[dict[str, Any]]:
        """Every non-trashed file and folder directly inside any of ``folder_ids`` (paginated)."""
        parents = " or ".join(f"'{folder_id}' in parents" for folder_id in folder_ids)
        params: dict[str, Any] = {
            "q": f"({parents}) and trashed = false",
            "fields": f"nextPageToken,files(id,name,mimeType,modifiedTime,webViewLink,parents{more_fields})",
            "orderBy": "createdTime",  # an order that edits don't change, so no file moves between pages during the listing
            "pageSize": page_size,
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        children: list[dict[str, Any]] = []
        while True:
            data = self._request("GET", DRIVE_API, operation="drive.files.list", params=params)
            children.extend(data.get("files", []))
            if not data.get("nextPageToken"):
                return children
            params = {**params, "pageToken": data["nextPageToken"]}

    def resolve_doc_title(self, doc_id_or_url: str, folder_id_or_url: str | None) -> tuple[str, str | None]:
        """Return ``(doc ID or URL, title it was resolved from)``.

        A doc ID or URL passes through untouched, with no Drive call. Anything else (is_doc_title) is looked up among the titles of
        the Google Docs in ``folder_id_or_url`` (the NN folder) and the folders below it; no match or more than one is refused, so a
        read or a write never lands on a guess.
        """
        if not is_doc_title(doc_id_or_url, folder_id_or_url):
            return doc_id_or_url, None
        title = doc_id_or_url.strip()
        docs = [f for f in self.list_folder(folder_id_or_url) if f.get("mimeType") == GOOGLE_DOC_MIME_TYPE and f.get("name") == title]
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

    def _get_raw_doc_with_suggestions_accepted(self, doc_id: str, *, include_comments: bool) -> tuple[dict[str, Any], dict[str, Any]]:
        """The same version of a doc twice: with every pending suggestion accepted, and as it is, with the suggestions inline.

        Only the second can have the comments: Google refuses to give them with a preview (HTTP 400).
        """
        for _ in range(2):  # once more if someone edited the doc between the two reads
            accepted = self.get_raw_doc(doc_id, include_comments=False, suggestions_view_mode="PREVIEW_SUGGESTIONS_ACCEPTED")
            inline = self.get_raw_doc(doc_id, include_comments=include_comments)
            if accepted.get("revisionId") == inline.get("revisionId"):
                return accepted, inline
        raise RevisionConflictError(
            f"Doc {doc_id} changed twice while it was read, so its text with the suggestions accepted and its list of suggestions don't fit together. "
            "Run the same command again once. If it fails the same way, someone may be editing the doc: try once more after some minutes."
        )

    def read_doc(
        self,
        doc_id_or_url: str,
        *,
        tab_id: str | None = None,
        short_links: bool = False,
        drive_values: bool = False,
        pending_suggestions: Literal["mark", "apply"] = "mark",
    ) -> dict[str, Any]:
        """Read a Google Doc and return text, inline suggestions, links, comments, and threads.

        With ``short_links``, a link to an NN doc by its title reads as [[TITLE]], and ``links`` leaves it out. With ``drive_values``, the
        result also has the doc's owner, last full review, approval and notified agents, which Drive is asked for while Google Docs gives the text.
        With ``pending_suggestions="apply"``, the text and all that is taken from it are as if every pending suggestion were accepted, without marks, and
        ``applied_suggestion_ids`` lists those of the tab. The comments and threads are the same in both.
        """
        doc_id, effective_tab, tab_id_only = self._resolve_doc_and_tab(doc_id_or_url, tab_id)
        values: dict[str, Any] = {}

        def get_shown_and_raw() -> tuple[dict[str, Any], dict[str, Any]]:
            if pending_suggestions == "apply":
                return self._get_raw_doc_with_suggestions_accepted(doc_id, include_comments=True)
            raw = self.get_raw_doc(doc_id, include_comments=True)
            return raw, raw

        if drive_values:
            self._headers()  # renews an old sign-in once, before two threads need it
            with ThreadPoolExecutor(1) as pool:
                asked = pool.submit(self._try_drive_values, doc_id)
                shown, raw = get_shown_and_raw()
                values = shown_doc_values(raw, *asked.result())
        else:
            shown, raw = get_shown_and_raw()
        short = {"is_short_link": doc_name_linker(self, doc_id=doc_id, doc_title="").is_short_link} if short_links else {}
        out = render_document_markdown(shown, tab_id=effective_tab, tab_id_only=tab_id_only, **short)
        if shown is not raw:
            out["applied_suggestion_ids"] = collect_tab_suggestion_ids(raw, tab_id=effective_tab, tab_id_only=tab_id_only)
            out["suggestion_threads"] = raw.get("suggestions", [])
            if warnings := _warn_of_unverified_revision(shown, raw):
                out["warnings"] = warnings
        out["comments"] = comments_with_text_gone(raw)
        out["output_state"] = "ok"
        out["url"] = doc_url(str(out["document_id"]))
        if line := cold_read_line(raw):
            out["cold_read"] = line
        out["how_to_change"] = how_to_change(raw, effective_tab, tab_id_only)
        return {**out, **values}

    def get_drive_values(self, doc_id: str) -> DriveValues:
        """What Drive's file properties hold of the doc (see doc_drive_values)."""
        return parse_drive_values(self._request("GET", f"{DRIVE_API}/{doc_id}", operation="drive.files.get(properties)", params=_PROPERTIES_ONLY))

    def _try_drive_values(self, doc_id: str) -> tuple[DriveValues | None, str | None]:
        """The same, or None and why not. It is only an extra to a read, so it is asked once, and not for long."""
        try:
            resp = self._http.request("GET", f"{DRIVE_API}/{doc_id}", headers=self._headers(), params=_PROPERTIES_ONLY, timeout=DRIVE_VALUES_TIMEOUT_S)
            if resp.status_code == 200:
                return parse_drive_values(resp.json()), None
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

    def cold_read_check(self, doc_id_or_url: str, *, folder_id_or_url: str | None, with_text: bool = False) -> dict[str, Any]:
        """Say whether a doc has changed since its last cold read (see ``cold_read_check``); a doc outside the folder is exempt."""
        doc_id = extract_doc_id(doc_id_or_url)
        raw = self.get_raw_doc(doc_id, include_comments=True)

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
            "revision_id": raw.get("revisionId"),
            "fingerprint": text_fingerprint(raw, suggestions_accepted=True),
        }
        return {**result, "text": cold_read_text(raw)} if with_text else result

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
            if folder_id_or_url:
                raise ValueError("Give a folder or a doc to put the new one beside, not both.")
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
                    doc_style_req: dict[str, Any] = {
                        "documentStyle": {"documentFormat": {"documentMode": "PAGELESS"}},
                        "fields": "documentFormat",
                    }
                    if plan["tab_id"]:
                        doc_style_req["tabId"] = plan["tab_id"]
                    requests = [{"updateDocumentStyle": doc_style_req}, *plan["requests"], *requests]
                elif pageless:
                    requests = build_pageless_and_table_width_requests(None)["requests"]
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
            return self._request(
                "POST",
                DRIVE_UPLOAD_API,
                operation="drive.files.create",
                if_unconfirmed=LOOK_BEFORE_CREATING_AGAIN,
                params={
                    "uploadType": "multipart",
                    "fields": "id,name,webViewLink",
                    "supportsAllDrives": "true",
                },
                headers={"Content-Type": f"multipart/related; boundary={boundary}"},
                content=body,
            )
        return self._request(
            "POST",
            DRIVE_API,
            operation="drive.files.create",
            if_unconfirmed=LOOK_BEFORE_CREATING_AGAIN,
            params={"fields": "id,name,webViewLink", "supportsAllDrives": "true"},
            json=metadata,
        )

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
        resp = self._request(
            "POST",
            f"{DOCS_API}/{doc_id}:batchUpdate",
            operation="docs.documents.batchUpdate",
            json=payload,
        )
        comment_state = resp.get("commentUpdateState")
        if comment_state == "ALL_FAILED_UNKNOWN_REASON":
            raise WriteUnconfirmedError(
                f"Google didn't save the comments or suggestions in a write to {doc_id} (commentUpdateState={comment_state}), "
                "but the rest of that write may have landed",
                READ_BEFORE_RETRY,
            )
        resp_wc = resp.get("writeControl")
        rev_id = resp_wc.get("requiredRevisionId") if isinstance(resp_wc, dict) else None
        return WriteResult(
            document_id=doc_id,
            url=doc_url(doc_id),
            write_mode=write_mode,
            revision_id=rev_id,
            comment_update_state=comment_state,
            replies=resp.get("replies", []),
        )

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
        doc_id, effective_tab, tab_id_only = self._resolve_doc_and_tab(doc_id_or_url, tab_id)
        raw = self.get_raw_doc(doc_id, include_comments=False)
        how = how_to_change(raw, effective_tab, tab_id_only)
        requested = write_mode
        write_mode, mode_reason = _pick_write_mode(raw, write_mode, effective_tab, tab_id_only)
        target = find_text_range(
            raw,
            find,
            occurrence=occurrence,
            tab_id=effective_tab,
            tab_id_only=tab_id_only,
            skip_suggested_insertions=(write_mode == "EDIT"),
        )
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
            )
        result = self.batch_update(doc_id, {"requests": requests, "writeControl": {"writeMode": write_mode, "requiredRevisionId": raw.get("revisionId")}})
        return result.model_copy(
            update={
                "how_to_change": how,
                "is_agent_settled": is_calling_agent_settled(raw),
                "mode_reason": mode_reason,
                "cold_read": cold_read_line(raw),
                "warnings": warnings,
            }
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
        doc_id, effective_tab, tab_id_only = self._resolve_doc_and_tab(doc_id_or_url, tab_id)
        raw = self.get_raw_doc(doc_id, include_comments=False)
        how = how_to_change(raw, effective_tab, tab_id_only)
        requested = write_mode
        write_mode, mode_reason = _pick_write_mode(raw, write_mode, effective_tab, tab_id_only)
        anchor = find_text_range(
            raw,
            after,
            occurrence=occurrence,
            tab_id=effective_tab,
            tab_id_only=tab_id_only,
            skip_suggested_insertions=(write_mode == "EDIT"),
        )
        place = paragraph_at(raw, anchor.end_index, tab_id=effective_tab, tab_id_only=tab_id_only)
        at_start = place.at_start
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
            )
        result = self.batch_update(doc_id, payload)
        return result.model_copy(
            update={
                "how_to_change": how,
                "is_agent_settled": is_calling_agent_settled(raw),
                "mode_reason": mode_reason,
                "cold_read": cold_read_line(raw),
                "warnings": warnings,
            }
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
        link_names: bool,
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
            beside = text_around(body, index, index)
            return names.at(beside) if link_names else names.only_font_at(beside)

        find_names = find_names_at(end_idx)
        at_item_above, text = split_append(raw, settled, write_mode=write_mode, find_names_at=find_names_at, tab_id=effective_tab, tab_id_only=tab_id_only)
        new = parse_new_text(text, place, at_start=at_start)
        in_headings = heading_lines_after_write(
            new.plain, list_lines=new.list_lines | new.numbers.lines, headings=new.headings, place=place, last_line_ends_paragraph=True
        )
        names_found = find_names(new.plain, new.links, in_headings)
        base_pinned = bool(
            at_item_above or new.links or names_found or trailing_link or new.marked_lines or ((ends_in_list_item or place.in_heading) and "\n" in new.plain)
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
        link_names: bool = True,
    ) -> WriteResult:
        """Append text to the end of a doc/tab (supports inline ``[label](https://...)`` links); ``link_names`` also links the names of NN docs."""
        doc_id, effective_tab, tab_id_only = self._resolve_doc_and_tab(doc_id_or_url, tab_id)
        requested = write_mode
        number_warnings: list[str] = []
        names: DocNameLinker | None = None  # kept for the retries, so that they load the titles once

        def read_and_plan() -> tuple[dict[str, Any], WriteMode, str | None, dict[str, Any]]:
            nonlocal names, number_warnings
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
                link_names=link_names,
            )
            if requested == "AUTO" and raw.get("revisionId"):  # the tag that chose the mode must still be there when the write lands
                payload.setdefault("writeControl", {})["requiredRevisionId"] = raw["revisionId"]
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
        return result.model_copy(
            update={
                "how_to_change": how_to_change(raw, effective_tab, tab_id_only),
                "is_agent_settled": is_calling_agent_settled(raw),
                "mode_reason": mode_reason,
                "cold_read": cold_read_line(raw),
                "warnings": [*(names.warnings if names else []), *number_warnings],
            }
        )

    def export_html(self, doc_id: str) -> str:
        """Drive's HTML export of a doc: all its tabs with their links, without pending suggestions."""
        return self._request_text("GET", f"{DRIVE_API}/{doc_id}/export", operation="drive.files.export", params={"mimeType": "text/html"})

    def list_revisions(self, doc_id: str) -> list[dict[str, Any]]:
        """Drive's history of a doc: each revision's id, modifiedTime and lastModifyingUser.

        Drive merges revisions of Google Docs, so one account's edit can sit in a revision credited to another.
        """
        revisions: list[dict[str, Any]] = []
        params: dict[str, Any] = {
            "fields": "nextPageToken,revisions(id,modifiedTime,lastModifyingUser(displayName,emailAddress,permissionId,me))",
            "pageSize": 200,
        }
        while True:
            data = self._request("GET", f"{DRIVE_API}/{doc_id}/revisions", params=params, operation=f"Drive revisions.list on {doc_id}")
            revisions.extend(data.get("revisions") or [])
            if not data.get("nextPageToken"):
                return revisions
            params = {**params, "pageToken": data["nextPageToken"]}

    def _verify_sole_editor(self, doc_id: str, *, action: str = "body overwrite") -> None:
        """Extra check: refuse if Drive ``revisions.list`` names another account on ``doc_id``.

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
                f"({', '.join(other_editors)}) rather than solely by {caller_email}."
                + (" Use Suggested Edits or targeted edits instead." if action == "body overwrite" else "")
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
        meta = self._request(
            "GET",
            f"{DRIVE_API}/{doc_id}",
            operation="drive.files.get(rename check)",
            params={"fields": "id,name,trashed,capabilities(canRename)", "supportsAllDrives": "true"},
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
            with _titles_change():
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
        if approved_by_user is not None and junk is not None:
            raise ValueError("Pass junk or approved_by_user, not both.")
        if (approved_by_user is None and junk is None) != (expect_title is None):
            raise ValueError("expect_title goes with junk or approved_by_user: pass it with one of them, and neither of them without it.")
        if approved_by_user is not None and not approved_by_user.strip():
            raise ValueError("approved_by_user must quote the user's approval; it is empty.")
        if junk is not None and not junk.strip():
            raise ValueError("junk must say why nobody needs the doc any more; it is empty.")
        doc_id = extract_doc_id(doc_id_or_url)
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
        if self._is_in_folder(meta.get("parents") or [], extract_folder_id(folder)) and not str(name or "").startswith(NN_FOLDER_TRASHABLE_TITLE_PREFIXES):
            raise SoleEditorRefusedError(
                f"Refusing trash on {doc_id} ({name!r}): it is in the NN folder and its title does not start with "
                + " or ".join(repr(p) for p in NN_FOLDER_TRASHABLE_TITLE_PREFIXES)
                + ". If nobody needs it any more, and what is still useful in it is where it belongs, pass --junk REASON --expect-title "
                + f"{shlex.quote(str(name))} (MCP: junk and expect_title)."
            )
        result = self._trash_result(doc_id, meta, dry_run=dry_run)
        if meta.get("trashed"):
            # A repeat run (or a retry after a timeout): already done, so write nothing.
            return {**result, "output_state": "trashed", "changed": False}
        if (meta.get("capabilities") or {}).get("canTrash") is not True:
            raise SoleEditorRefusedError(f"Refusing trash on {doc_id} ({name!r}): Drive says the calling account cannot trash it.")
        self._verify_sole_editor(doc_id, action="trash")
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
        with _titles_change():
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
                "Without --junk and --expect-title (MCP: junk and expect_title), trash takes a doc that only this account has edited."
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
            )
        result = self.batch_update(doc_id, payload)
        return result.model_copy(update={"how_to_change": how, "cold_read": cold_read_line(raw), "warnings": warnings})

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
                raise SuggestionAcceptRefusedError(f"Refusing: {sid} was made by {who}, not an agent account; only its author or the user settles it.")
        body = _tab_body(raw, None, False)
        in_text = [sid for sid in sids if not suggestion_is_header_only(raw, body, sid)]
        mode, reason = resolve_write_mode(raw, "auto", None, False)
        if mode == "SUGGEST":
            if in_text:
                raise SuggestionAcceptRefusedError(
                    f"Refusing to accept suggestions on {doc_id}: its header carries #suggest, so only the user accepts changes outside the header "
                    f"({', '.join(in_text)})."
                )
            if not may_accept_in_header(body, sids):
                raise SuggestionAcceptRefusedError(
                    f"Refusing to accept suggestions on {doc_id}: together they would change its #suggest tag or its header lines, which only the user does."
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
        return result.model_copy(update={"mode_reason": reason, "cold_read": cold_read_line(raw)})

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
        doc_id, effective_tab, tab_id_only = self._resolve_doc_and_tab(doc_id_or_url, tab_id)
        raw = self.get_raw_doc(doc_id, include_comments=False)
        how = how_to_change(raw, effective_tab, tab_id_only)
        requested = write_mode
        write_mode, mode_reason = _pick_write_mode(raw, write_mode, effective_tab, tab_id_only)
        target = find_text_range(
            raw,
            text,
            occurrence=occurrence,
            tab_id=effective_tab,
            tab_id_only=tab_id_only,
            skip_suggested_insertions=True,  # never link text that is still only suggested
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
        return result.model_copy(
            update={
                "how_to_change": how,
                "is_agent_settled": is_calling_agent_settled(raw),
                "mode_reason": mode_reason,
                "cold_read": cold_read_line(raw),
            }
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
        raw = self.get_raw_doc(doc_id, include_comments=False)
        how = how_to_change(raw, effective_tab, tab_id_only)
        anchor = find_text_range(raw, quote, occurrence=occurrence, tab_id=effective_tab, tab_id_only=tab_id_only)
        payload = build_insert_comment_requests(
            anchor,
            text,
            required_revision_id=raw.get("revisionId"),
        )
        return self.batch_update(doc_id, payload).model_copy(update={"how_to_change": how, "is_agent_settled": is_calling_agent_settled(raw)})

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
        Refuses (``ReplyRefusedError``) a reply in a person's thread that lacks what ``what_reply_lacks`` asks for.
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
        lacks = what_reply_lacks(text)
        if lacks and is_thread_of_a_person(self.get_raw_doc(doc_id_or_url, include_comments=True), str(comment_id or suggestion_id), warnings):
            raise ReplyRefusedError(lacks)
        result = self.batch_update(doc_id_or_url, payload)
        return result.model_copy(update={"warnings": [*result.warnings, *warnings]}) if warnings else result

    def format_tables(
        self,
        doc_id_or_url: str,
        *,
        tab_id: str | None = None,
        max_width_pt: float | None = None,
        min_col_pt: float = DEFAULT_MIN_COL_PT,
        expected_revision_id: str | None = None,
        pageless: bool = True,
        write_mode: DirectWriteMode = "AUTO",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Resize the columns of all top-level tables in one tab (default: first tab) so they need the fewest lines.

        No table is wider than ``max_width_pt``, and one that needs less stays narrower. The default is
        DEFAULT_MAX_TABLE_WIDTH_PT, or up to WIDE_MAX_TABLE_WIDTH_PT for a table that would otherwise split words;
        on a paged doc with ``pageless=False`` it is the page width minus margins. Tables sharing the same
        header row get identical widths.
        Empty columns, jagged rows, and nested tables produce warnings and are never deleted.
        Skips writing when Pageless mode and all column widths already match. A change to a #suggest doc is refused
        (``SuggestTagRefusedError``) unless write_mode is EDIT, for a change that is PAC; so is its dry run.
        """
        if max_width_pt is not None:
            _validate_positive_pt("max_width_pt", max_width_pt)
        _validate_positive_pt("min_col_pt", min_col_pt)

        doc_id, effective_tab, tab_id_only = self._resolve_doc_and_tab(doc_id_or_url, tab_id)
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
            max_width_pt=max_width_pt,
            min_col_pt=min_col_pt,
            pageless=pageless,
        )
        requests: list[dict[str, Any]] = []
        current_mode = ((doc_tab.get("documentStyle") or {}).get("documentFormat") or {}).get("documentMode")
        if pageless and current_mode != "PAGELESS":
            doc_style_req: dict[str, Any] = {
                "documentStyle": {"documentFormat": {"documentMode": "PAGELESS"}},
                "fields": "documentFormat",
            }
            if plan["tab_id"]:
                doc_style_req["tabId"] = plan["tab_id"]
            requests.append({"updateDocumentStyle": doc_style_req})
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


_SUGGESTION_ID_RE = re.compile(r"\bsuggest\.\w")
_TRACKED_WORK_RE = re.compile(r"https?://|\[\[[^\[\]\n]+\]\]|#\d|\bagent_tasks__list\b")


def what_reply_lacks(text: str) -> str | None:
    """Return why a reply to the user can't be posted as it is: a Suggested without a suggestion's ID, or a Deferred without a link."""
    if re.match(r"\s*Suggested\b", text) and not _SUGGESTION_ID_RE.search(text):
        return (
            "The reply starts with Suggested but names no suggestion, so nobody can tell when the user has accepted it and the thread is settled. "
            "Add the ID of each suggestion you made for this thread, such as suggest.abc123, and send the reply again. "
            "doc_change_list_apply gives them as suggestion_ids with each change it has made, and nn-gdocs read DOC lists them under suggestions. If you changed the text directly, start with Done instead."
        )
    if re.match(r"\s*Deferred\b", text) and not _TRACKED_WORK_RE.search(text):
        return (
            "The reply starts with Deferred but doesn't say where the work is tracked, so it can be forgotten. Add a link to its row in "
            "agent_tasks__list or to its GitHub issue (create it first if there is none), and send the reply again."
        )
    return None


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
            ("resolve comment thread", "Reply without resolve and leave the thread open")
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
    """Return a read_doc result with threads_awaiting_agent placed just before its text.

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

    added: dict[str, Any] = {"threads_awaiting_agent": threads_awaiting_agent(result, is_agent)}
    if warning:
        added["threads_awaiting_agent_warning"] = warning
    before_text = {k: result[k] for k in ("output_state", "document_id", "title", "revision_id", "tab_id", "tabs", "url", "cold_read") if k in result}
    return {**before_text, **added, **{k: v for k, v in result.items() if k not in before_text}}


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
