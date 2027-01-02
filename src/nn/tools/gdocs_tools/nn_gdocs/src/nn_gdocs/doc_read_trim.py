"""Trim a read_doc result to what the caller asked for, so MCP reads don't flood agent context.

A full read_doc result repeats a lot: every comment and suggestion thread,
closed ones included, plus a links list whose URLs are already inline in the
text. Measured on NN Glossary, a 20 KB doc came back as a 151 KB result. An
agent pays for that on every later turn of its session, because the result
stays in context.

trim_doc_read keeps the text and always adds counts (open comments, open
suggestion threads, inline suggestion ranges), so a caller can see that there
is something to read and ask for it. It also keeps threads_awaiting_agent, the
open threads a person wrote in last, so no agent misses a person's reply. It can also narrow the text to one
section, an outline of the headings, or the last N characters.
"""

from __future__ import annotations

import html
import re
import sys
from collections.abc import Callable, Sequence
from typing import Any

from nn_gdocs.doc_paragraph_marks__common import fence_after
from nn_gdocs.doc_text_index import short_links_as_words
from nn_gdocs.nn_gdocs_errors import TargetNotFoundError
from nn_gdocs.parse_new_text__common import parse_inline_links
from nn_gdocs.suggestion_answers__common import post_time

MAX_ON_CHARS = 200  # A comment can be anchored on a whole table; this is enough to find the place.

DRIVE_VALUE_KEYS = ("owner", "owner_from", "last_full_review", "user_approval", "notified_agents", "drive_values_error")
_THREAD_KEYS = ("comments", "suggestion_threads")

HEADING = re.compile(r"^(?P<marks>#{1,6})\s+(?P<title>.*\S)\s*$")
_TABLE_ROW = re.compile(r"^\|.*\|$", re.MULTILINE)
_LINE_BELOW_FIRST_ROW = re.compile(r"\|( --- \|)+")


def threads_awaiting_agent(result: dict[str, Any], is_agent: Callable[[dict[str, Any]], bool]) -> list[dict[str, str]]:
    """List every open comment and suggestion thread whose last message is from a person, not an agent.

    A person's suggestion that nobody has answered counts too; its last_message is empty, because a
    suggestion's first post has no text. A comment that a pending or accepted suggestion answers is left out: its
    answered_by says so (suggestion_answers__common). "on" is the commented text or the suggested change.
    """
    waiting: list[dict[str, str]] = []
    for kind, key, id_key, on_key in (
        ("comment", "comments", "commentId", "plainTextQuote"),
        ("suggestion", "suggestion_threads", "suggestionId", "summaryText"),
    ):
        for thread in result.get(key) or []:
            if not _is_open(thread) or (thread.get("answered_by") or {}).get("state") in ("pending", "accepted"):
                continue
            last = (thread.get("replies") or [thread.get("headPost") or {}])[-1]
            author = last.get("author") or {}
            if is_agent(author):
                continue
            on = " ".join(html.unescape(thread.get(on_key) or "").split())
            waiting.append(
                {
                    "kind": kind,
                    "id": thread.get(id_key) or "",
                    "on": on if len(on) <= MAX_ON_CHARS else on[:MAX_ON_CHARS] + "...",
                    "last_message": last.get("content") or "",
                    "author": author.get("displayName") or "",
                    "time": post_time(thread, last) if kind == "comment" and last.get("createTime") else last.get("createTime") or "",
                }
            )
    return waiting


def drop_closed_threads(result: dict[str, Any], *, include_closed: bool = False) -> dict[str, Any]:
    """Return a full read_doc result with only its open threads, and closed_threads_left_out just before its text."""
    kept = {k: [t for t in v if include_closed or _is_open(t)] if k in _THREAD_KEYS else v for k, v in result.items()}
    left_out = _count_closed(result) - _count_closed(kept)
    ordered: dict[str, Any] = {}
    for key, value in kept.items():
        if key == "text":
            ordered["closed_threads_left_out"] = left_out
        ordered[key] = value
    return ordered


