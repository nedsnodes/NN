"""Choose what a reviewer is told to look for, from the kind of files that the pull request changes."""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

SETUP_FILE = Path(__file__).parent.parent / "code_review__mini_agent_setup.json"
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


def is_agent_text(path: str) -> bool:
    """Whether agents act on this file: a skill, prompt or instruction, or a page that is one of the reviewers' own rules."""
    name = PurePosixPath(path).name
    return name in AGENT_TEXT_FILE_NAMES or name.endswith(AGENT_TEXT_ENDINGS) or path in json.loads(SETUP_FILE.read_text(encoding="utf-8"))["files"]


def choose_review_focus(diff: str, family: str) -> ReviewFocus:
    """code if anything but prose changes. Otherwise agent_text if an agent text is among it. For pages of docs only, codex
    (gpt) looks for all that it looks for in code, and claude and gemini only for private data."""
    paths = read_changed_paths(diff)
    pages = [path for path in paths or [] if path != EXPORT_LIST]
    if not pages or not all(path.endswith(".md") for path in pages):
        return CODE_FOCUS
    if any(is_agent_text(path) for path in pages):
        return AGENT_TEXT_FOCUS
    return CODE_FOCUS if family == "gpt" else PRIVATE_DATA_FOCUS


if __name__ == "__main__":
    sys.stderr.write(
        "pull_request_mini_agent_review: run the package instead: uv run --project ~/NN python -P -m nn.design_to_main.code_review.pull_request_mini_agent_review --help\n"
    )
    sys.exit(2)
