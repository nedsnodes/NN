"""Find the code in Markdown as Google's import reads it, and keep each < of the text through that import.

Google drops <name> and HTML comments outside code without a warning. With a backslash before the <, they stay.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator

# What stands before the text of a line in a quote or a list item, such as "> - ".
_QUOTES = r"[ \t]*(?:>[ \t]*)*"
_FENCE_START_RE = re.compile(rf"{_QUOTES}(?:(?:[-*+]|\d{{1,9}}[.)])[ \t]+)*(?P<marks>`{{3,}}(?=[^`]*$)|~{{3,}})")
_LIST_ITEM_RE = re.compile(rf"{_QUOTES}(?:[-*+]|(?P<number>\d{{1,9}})[.)])[ \t]")
_HEADING_RE = re.compile(rf"{_QUOTES}#{{1,6}}(?:[ \t]|$)")
_BLOCK_END_RE = re.compile(
    rf"{_QUOTES}(?:=+|-+|(?:[ \t]*\*){{3,}}|(?:[ \t]*-){{3,}}|(?:[ \t]*_){{3,}})?[ \t]*$"
)  # an empty line, a line under a heading or a horizontal line
_TABLE_RULE_RE = re.compile(rf"{_QUOTES}\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$")
_TABLE_CELL_RE = re.compile(r"(?:\\.|[^|\\\n]|\\$)+", re.MULTILINE)
# A character with a backslash before it opens no code, and marks without a partner of the same length are ordinary text.
_CODE_RE = re.compile(r"\\[^\n]|(?P<marks>`+)(?!`)[\s\S]*?(?<!`)(?P=marks)(?!`)|`+")

_KEEPS_ITS_MEANING_RE = re.compile(r"<(?i:https?://|mailto:)[^\s<>]*>|<[\w.!#$%&'*+/=?^`{|}~-]+@[\w-]+(?:\.[\w-]+)+>|<br ?/?>")
_LINK_ADDRESS_RE = re.compile(
    r"\[(?:[^\[\]\n]|\n(?!\s*\n)|\[[^\[\]\n]*\])*\]\([ \t]*(?P<address><[^<>\n]*>)(?:\s+(?:\"[^\"\n]*\"|'[^'\n]*'|\([^()\n]*\)))?[ \t]*\)"
)
_BARE_ADDRESS_RE = re.compile(r"(?i:https?|ftp)(?=://)|(?i:www)(?=\.)")


def markdown_code_spans(markdown: str) -> list[tuple[int, int]]:
    """The parts that are code: lines in or on a code fence, and text between backticks in one paragraph, heading, list item or table cell."""
    spans: list[tuple[int, int]] = []
    fence = ""
    text_start: int | None = None  # where the paragraph starts that the lines before this one are in
    lines = markdown.split("\n")
    in_table = in_list = False
    offset = 0

    def end_text(at: int) -> None:
        nonlocal text_start
        if text_start is not None:
            spans.extend(_backtick_spans(markdown, text_start, at))
        text_start = None

    for n, line in enumerate(lines):
        end = offset + len(line)
        if fence:
            spans.append((offset, end))
            if re.fullmatch(rf"{_QUOTES}{re.escape(fence)}{re.escape(fence[0])}*[ \t]*", line):
                fence = ""
        elif opening := _FENCE_START_RE.match(line):
            end_text(offset)
            spans.append((offset, end))
            fence, in_table = opening["marks"], False
        elif _BLOCK_END_RE.match(line):
            end_text(offset)
            in_table = False
        elif _HEADING_RE.match(line):
            end_text(offset)
            spans.extend(_backtick_spans(markdown, offset, end))
            in_table = False
        elif in_table or ("|" in line and n + 1 < len(lines) and "|" in lines[n + 1] and _TABLE_RULE_RE.match(lines[n + 1])):
            end_text(offset)
            in_table = True
            for cell in _TABLE_CELL_RE.finditer(line):
                spans.extend(_backtick_spans(markdown, offset + cell.start(), offset + cell.end()))
        else:
            item = _LIST_ITEM_RE.match(line)
            if item and (text_start is None or in_list or item["number"] in (None, "1")):  # a later number in the middle of a paragraph starts no list
                end_text(offset)
            if text_start is None:
                text_start, in_list = offset, item is not None
        offset = end + 1
    end_text(len(markdown))
    return spans


def _backtick_spans(markdown: str, start: int, end: int) -> Iterator[tuple[int, int]]:
    return (match.span() for match in _CODE_RE.finditer(markdown, start, end) if match["marks"])


def keep_angle_brackets(markdown: str) -> str:
    """The Markdown with a backslash before each < that is ordinary text, so that Google's import keeps it.

    Google makes a bare address a link that ends before a <, and there it drops <name> even after a backslash.
    So in such an address the : or the . of www. gets a backslash too, and it stays ordinary text.
    """
    kept = [*markdown_code_spans(markdown), *(match.span("address") for match in _LINK_ADDRESS_RE.finditer(markdown))]
    kept += [match.span() for match in _KEEPS_ITS_MEANING_RE.finditer(markdown)]
    is_kept = bytearray(len(markdown))
    for start, end in kept:
        is_kept[start:end] = b"\x01" * (end - start)
    backslashes: set[int] = set()  # the positions of the characters that get one
    for match in re.finditer(r"[^\s<]+<?|<", markdown):  # a word up to the <
        at = match.end() - 1
        if markdown[at] != "<" or is_kept[at]:
            continue
        before = markdown[match.start() : at]
        if (len(before) - len(before.rstrip("\\"))) % 2 == 0:
            backslashes.add(at)
        backslashes.update(address.end() for address in _BARE_ADDRESS_RE.finditer(markdown, match.start(), at) if not is_kept[address.end()])
    return "".join(f"\\{char}" if n in backslashes else char for n, char in enumerate(markdown))


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs create --help\n")
    sys.exit(2)