def trim_doc_read(
    result: dict[str, Any],
    *,
    include_comments: bool = False,
    include_suggestions: bool = False,
    include_links: bool = False,
    include_closed: bool = False,
    section: str | None = None,
    outline_only: bool = False,
    tail_chars: int | None = None,
) -> dict[str, Any]:
    """Return a copy of a read_doc result holding only what was asked for, plus counts.

    Comments and suggestion threads, when included, are the open ones only, unless include_closed is set.
    closed_threads_left_out counts the doc's closed threads that the returned dict doesn't hold.
    threads_awaiting_agent always covers the whole doc, however the text is narrowed.
    section, outline_only and tail_chars are mutually exclusive; section matches
    the first heading whose title contains it (ignoring case) and returns that
    heading through the line before the next heading of the same or a higher
    level.
    """
    if sum(bool(x) for x in (section is not None, outline_only, tail_chars is not None)) > 1:
        raise ValueError("Use at most one of section, outline_only and tail_chars.")
    if tail_chars is not None and tail_chars <= 0:
        raise ValueError("tail_chars must be positive.")

    open_comments = [c for c in result.get("comments", []) if _is_open(c)]
    open_threads = [t for t in result.get("suggestion_threads", []) if _is_open(t)]
    inline = result.get("suggestions", [])
    trimmed: dict[str, Any] = {
        "output_state": str(result.get("output_state") or "ok"),
        **{
            key: result[key]
            for key in (
                "document_id",
                "title",
                "revision_id",
                "tab_id",
                "tabs",
                "url",
                "text_from",
                "cold_read",
                "pending_suggestions_note",
                "applied_suggestion_ids",
                "warnings",
                *DRIVE_VALUE_KEYS,
            )
            if key in result
        },
    }
    trimmed["counts"] = {
        "open_comments": len(open_comments),
        "open_suggestion_threads": len(open_threads),
        "inline_suggestion_ranges": len(inline),
    }
    trimmed.update({key: result[key] for key in ("threads_awaiting_agent", "threads_awaiting_agent_warning") if key in result})

    text = result.get("text", "")
    if section is not None:
        trimmed["section"] = section
        trimmed["text"] = extract_section(text, section, result.get("code_blocks") or ())
    elif outline_only:
        trimmed["outline"] = [line for line, is_heading in _lines_with_headings(text, result.get("code_blocks") or ()) if is_heading]
    elif tail_chars is not None:
        trimmed["text"] = text[-tail_chars:]
        trimmed["text_truncated_from"] = len(text) if len(text) > tail_chars else None
    else:
        trimmed["text"] = text
        if result.get("code_blocks"):  # their positions fit only the full text
            trimmed["code_blocks"] = result["code_blocks"]

    if include_comments:
        trimmed["comments"] = [_without_html(c) for c in (result.get("comments", []) if include_closed else open_comments)]
    if include_suggestions:
        threads = result.get("suggestion_threads", []) if include_closed else open_threads
        if section is not None or tail_chars is not None:
            # A narrowed read returns only the suggestions shown in its text, and the threads for them.
            window = trimmed.get("text", "")
            # Rendering drops a run's trailing newline from inside the [+SUGGESTED_INS:...] marker, so match without it.
            inline = [s for s in inline if (s.get("text") or "").rstrip("\n") and s["text"].rstrip("\n") in window]
            ids = {i for s in inline for i in s.get("ids", [])}
            threads = [t for t in threads if t.get("suggestionId") in ids]
            trimmed["suggestions_note"] = "only the suggestions in the returned text; counts cover the whole doc"
        trimmed["suggestions"] = inline
        trimmed["suggestion_threads"] = [_without_html(t) for t in threads]
    if include_links:
        trimmed["links"] = result.get("links", [])
    trimmed["closed_threads_left_out"] = _count_closed(result) - _count_closed(trimmed)
    return trimmed


def extract_section(text: str, section: str, code_blocks: Sequence[Sequence[int]] = ()) -> str:
    """Return the first section whose heading contains `section`; raise ValueError naming the headings if none does."""
    return "\n".join(line for line, _ in _section_of(_lines_with_headings(text, code_blocks), section)).strip()


