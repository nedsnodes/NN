"""Find a doc's header in its Markdown, and recognize a line of it that has no field, only tags, as in "#live · #suggest".

nn_gdocs is a separate package, so it has its own copy: _FIELD_LINE_RE, _DOC_TAGS and is_tag_line in nn_gdocs/doc_header_lines__common.py.
Change both together. Only Parent Doc, Children, Builds and Runbooks aren't in the copy: there, a field also lets agents edit its line directly in a
#suggest doc.
"""

from __future__ import annotations

import re

# The tags (NN_glossary) that such a line may consist of. A line with any other word is ordinary text.
DOC_TAGS = (
    "#not_user_approved",
    "#raw_notes",
    "#placeholder",
    "#aspirational",
    "#live",
    "#archived",
    "#reviewed",
    "#edit",
    "#suggest",
    "#zero_context",
    "#minimal_context",
    "#normal_context",
    "#writers_own_notes",
)
# How the two lines of links to other pages may start (docs_system__AA, section 5). While both wordings are tested, each is valid.
USE_LINE_START = r"Read to use|To use or change [^:\n]{1,60}, read"
CHANGE_LINE_START = r"Read to change|To change how [^:\n]{1,60} itself works \(its rules, code or tests\), also read"
LINK_LINE_STARTS = f"{USE_LINE_START}|{CHANGE_LINE_START}"
_FIELD_LINE_RE = re.compile(
    rf"^\W*(?:Parent|Parent Doc|Index|Children|Owner|Exports To|Status|Builds|Runbooks|Related|cold_read_frequency|{LINK_LINE_STARTS}):", re.IGNORECASE
)
_MAX_LINES_BEFORE_RULE = 8
_MAX_LINES_BEFORE_TAG_LINE = 4  # further down, a line of only tags may belong to a part of the doc
_MARKDOWN_ESCAPE_RE = re.compile(r"\\([^\w\s])|\\(_)")
_DATED_TAG = r"#last[-_][a-z_-]+:[ \t]*(?:pending|\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}Z)?)"
_TAG_IN_LINE = rf"(?:(?:{'|'.join(DOC_TAGS).replace('_', '[-_]')})(?![\w-])|{_DATED_TAG}(?![\w:-]))"
_TAG_LINE_RE = re.compile(rf"^{_TAG_IN_LINE}(?:[\s·|,]+{_TAG_IN_LINE})*[\s·|,]*$")


def is_tag_line(line: str) -> bool:
    """Whether every word of a line is one of a doc's tags: the short header of a doc without a parent."""
    return _TAG_LINE_RE.match(line) is not None


def is_header_line(line: str) -> bool:
    """Whether a line without Markdown marks starts with a header field or holds only tags."""
    return _FIELD_LINE_RE.match(line) is not None or is_tag_line(line.strip())


def remove_marks(markdown: str) -> str:
    """The text without backslash escapes, bold, italics or code marks. Each line stays a line."""
    return re.sub(r"[*`]|</?(?:strong|em)>", "", _MARKDOWN_ESCAPE_RE.sub(lambda m: m[1] or m[2], markdown))


def find_header_lines(markdown: str) -> list[int]:
    """The places of the header's non-blank lines in markdown.splitlines(); [] if it has none.

    The header is the lines above the first horizontal line when it comes early, else the first run of lines that start with a header field
    or hold only tags. Without a field, that run must start near the top.
    """
    lines = [(place, line) for place, line in enumerate(remove_marks(markdown).splitlines()) if line.strip()]
    top = lines[: _MAX_LINES_BEFORE_RULE + 1]
    for index, (_, line) in enumerate(top):
        if line.strip() == "---":
            return [place for place, _ in lines[:index]]
    start = next((index for index, (_, line) in enumerate(top) if _FIELD_LINE_RE.match(line)), None)
    if start is None:
        start = next((index for index, (_, line) in enumerate(lines[: _MAX_LINES_BEFORE_TAG_LINE + 1]) if is_tag_line(line.strip())), None)
    if start is None:
        return []
    while start > 0 and is_header_line(lines[start - 1][1]):
        start -= 1
    end = next((index for index in range(start, len(lines)) if not is_header_line(lines[index][1])), len(lines))
    return [place for place, _ in lines[start:end]]
