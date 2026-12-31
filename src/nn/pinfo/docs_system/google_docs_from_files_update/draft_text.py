"""Compare the file of a page with the draft that nn-gdocs doc_draft_save makes of its Google Doc, and bring the file's changes into the draft.

A draft has no bold and no code marks, other empty lines than the file, and no owner, whom only Drive holds. The rest is the same.
"""

from __future__ import annotations

import difflib
import hashlib
import re
import sys

_OWNER_RE = re.compile(r"Owner: \S+\s*")
_MAIL_LINK_RE = re.compile(r"\[([^\]]+)\]\(mailto:[^)\s]*\)")
# If a link's words aren't the title of the Google Doc that it leads to, a draft has [WORDS](ADDRESS), and the file WORDS ([[TITLE]]) if the doc is a page.
_DOC_LINK_RE = re.compile(r"\[([^\[\]]+)\]\(https://docs\.google\.com/document/[^)\s]*\)|\[\[([^\[\]]+)\]\]")
_INDENTED_ITEM_RE = re.compile(r"^\s+(?:[-*]|\w+[.)]) ")  # a draft shows it without its mark, like a line of ordinary text
_SEPARATOR_RE = re.compile(r"\|(?:\s*:?-+:?\s*\|)+\s*")
_BOLD_RE = re.compile(r"(?P<code>(?P<ticks>`+)(?!`).*?(?<!`)(?P=ticks)(?!`))|\*\*(?P<bold>\S(?:.*?\S)?)\*\*")


def is_same_text(draft: str, page: str) -> bool:
    return list_plain_lines(draft) == list_plain_lines(page, draft)


def list_plain_lines(text: str, draft: str = "") -> list[str]:
    """The lines that have text, without what a draft doesn't show or has otherwise than the file. draft: the one that a file is compared with."""
    return [plain for _, plain in _list_lines(text, draft)]


def _list_lines(text: str, draft: str = "") -> list[tuple[int, str]]:
    link_words = {_remove_marks(link[1]) for link in _DOC_LINK_RE.finditer(draft) if link[1]}
    title_after_words = re.compile(rf"({'|'.join(map(re.escape, sorted(link_words, key=len, reverse=True)))}) \(\[\[[^\[\]]+\]\]\)") if link_words else None
    lines = [(place, _make_plain(line, title_after_words)) for place, line in enumerate(text.splitlines()) if line.strip()]
    owner = next((number for number, (_, line) in enumerate(lines) if _OWNER_RE.fullmatch(line)), None)
    return [line for number, line in enumerate(lines) if number != owner]


def _make_plain(line: str, title_after_words: re.Pattern[str] | None = None) -> str:
    unmarked = _MAIL_LINK_RE.sub(r"\1", _remove_marks(_INDENTED_ITEM_RE.sub("", line)))
    if title_after_words:
        unmarked = title_after_words.sub(r"\1", unmarked)
    return " ".join(_DOC_LINK_RE.sub(lambda link: link[1] or link[2], unmarked).replace("\\|", "|").replace("<br>", " ").split())


def _remove_marks(text: str) -> str:
    return re.sub(r"[*`]", "", text)


def build_digest(doc_text: str) -> str:
    """doc_text: as a draft has it."""
    return hashlib.sha256("\n".join(list_plain_lines(doc_text)).encode()).hexdigest()[:16]


def bring_changes_into_draft(draft: str, page: str) -> str:
    """The draft with the page's lines where the two differ. Lines that are the same stay as the draft has them, so nn-gdocs leaves them alone in the doc."""
    old_raw, new_raw = draft.splitlines(), page.splitlines()
    old, new = _list_lines(draft), _list_lines(page, draft)
    result = old_raw[: old[0][0]] if old else []
    for kind, i1, i2, j1, j2 in _compare(old, new):
        if kind == "equal":
            end = old[i2][0] if i2 < len(old) else len(old_raw)
            result += old_raw[old[i1][0] : end]
            continue
        for place, _ in new[j1:j2]:
            if place and not new_raw[place - 1].strip():
                result.append("")
            result.append(_BOLD_RE.sub(lambda part: part["code"] or part["bold"], _INDENTED_ITEM_RE.sub("", new_raw[place])))  # nn-gdocs can't make bold
        if j2 < len(new) and new[j2][0] and not new_raw[new[j2][0] - 1].strip():
            result.append("")
    return "\n".join(result).rstrip("\n") + "\n"


def list_deleted_rows(draft: str, page: str) -> list[tuple[int, list[str]]]:
    """The line and the cells of each row in the draft that the page no longer has. It can also be typed text that only looks like a row.
    Empty if a table's first row went, because then the whole table has to go, and nn-gdocs can't do that."""
    raw = draft.splitlines()
    old, new = _list_lines(draft), _list_lines(page, draft)
    deleted: list[tuple[int, list[str]]] = []
    for kind, i1, i2, j1, j2 in _compare(old, new):
        old_rows = [place for place, line in old[i1:i2] if line.startswith("|")]
        new_rows = [line for _, line in new[j1:j2] if line.startswith("|")]
        excess = len(old_rows) - len(new_rows)
        if kind == "equal" or excess <= 0:
            continue
        if any(_SEPARATOR_RE.fullmatch(line) for place in old_rows for line in raw[place : place + 2]):
            return []

        def find_likeness(place: int, new_rows: list[str] = new_rows) -> float:
            """How much the most similar row of the page has in common with this one: a row with a new text isn't a deleted one."""
            row = _make_plain(raw[place])
            return max((difflib.SequenceMatcher(None, row, new_row, autojunk=False).ratio() for new_row in new_rows), default=0.0)

        deleted += [(place, read_cells(raw[place])) for place in sorted(sorted(old_rows, key=find_likeness)[:excess])]
    return deleted


def read_cells(row: str) -> list[str]:
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", row.strip())[1:-1]]


def _compare(old: list[tuple[int, str]], new: list[tuple[int, str]]) -> list[tuple[str, int, int, int, int]]:
    return difflib.SequenceMatcher(None, [line for _, line in old], [line for _, line in new], autojunk=False).get_opcodes()


if __name__ == "__main__":
    sys.stderr.write("draft_text: Run the package instead: uv run python -m nn.pinfo.docs_system.google_docs_from_files_update\n")
    sys.exit(2)