def lines_with_words(text: str, words: Sequence[str], *, section: str | None = None, code_blocks: Sequence[Sequence[int]] = ()) -> tuple[list[str], list[str]]:
    """Find the lines of a read's text that hold one of ``words`` in any letter case.

    Returns those lines, and the lines to show: the same, each section's below its heading and a table's below its first row.

    ``words`` also match when only the [[ and ]] around the names of docs keep them from it.
    """
    # A row's cells can hold line breaks of the kind that splitlines counts; one space for each keeps code_blocks right.
    marked = _lines_with_headings(_TABLE_ROW.sub(lambda row: " ".join(row[0].splitlines()), text), code_blocks)
    if section is not None:
        marked = _section_of(marked, section)
    wanted = [w.casefold() for w in words]
    wanted_without_brackets = [short_links_as_words(w) for w in wanted]
    found: list[int] = []
    shown: set[int] = set()
    heading_at: int | None = None
    first_row_at: int | None = None
    for at, (line, is_heading) in enumerate(marked):
        if is_heading:
            heading_at = at
        if not _TABLE_ROW.fullmatch(line):
            first_row_at = None
        elif _LINE_BELOW_FIRST_ROW.fullmatch(line):
            continue
        elif first_row_at is None:
            first_row_at = at
        folded = line.casefold()
        without_brackets = short_links_as_words(folded)
        if any(w in folded for w in wanted) or any(w in without_brackets for w in wanted_without_brackets):
            found.append(at)
            shown |= {i for i in (heading_at, first_row_at, at) if i is not None}
    return [marked[at][0] for at in found], [marked[at][0] for at in sorted(shown)]


def _section_of(marked: list[tuple[str, bool]], section: str) -> list[tuple[str, bool]]:
    """The lines of the first section whose heading contains `section`, as _lines_with_headings gives them.

    Links count as their words, so that the same heading is found whether the text has their addresses or not.
    """
    if not section.strip():
        raise ValueError("section must be non-empty.")
    wanted = _links_as_words(section).strip().lower()
    for start, (line, is_heading) in enumerate(marked):
        heading = HEADING.match(line) if is_heading else None
        if heading and wanted in _links_as_words(heading.group("title")).lower():
            level = len(heading.group("marks"))
            end = len(marked)
            for later in range(start + 1, len(marked)):
                later_line, later_is_heading = marked[later]
                if later_is_heading and len(HEADING.match(later_line).group("marks")) <= level:
                    end = later
                    break
            return marked[start:end]
    titles = [HEADING.match(line).group("title") for line, is_heading in marked if is_heading]
    raise TargetNotFoundError(f"No heading contains {section!r}. Headings: {titles}")


def _links_as_words(text: str) -> str:
    return short_links_as_words(parse_inline_links(text)[0])


def _lines_with_headings(text: str, code_blocks: Sequence[Sequence[int]]) -> list[tuple[str, bool]]:
    """Pair each line with whether it is a heading; a "# comment" in a ``` or ~~~ fence, or in one of ``code_blocks``, is not."""
    marked: list[tuple[str, bool]] = []
    fence: str | None = None
    offset = 0
    for whole_line in text.splitlines(keepends=True):
        [line] = whole_line.splitlines()
        in_code_block = any(start <= offset < end for start, end in code_blocks)
        offset += len(whole_line)
        if in_code_block:
            marked.append((line, False))
            continue
        was_open, fence = fence, fence_after(line, fence)
        marked.append((line, was_open is None and fence is None and bool(HEADING.match(line))))
    return marked


def _without_html(thread: dict[str, Any]) -> dict[str, Any]:
    """Drop the *Html copies of each post's text; the plain text is kept and the HTML only repeats it with styling."""

    def strip(node: Any) -> Any:
        if isinstance(node, dict):
            return {k: strip(v) for k, v in node.items() if not k.endswith("Html")}
        if isinstance(node, list):
            return [strip(v) for v in node]
        return node

    return strip(thread)


def _is_open(thread: dict[str, Any]) -> bool:
    # The Docs API gives a comment thread the status OPEN or RESOLVED, and a suggestion thread OPEN, ACCEPTED or REJECTED.
    return thread.get("status", "OPEN") == "OPEN"


def _count_closed(result: dict[str, Any]) -> int:
    return sum(not _is_open(thread) for key in _THREAD_KEYS for thread in result.get(key) or [])


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
