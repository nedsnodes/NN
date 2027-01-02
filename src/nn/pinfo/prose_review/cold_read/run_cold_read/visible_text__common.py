"""The text of a doc as a cold reader sees it: without Google Docs' marks for links and headings, and with sentence ids for the readers that need them."""

from __future__ import annotations

import itertools
import re
import sys
from collections.abc import Iterator

from nn.pinfo.prose_review.suggestions_accept__common import split_at_suggestions

# A closing quote or bracket after the mark may end only a part of the sentence, as in: ask "why?" until you know; run(now=...) starts it.
SENTENCE_END = re.compile(r"(?<!\s)(?<!\s\.\.)[.!?](?:(?<!\.\.\.)[\"'”’»)\]}]+\s+(?![a-z])|\s+)(?=\S)")
FENCED_BLOCK = r"^[ \t]*(?P<fence>`{3,}|~{3,})[^`\n]*\n(?:.*\n)*?[ \t]*(?P=fence)[`~]*[ \t]*$"
FENCED_BLOCK_OR_LINE = re.compile(rf"{FENCED_BLOCK}|^(?![ \t]*---[ \t]*$).*\S.*$", re.MULTILINE)
TABLE_ROW = re.compile(r"^[ \t]*\|.*\|[ \t]*$", re.MULTILINE)
# What stands before a period that ends no sentence: a list item's number (an exported doc has 1\. for it), or an abbreviation.
NO_SENTENCE_END = re.compile(r"(?:^\W*\d+(?:\.\d+)*\\?|(?<!\w)(?:e\.g|i\.e|etc|vs|cf))\Z", re.IGNORECASE)
INLINE_LINK = re.compile(r"\[([^\]\n]*)\]\((?:https?://|\.{1,2}/|mailto:)(?:[^()\s]|\([^()\s]*\))*\)")
HEADING_MARK = re.compile(r"^#{1,6} ", re.MULTILINE)
MARK_IN_LINE = re.compile(r"</?strong>|[`*\[\]]")


def accepted_visible_text(text: str, suggestions: list[dict] | None, *, keeps_heading_marks: bool = False) -> tuple[str, tuple[tuple[int, int], ...]]:
    """The visible text with every pending suggestion accepted, and where it is only suggested (ColdReadTarget.suggested).

    suggestions: the field of that name that nn-gdocs read gave, or None if it gave none.
    """
    shown, suggested = "", []
    text = text if keeps_heading_marks else HEADING_MARK.sub("", text)
    text = TABLE_ROW.sub(lambda row: row[0].replace(r"\|", "|"), text)  # read writes a cell's own | as \|
    for part in split_at_suggestions(text, None if suggestions is None else [suggestion["text"] for suggestion in suggestions]):
        start = len(shown)
        shown += INLINE_LINK.sub(r"\1", part.text)
        if part.is_suggested:
            suggested.append((start, len(shown)))
    return shown, tuple(suggested)


def visible_text_from_gdocs_read(text: str) -> str:
    """nn-gdocs read text with inline links reduced to their text and heading marks dropped (what the applier matches)."""
    return HEADING_MARK.sub("", INLINE_LINK.sub(r"\1", text))


def words_without_marks(line: str) -> str:
    """A line in the form that it has in both texts of a page kept elsewhere, for comparing them.

    nn-gdocs read gives such a page's Markdown, and check_cold_read --with_text its words, in which only marks that someone typed are left.
    """
    return " ".join(MARK_IN_LINE.sub("", line).split())


def find_sentences(text: str) -> Iterator[tuple[re.Match, list[tuple[int, int]]]]:
    """Each line that isn't blank, or each fenced code block, with where its sentences start and stop in the text.

    A new sentence starts after a SENTENCE_END. A table row or a fenced code block is one sentence. nn-gdocs read gives a line break inside a paragraph
    or a table cell as \\x0b: it ends a line here too, but not in a table row, which is kept whole.
    """
    text = "\n".join(line if TABLE_ROW.fullmatch(line) else line.replace("\x0b", "\n") for line in text.split("\n"))
    for match in FENCED_BLOCK_OR_LINE.finditer(text):
        block, starts = match[0], [0]
        if not match["fence"] and not TABLE_ROW.fullmatch(block):
            starts += [end.end() for end in SENTENCE_END.finditer(block) if not (end[0][0] == "." and NO_SENTENCE_END.search(block[: end.start()]))]
        yield match, [(match.start() + start, match.start() + stop) for start, stop in itertools.pairwise([*starts, len(block)])]


def add_sentence_ids(text: str) -> str:
    """Prefix each sentence (find_sentences) with [sN]."""
    # nn-gdocs read gives a line break in a table cell as \x0b, which splitlines splits at too, so a row is kept whole.
    lines = [part for line in text.split("\n") for part in ([line] if TABLE_ROW.fullmatch(line) else line.splitlines() or [""])]
    text = "\n".join(lines)
    starts = [start for _, sentences in find_sentences(text) for start, _ in sentences]
    parts = [f"[s{number}] {text[start:stop]}" for number, (start, stop) in enumerate(itertools.pairwise([*starts, len(text)]), 1)]
    return "".join([text[: starts[0]] if starts else text, *parts]) + "\n"


if __name__ == "__main__":
    print("visible_text__common: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
