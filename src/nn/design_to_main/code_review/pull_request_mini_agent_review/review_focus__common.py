"""Choose what a reviewer is told to look for, from the kind of files that the pull request changes."""

from __future__ import annotations

import re
import sys
from collections.abc import Collection
from dataclasses import dataclass
from itertools import pairwise
from pathlib import PurePosixPath

# Texts that agents act on from the moment they are merged: skills, prompts and instructions.
AGENT_TEXT_FILE_NAMES = ("SKILL.md", "AGENTS.md", "CLAUDE.md")
AGENT_TEXT_ENDINGS = ("__prompt.md", "__messages.md", "__instructions.md", "__skills.md", "__path_scoped_rules.md")
# The list of exported pages, which every docs export changes along with the pages.
EXPORT_LIST = "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json"
# Git writes a changed path at the start of a line only here: lines of the files themselves begin with a space, + or -.
DIFF_FILE_LINE = re.compile(r"^diff --git (.*)$", re.MULTILINE)
PLAIN_PATHS = re.compile(r"a/(.+) b/(.+)")


@dataclass(frozen=True)
class ReviewFocus:
    """The prompts of a review's two passes. Without rules_prompt, the second pass gets the brief's own rules."""

    name: str
    find_prompt: str
    check_prompt: str
    check_role_prompt: str  # the Claude reviewer's part in the second pass; codex and agy have their own
    rules_prompt: str | None = None
    ends_if_nothing_found: bool = False  # the Claude reviewer then has no second pass; codex and agy never have one
    failure_quote_label: str = "Real case"  # what stands before the quote of a failure in the posted review


CODE_FOCUS = ReviewFocus(
    "code",
    "pull_request_mini_agent_review_find__prompt.md",
    "pull_request_mini_agent_review_check__prompt.md",
    "pull_request_mini_agent_review_check_role__prompt.md",
)
AGENT_TEXT_FOCUS = ReviewFocus(
    "agent_text",
    "pull_request_mini_agent_review_agent_text_find__prompt.md",
    "pull_request_mini_agent_review_agent_text_check__prompt.md",
    "pull_request_mini_agent_review_agent_text_check_role__prompt.md",
    "pull_request_mini_agent_review_agent_text_rules__prompt.md",
    failure_quote_label="Quote",
)
# Claude's second review of a pull request that changes agent texts and code together. The review with CODE_FOCUS looks for all the rest.
TEXT_BESIDE_CODE_FOCUS = ReviewFocus(
    "text_beside_code",
    "pull_request_mini_agent_review_text_beside_code_find__prompt.md",
    "pull_request_mini_agent_review_agent_text_check__prompt.md",
    "pull_request_mini_agent_review_text_beside_code_check_role__prompt.md",
    "pull_request_mini_agent_review_agent_text_rules__prompt.md",
    ends_if_nothing_found=True,
    failure_quote_label="Quote",
)
PRIVATE_DATA_FOCUS = ReviewFocus(
    "private_data",
    "pull_request_mini_agent_review_private_data_rules__prompt.md",
    "pull_request_mini_agent_review_agent_text_check__prompt.md",
    "pull_request_mini_agent_review_private_data_check_role__prompt.md",
    "pull_request_mini_agent_review_private_data_rules__prompt.md",
    ends_if_nothing_found=True,
)


def read_changed_paths(diff: str) -> list[str] | None:
    """The changed files' paths, old and new, or None if one can't be read, such as a path that Git puts in quotes."""
    paths: list[str] = []
    for line in DIFF_FILE_LINE.findall(diff):
        match = PLAIN_PATHS.fullmatch(line)
        if match is None:
            return None
        paths += match.groups()
    return paths


def is_agent_text(path: str, reviewer_texts: Collection[str]) -> bool:
    """Whether agents act on this file: a skill, prompt or instruction, or one of the files from which the reviewers themselves get rules or words (reviewer_texts)."""
    name = PurePosixPath(path).name
    return name in AGENT_TEXT_FILE_NAMES or name.endswith(AGENT_TEXT_ENDINGS) or path in reviewer_texts


def changes_only_pages(paths: list[str]) -> bool:
    pages = [path for path in paths if path != EXPORT_LIST]
    return bool(pages) and all(path.endswith(".md") for path in pages)


def changes_only_plain_pages(paths: list[str], reviewer_texts: Collection[str]) -> bool:
    """Whether only pages of docs change, and no agent text."""
    return changes_only_pages(paths) and not any(is_agent_text(path, reviewer_texts) for path in paths)


def read_agent_texts_beside_code(diff: str, reviewer_texts: Collection[str]) -> str:
    """The parts of the diff that change agent texts, or "" if there are none or if only prose changes."""
    if changes_only_pages(read_changed_paths(diff) or []):
        return ""
    starts = [*(match.start() for match in DIFF_FILE_LINE.finditer(diff)), len(diff)]
    parts = [diff[start:end] for start, end in pairwise(starts)]
    return "".join(part for part in parts if any(is_agent_text(path, reviewer_texts) for path in read_changed_paths(part) or []))


def choose_review_focus(diff: str, family: str, reviewer_texts: Collection[str], *, is_only_reviewer: bool = False) -> ReviewFocus:
    """code if anything but prose changes. Otherwise agent_text if an agent text is among it. For pages of docs only, codex
    (gpt) looks for all that it looks for in code, and claude and gemini only for private data. reviewer_texts: those of the project's settings.
    A family that reviews alone looks for all of it, because nobody else does."""
    paths = read_changed_paths(diff) or []
    if changes_only_plain_pages(paths, reviewer_texts):
        return CODE_FOCUS if family == "gpt" or is_only_reviewer else PRIVATE_DATA_FOCUS
    return AGENT_TEXT_FOCUS if changes_only_pages(paths) else CODE_FOCUS


if __name__ == "__main__":
    sys.stderr.write(
        "pull_request_mini_agent_review: run the package instead: uv run --project ~/NN python -P -m nn.design_to_main.code_review.pull_request_mini_agent_review --help\n"
    )
    sys.exit(2)
