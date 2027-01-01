"""Compare the text of a page's Google Doc with its file, and bring the file's changes into the draft that nn-gdocs doc_draft_save makes of the doc.

The doc's text is its export in the form of the files in ~/NN-pages, so both sides come from the same program. A draft has another form of links, marks and
list items, but the same lines that aren't empty, in the same order. So it is only written, line by line, and never compared.
"""

from __future__ import annotations

import difflib
import hashlib
import re
import sys
from collections.abc import Sequence

_OWNER_RE = re.compile(r"Owner: \S+\s*")
_INDENTED_ITEM_RE = re.compile(r"^\s+(?:[-*]|\w+[.)]) ")
_NUMBER_RE = re.compile(r"^\d+[.)] ")
_FENCE_RE = re.compile(r"\s*(`{3,})[^`]*$")  # a line that closes its own backticks opens no block
_SEPARATOR_RE = re.compile(r"\|(?:\s*:?-+:?\s*\|)+\s*")
_BOLD_RE = re.compile(r"(?P<code>(?P<ticks>`+)(?!`).*?(?<!`)(?P=ticks)(?!`))|\*\*(?P<bold>\S(?:.*?\S)?)\*\*")
_TITLE_BRACKETS_RE = re.compile(r"\[\[([^\[\]]+)\]\]")


class LinesDiffer(ValueError):
    """The draft and the text of one doc don't have the same number of lines."""


def is_same_text(doc_text: str, page: str) -> bool:
    """True is certain. False can also mean that nn-gdocs has given a line of the file another form, such as a link for a page's bare title."""
    return list_plain_lines(doc_text) == list_plain_lines(page)


def is_same_but_for_title_brackets(doc_text: str, page: str) -> bool:
    """A page's bare title, which nn-gdocs makes a link, gets the brackets of [[TITLE]] in the doc's text only once pages_folder_update knows the title."""
    return is_same_text(_TITLE_BRACKETS_RE.sub(r"\1", doc_text), _TITLE_BRACKETS_RE.sub(r"\1", page))


def list_plain_lines(text: str) -> list[str]:
    """The lines that have text, without the owner, whom only Drive holds, and without what nn-gdocs can't write into a doc as the file has it."""
    return [plain for _, plain in _leave_out_owner(_list_lines(text))]


def build_digest(doc_text: str) -> str:
    return hashlib.sha256("\n".join(list_plain_lines(doc_text)).encode()).hexdigest()[:16]


def _list_lines(text: str) -> list[tuple[int, str]]:
    lines = text.split("\n")
    return [(place, _make_plain(line, is_code=is_code)) for place, (line, is_code) in enumerate(zip(lines, _find_code(lines), strict=True)) if line.strip()]


def _leave_out_owner(lines: list[tuple[int, str]]) -> list[tuple[int, str]]:
    owner = next((number for number, (_, line) in enumerate(lines) if _OWNER_RE.fullmatch(line)), None)
    return [line for number, line in enumerate(lines) if number != owner]


def _find_code(lines: Sequence[str]) -> list[bool]:
    """For each line, whether it is in a fenced code block."""
    found, fence = [], ""
    for line in lines:
        mark = _FENCE_RE.match(line)
        found.append(bool(fence))
        if mark and not fence:
            fence = mark[1]
        elif mark and line.strip() == mark[1] and mark[1].startswith(fence):
            fence = ""
    return found


def _make_plain(line: str, *, is_code: bool) -> str:
    if not is_code:
        # A new indented item can become a line of ordinary text, Google Docs counts a list's items itself, and a table has only one kind of line below its head.
        line = _NUMBER_RE.sub("1. ", _INDENTED_ITEM_RE.sub("", line))
        if line.startswith("|"):
            is_separator = _SEPARATOR_RE.fullmatch(line)
            line = f"| {' | '.join('---' if is_separator else cell for cell in read_cells(line))} |".replace("<br>", " ")
    return " ".join(re.sub(r"[*`]", "", line).split())


def check_that_lines_match(draft: str, doc_text: str) -> None:
    """Raises LinesDiffer, as for a doc with a picture or a soft line break: then nothing can be written into the doc."""
    _list_draft_lines(draft, doc_text)


def _list_draft_lines(draft: str, doc_text: str) -> list[tuple[int, str]]:
    """The place of each line in the draft, with the plain line of the doc's text that it is."""
    places = [place for place, line in enumerate(draft.split("\n")) if line.strip()]
    lines = _list_lines(doc_text)
    if len(places) != len(lines):
        raise LinesDiffer(f"a draft of it has {len(places)} lines with text, and its export {len(lines)}")
    return _leave_out_owner([(place, line) for place, (_, line) in zip(places, lines, strict=True)])


