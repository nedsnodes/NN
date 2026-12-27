"""Recognize a line of a doc's header that has no field, only tags, as in "#live · #suggest".

nn_gdocs is a separate package, so it has its own copy: _DOC_TAGS and is_tag_line in nn_gdocs/doc_text_index.py. Change both together.
"""

from __future__ import annotations

import re

# The tags (NN_glossary) that such a line may consist of. A line with any other word is ordinary text.
DOC_TAGS = (
    "#raw",
    "#raw_notes",
    "#placeholder",
    "#aspirational",
    "#live",
    "#archived",
    "#reviewed",
    "#edit",
    "#suggest",
    "#stable",
    "#unstable",
    "#one_shot",
    "#dynamic",
    "#zero_context",
    "#minimal_context",
    "#normal_context",
    "#self_readable",
    "#writers_own_notes",
)
_DATED_TAG = r"#last[-_][a-z_-]+:[ \t]*(?:pending|\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}Z)?)"
_TAG_IN_LINE = rf"(?:(?:{'|'.join(DOC_TAGS).replace('_', '[-_]')})(?![\w-])|{_DATED_TAG}(?![\w:-]))"
_TAG_LINE_RE = re.compile(rf"^{_TAG_IN_LINE}(?:[\s·|,]+{_TAG_IN_LINE})*[\s·|,]*$")


def is_tag_line(line: str) -> bool:
    """Whether every word of a line is one of a doc's tags: the short header of a doc without a parent."""
    return _TAG_LINE_RE.match(line) is not None
