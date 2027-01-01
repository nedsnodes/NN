"""Say whether a doc has changed since its last cold read, from the record NN's cold-read tool writes on ned-box.

This is the one place that counts the changed words and lists the exempt docs. The check_cold_read command, the line that
reads and edits show, and NN's Stop hook (through the command) all use it, so they can't disagree.

A record is ~/.local/state/nn-agents/cold_reads/DOC_ID.json, with at least "read_at" and "text": the doc's text at the last
read of the whole doc, in the form cold_read_text returns. "text_at_changed_paragraphs_cold_read" is its text at the last
read of only the changed paragraphs since then, if there was one. A machine without that folder keeps no records, so there the
answer is "unknown", never "never".
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from nn_gdocs.doc_body_elements__common import _flatten_tabs
from nn_gdocs.doc_header_edit import is_below_paragraphs_only
from nn_gdocs.doc_header_lines__common import _accepted_lines, _extract_header_elements, _first_horizontal_rule_index, find_header_lines
from nn_gdocs.doc_text_index import _build_char_index_map_with_links
from nn_gdocs.pages_kept_elsewhere import with_text_of_file

RECORDS_FOLDER = Path.home() / ".local" / "state" / "nn-agents" / "cold_reads"
MAX_WORDS_CHANGED = 100  # with more since the last read of the whole doc, it is read as a whole again
MAX_WORDS_UNREAD = 10  # with more that no read has covered, the changed paragraphs get a read of their own
# The doc kinds that need no cold read (prose_review__AA, step 2), by the last part of the title, and the header tags that exempt a doc:
# docs_system__AA says a #placeholder doc needs no cold read yet.
_EXEMPT_TITLE_RE = re.compile(r"__(?:candidate|cold_read)\s*$")
_EXEMPT_TAG_RE = re.compile(r"(?<![\w-])#(?:placeholder|writers_own_notes)(?![\w-])")
# Jobs read changed contracts and send the owner the findings, so no agent is reminded to (prose_review__AA, step 2).
_CONTRACT_TITLE_RE = re.compile(r"__contract\s*$")
# The header line with which a doc says how often it is cold-read. So far, only "never" counts.
_FREQUENCY_LINE_RE = re.compile(r"cold_read_frequency:(.*)", re.IGNORECASE | re.DOTALL)
_WHEN = "When you've finished editing, and before you ask the user to read it,"
_READ_WHOLE_DOC = f"{_WHEN} cold-read it once with the cold-read skill."
_READ_CHANGES = f"{_WHEN} run once: uv run --project ~/NN python -m nn.pinfo.prose_review.changed_paragraphs_cold_read --doc"


def _tab_bodies(raw: dict[str, Any]) -> list[list[dict[str, Any]]]:
    tabs = [t["documentTab"] for t in _flatten_tabs(raw.get("tabs") or [])] or [raw]
    return [tab.get("body", {}).get("content", []) for tab in tabs]


def _split_header(body: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return the header, with any title above it, and the text below.

    The header runs down to the horizontal rule that closes it, so it may hold metadata lines that agents can't edit
    directly on a #suggest doc, such as "Builds:". Without such a rule near the top, or with a heading or a table above it,
    the header ends at the last line find_header_lines finds, also when a pending suggestion splits one.
    """
    lines = [el for _, elements in find_header_lines(body) for el in elements]
    if not lines or not is_below_paragraphs_only(body, lines[0]):
        return [], body
    end = next(i for i, el in enumerate(body) if el is lines[-1]) + 1
    if _extract_header_elements(body):
        end = max(end, (_first_horizontal_rule_index(body) or 0) + 1)
    return body[:end], body[end:]


def cold_read_text(raw: dict[str, Any], *, suggestions_accepted: bool = True) -> str:
    """The text a cold read covers: every tab as it would read with all suggestions accepted, without the header or a title above it.

    With suggestions_accepted False, as it would read with all of them rejected.
    """
    raw = with_text_of_file(raw)
    view = {"skip_suggested_deletions": suggestions_accepted, "skip_suggested_insertions": not suggestions_accepted}
    return "\n".join(_build_char_index_map_with_links(_split_header(body)[1], **view)[0] for body in _tab_bodies(raw))


def first_tab_header_text(raw: dict[str, Any]) -> str:
    """The first tab's header, with any title above it, without what is only a pending suggestion."""
    header = _split_header(_tab_bodies(raw)[0])[0]
    return _build_char_index_map_with_links(header, skip_suggested_deletions=False, skip_suggested_insertions=True)[0]


def _cold_read_frequencies(raw: dict[str, Any]) -> list[str]:
    """What the first tab's header gives as cold_read_frequency, in accepted text only: normally nothing or one value."""
    body = _tab_bodies(raw)[0]
    header = _split_header(body)[0]
    # Without a horizontal rule, a title or other text can stand above the header lines.
    lines = [text for text, _ in (_accepted_lines(header) if _extract_header_elements(body) else find_header_lines(body)) if text] if header else []
    return [found[1].strip() for line in lines if (found := _FREQUENCY_LINE_RE.match(line))]


