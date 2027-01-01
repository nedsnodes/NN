"""Whether a pull request's description says which of NN's pages the change makes wrong or incomplete.

Where a project's pages_line setting is true, task_to_pull_request opens no pull request without that line, except a draft, and pull_request_needed_reviews starts no first review without it.
"""

from __future__ import annotations

import re

from nn.design_to_main.git_and_github.git_and_github_messages__common import fill_message

# "Pages: TITLE, TITLE" or "Pages: none, because REASON", on one line; "none" alone doesn't count.
PAGES_LINE = re.compile(r"^[ \t]*(?:[-*#]+[ \t]+)?(?:\*\*)?pages(?:\*\*)?:(?:\*\*)?(?!\W*none\W*$)[^\w\n]*\w", re.IGNORECASE | re.MULTILINE)


def has_pages_line(description: str) -> bool:
    return PAGES_LINE.search(description.replace("\r\n", "\n")) is not None


def build_pages_line_step() -> str:
    """What the author does so that the description has the line."""
    return fill_message("pages_line_step")