def bring_changes_into_draft(draft: str, doc_text: str, page: str) -> str:
    """The draft with the page's lines where the doc's text differs from it. Lines that are the same stay as the draft has them, so nn-gdocs leaves them alone in the doc."""
    old_raw, new_raw = draft.split("\n"), page.split("\n")
    old, new = _list_draft_lines(draft, doc_text), _leave_out_owner(_list_lines(page))
    is_code = _find_code(new_raw)
    result = old_raw[: old[0][0]] if old else []

    def keep_empty_line_above(place: int) -> None:
        if place and not new_raw[place - 1].strip() and result and result[-1].strip():
            result.append("")

    for kind, i1, i2, j1, j2 in _compare(old, new):
        if kind == "equal":
            end = old[i2][0] if i2 < len(old) else len(old_raw)
            result += old_raw[old[i1][0] : end]
            continue
        empty_below = 0
        if (
            j1 < j2 and new[j1][0] and new_raw[new[j1][0] - 1].strip()
        ):  # right below the line above, such as a new last row of a table, whose doc has an empty line there
            while result and not result[-1].strip():
                result.pop()
                empty_below += 1
        for place, _ in new[j1:j2]:
            keep_empty_line_above(place)
            line = new_raw[place]
            if not is_code[place]:
                line = _BOLD_RE.sub(lambda part: part["code"] or part["bold"], _INDENTED_ITEM_RE.sub("", line))  # nn-gdocs can make neither
                if line.startswith("|"):
                    line = line.replace("<br>", " ")  # as a draft shows the end of a paragraph in a cell; written as it stands, it would be text
            result.append(line)
        result += [""] * empty_below
        if j2 < len(new):
            keep_empty_line_above(new[j2][0])
    return "\n".join(result).rstrip("\n") + "\n"


def list_deleted_rows(draft: str, doc_text: str, page: str) -> list[tuple[int, list[str]]]:
    """For each row that the page no longer has: its number among the doc's lines with text, and its cells as the draft has them. It can also be typed text that
    only looks like a row. Empty if a table's first row went, because then the whole table has to go, and nn-gdocs can't do that."""
    raw = draft.split("\n")
    old, new = _list_draft_lines(draft, doc_text), _leave_out_owner(_list_lines(page))
    numbers = {place: number for number, place in enumerate(place for place, line in enumerate(raw) if line.strip())}
    deleted: list[tuple[int, list[str]]] = []
    for kind, i1, i2, j1, j2 in _compare(old, new):
        old_rows = [(place, line) for place, line in old[i1:i2] if line.startswith("|")]
        new_rows = [line for _, line in new[j1:j2] if line.startswith("|")]
        excess = len(old_rows) - len(new_rows)
        if kind == "equal" or excess <= 0:
            continue
        if any(_SEPARATOR_RE.fullmatch(line) for place, _ in old_rows for line in raw[place : place + 2]):
            return []

        def find_likeness(row: tuple[int, str], new_rows: list[str] = new_rows) -> float:
            """How much the most similar row of the page has in common with this one: a row with a new text isn't a deleted one."""
            return max((difflib.SequenceMatcher(None, row[1], new_row, autojunk=False).ratio() for new_row in new_rows), default=0.0)

        deleted += [(numbers[place], read_cells(raw[place])) for place, _ in sorted(sorted(old_rows, key=find_likeness)[:excess])]
    return deleted


def leave_out_line(doc_text: str, number: int) -> str:
    """doc_text with its line of this number, among those with text, empty: so the numbers of the others change, and the last one has to go first."""
    lines = doc_text.split("\n")
    lines[[place for place, line in enumerate(lines) if line.strip()][number]] = ""
    return "\n".join(lines)


def read_cells(row: str) -> list[str]:
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", row.strip())[1:-1]]


def _compare(old: list[tuple[int, str]], new: list[tuple[int, str]]) -> list[tuple[str, int, int, int, int]]:
    return difflib.SequenceMatcher(None, [line for _, line in old], [line for _, line in new], autojunk=False).get_opcodes()


if __name__ == "__main__":
    sys.stderr.write("draft_text: Run the package instead: uv run python -m nn.pinfo.docs_system.google_docs_from_files_update\n")
    sys.exit(2)