def count_words_changed(old: str, new: str, *, limit: int) -> int:
    """Count the words added, removed or replaced, up to limit + 1, which means "more than limit".

    Replacing 5 words with 5 others counts as 5, and line breaks count for nothing. This is the word edit distance: for each
    count of changes it keeps, per diagonal (words into old minus words into new), how far into old that many can reach.
    Its cost grows with the limit rather than with the square of the doc's length.
    """
    a, b = old.split(), new.split()

    def slide(i: int, diagonal: int) -> int:
        while i < len(a) and i - diagonal < len(b) and a[i] == b[i - diagonal]:
            i += 1
        return i

    reach = {0: slide(0, 0)}
    for changes in range(limit + 1):
        if reach.get(len(a) - len(b)) == len(a):
            return changes
        further: dict[int, int] = {}
        for diagonal in range(-changes - 1, changes + 2):
            starts = [reach[d] + step for d, step in ((diagonal, 1), (diagonal - 1, 1), (diagonal + 1, 0)) if d in reach]
            i = min(max(starts, default=-1), len(a), len(b) + diagonal)
            if i >= max(0, diagonal):
                further[diagonal] = slide(i, diagonal)
        reach = further
    return limit + 1


def _is_exempt(raw: dict[str, Any]) -> bool:
    if _EXEMPT_TITLE_RE.search(str(raw.get("title") or "")):
        return True
    # Accepted text only: a suggested tag doesn't count until the user accepts it.
    return bool(_EXEMPT_TAG_RE.search(first_tab_header_text(raw))) or "never" in _cold_read_frequencies(raw)


def check_cold_read(raw: dict[str, Any], *, in_nn_folder: Callable[[], bool | None], records: Path | None = None) -> dict[str, Any]:
    """Compare a documents.get result with the doc's record; return output_state, words_changed, words_unread, read_at, line and reasons.

    output_state is "changed" (words_changed, since the last read of the whole doc, is over MAX_WORDS_CHANGED), "changed_a_little"
    (words_unread, since that read or the last one of the changed paragraphs, whichever is fewer, is over MAX_WORDS_UNREAD), "current", "never", "exempt" or "unknown". in_nn_folder is
    called only when the answer would be "changed", "changed_a_little" or "never"; None means it can't tell. Each count stops at 1 over
    its limit. line is the sentence to show an agent, or None, as for a changed contract. reasons also
    names a cold_read_frequency that doesn't count.
    """
    raw = with_text_of_file(raw)  # for the header, too
    records = records or RECORDS_FOLDER
    not_counted = [
        f"the header line cold_read_frequency: {' '.join(value.split()) or '(no value)'} counts for nothing: only never counts"
        for value in _cold_read_frequencies(raw)
        if value != "never"
    ]

    words = unread = read_at = None

    def answer(state: str, *, line: str | None = None, reason: str | None = None) -> dict[str, Any]:
        reasons = ([reason] if reason else []) + not_counted
        return {"output_state": state, "words_changed": words, "words_unread": unread, "read_at": read_at, "line": line, "reasons": reasons}

    if _is_exempt(raw):
        return answer("exempt", reason="this kind of doc needs no cold read")
    if not records.is_dir():
        return answer("unknown", reason=f"this machine keeps no cold-read records ({records} doesn't exist)")
    path = records / f"{raw['documentId']}.json"
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        at, old = record["read_at"], record["text"]
        text_at_changed_paragraphs_cold_read = record.get("text_at_changed_paragraphs_cold_read", old)
        if not at or not all(isinstance(value, str) for value in (at, old, text_at_changed_paragraphs_cold_read)):
            raise ValueError("read_at, text and text_at_changed_paragraphs_cold_read, if it is there, must be strings")
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return answer(
            "unknown",
            reason=f"the cold-read record {path} can't be used ({type(exc).__name__}: {exc}), so it can't tell whether the doc needs a cold read. That alone is no reason to run one or to repair the record",
        )
    else:
        new, read_at = cold_read_text(raw), at
        words = count_words_changed(old, new, limit=MAX_WORDS_CHANGED)
        unread = min(words, count_words_changed(text_at_changed_paragraphs_cold_read, new, limit=MAX_WORDS_UNREAD))
        if words <= MAX_WORDS_CHANGED and unread <= MAX_WORDS_UNREAD:
            return answer("current")
    inside = in_nn_folder()
    if not inside:
        why = "it can't tell whether the doc is in the NN folder (is NN_GDOCS_DEFAULT_FOLDER set?)" if inside is None else "the doc is outside the NN folder"
        return answer("unknown" if inside is None else "exempt", reason=why)
    if words is None:
        return answer("never", line=f"No cold read on record. {_READ_WHOLE_DOC}")
    if words > MAX_WORDS_CHANGED:
        state, line = "changed", f"Changed since its last cold read. {_READ_WHOLE_DOC}"
    else:
        state, line = "changed_a_little", f"Changed a little since anyone read it. {_READ_CHANGES} {raw['documentId']}"
    return answer(state, line=None if _CONTRACT_TITLE_RE.search(str(raw.get("title") or "")) else line)


def cold_read_line(raw: dict[str, Any]) -> str | None:
    """The line a read or an edit shows, or None. It never fails the call it is added to.

    To add no Drive calls to every read, a doc counts as NN's here if it has an NN header.
    """
    try:
        line: str | None = check_cold_read(raw, in_nn_folder=lambda: bool(_split_header(_tab_bodies(raw)[0])[0]))["line"]
    except Exception as exc:  # noqa: BLE001 - this is only a reminder
        sys.stderr.write(f"nn-gdocs: warning: couldn't check the doc's cold read: {type(exc).__name__}: {' '.join(str(exc).split())}\n")
        return None
    return line


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs check_cold_read --help\n")
    sys.exit(2)
