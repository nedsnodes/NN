"""Find a doc's header, for the metadata that run_cold_read gives its readers. changed_paragraphs_cold_read uses it too."""

from __future__ import annotations

import itertools
import re
import sys

from nn.pinfo.doc_header__common import LINK_LINE_STARTS, is_tag_line

HEADER_LINE = re.compile(
    rf"^\W*(?:(?:Index|Parent|Parent Doc|Children|Owner|Status|Builds|Runbooks|Related|cold_read_frequency|{LINK_LINE_STARTS}):|this doc exports to\b)"
)
PARENT_LINE = re.compile(r"^\W*Parent(?: Doc)?:")
EXPORT_MARKS = re.compile(r"[*`]|\\(?=#)|</?(?:strong|em)>")  # what an exported doc can have around or in a line of tags
HEADER_SEARCH_LINES = 5  # how far down a doc without a rule its header may start and run
HEADER_MAX_LINES = 12  # more lines than this above the first rule are body text, not a header
HORIZONTAL_RULE = re.compile(r"^---+[ \t]*$", re.MULTILINE)
LINK_TARGET = re.compile(r"\]\([^)]*\)")
TAG = re.compile(r"(?<![\w/#])#([A-Za-z][\w-]*)")


def is_header_line(line: str) -> bool:
    """Whether a line starts with a header field or holds only tags, as in "#live · #suggest"."""
    return HEADER_LINE.search(line) is not None or is_tag_line(EXPORT_MARKS.sub("", line))


def find_header(text: str, before_rule: str | None = None) -> str | None:
    """The doc's header lines, without a title line above them, or None if it has no header.

    The header is what stands above the first horizontal rule (before_rule, or found in text). A doc with no rule near
    its top has as its header the first run of lines that look like header lines. Fields alone make a header only if
    they name a parent, or are more than one on a line and name an owner or a status.
    """
    if before_rule is None:
        rule = HORIZONTAL_RULE.search(text)
        before_rule = text[: rule.start()] if rule else ""
    lines, above_rule = ([line.strip().replace("\\_", "_") for line in part.splitlines() if line.strip()] for part in (text, before_rule))
    if 0 < len(above_rule) <= HEADER_MAX_LINES:
        header = list(itertools.dropwhile(lambda line: not is_header_line(line), above_rule))
    else:
        rest = itertools.dropwhile(lambda line: not is_header_line(line), lines[:HEADER_SEARCH_LINES])
        header = list(itertools.takewhile(is_header_line, rest))
    joined = "\n".join(header)
    names_owner_or_status = " · " in joined and re.search(r"\b(Owner|Status):", joined)
    names_parent = any(PARENT_LINE.match(line) for line in header)
    return joined if names_parent or names_owner_or_status or TAG.search(LINK_TARGET.sub("]", joined)) else None


if __name__ == "__main__":
    print("doc_header_find: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
