"""The text of a doc as a cold reader sees it: without Google Docs' marks for links and headings, and with sentence ids for the readers that need them."""

from __future__ import annotations

import itertools
import re
import sys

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


def add_sentence_ids(text: str) -> str:
    """Prefix each sentence with [sN]: each non-blank line starts a sentence, and so does what follows a SENTENCE_END in it. A table row or a fenced code block is one sentence."""
    ids = itertools.count(1)

    def tag(match: re.Match) -> str:
        block, starts = match[0], [0]
        if not match["fence"] and not TABLE_ROW.fullmatch(block):
            starts += [end.end() for end in SENTENCE_END.finditer(block) if not (end[0][0] == "." and NO_SENTENCE_END.search(block[: end.start()]))]
        return "".join(f"[s{next(ids)}] {block[start:stop]}" for start, stop in itertools.pairwise([*starts, len(block)]))

    # nn-gdocs read gives a line break in a table cell as \x0b, which splitlines splits at too, so a row is kept whole.
    lines = [part for line in text.split("\n") for part in ([line] if TABLE_ROW.fullmatch(line) else line.splitlines() or [""])]
    return FENCED_BLOCK_OR_LINE.sub(tag, "\n".join(lines)) + "\n"


if __name__ == "__main__":
    print("visible_text__common: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
