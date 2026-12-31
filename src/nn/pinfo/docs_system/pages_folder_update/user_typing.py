"""Tell a page's owner what the user typed in its Google Doc, once the user has been quiet for two minutes.

From the user's change on, the page is watched, and the text that its owner last knew is kept. The message has the whole difference from it.
Google names only the last editor, so what an agent wrote in between can't be told apart for certain, and the message says so.
"""

from __future__ import annotations

import difflib
import re
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.common.prompt_file__common import read_prompt_file

WHAT_TO_DO_FILE = Path(__file__).with_name("user_typing_message__prompt.md")
REVIEW_FILE = Path(__file__).with_name("user_rewrite_review_message__prompt.md")
QUIET_TIME = timedelta(minutes=2)
# After so many changed words and so long a quiet, the text counts as finished, and the owner reviews the page.
REWRITE_WORDS = 100
FINISHED_AFTER = timedelta(minutes=10)
MAX_SHOWN_CHARACTERS = 6000
# The page has its own way: nobody acts on an answer until the user tells nn-leader that they are done.
LEFT_OUT_TITLES = ("user_tasks__list",)
_HEADING_RE = re.compile(r"#{1,6} ")
_FENCE_RE = re.compile(r"(`{3,})[^`]*$")
_ITEM_NUMBER_RE = re.compile(r"^\s*\d+[.)]\s+")


@dataclass
class WatchedPage:
    """A page in which the user typed: watched for a while after their last change, and kept until the owner has heard of it."""

    known_text: str  # what the owner last knew: the text before the user's first change or, later, the one that the last message was made from
    known_at: float  # when the program read it, 0.0 if that isn't known
    started_at: str  # the user's first change that the owner hasn't heard of
    changed_at: str  # the user's last change
    has_news: bool = True  # whether the user typed something that the owner hasn't heard of
    may_hold_agents_words: bool = False  # whether an agent can have written since known_text
    not_before: str = ""  # after a message that failed
    words: int = 0  # how many the user changed that the owner hasn't heard of, version by version: only needed if an agent wrote in between

    def note_users_change(self, now: str) -> None:
        self.changed_at = now
        if not self.has_news:
            self.has_news, self.started_at = True, now


@dataclass
class VersionInDoubt:
    """A version that wasn't taken for the user's. Google can still report a change of the user's that it holds."""

    text_before: str
    previous_read_at: float  # when the page was read before it, 0.0 if that isn't known
    read_at: float
    is_agents: bool = False  # whether Google has named an agent for a change in it


@dataclass
class UserRewrite:
    """What the owner has been told that the user changed in a page, for a review of the whole page once the user has finished."""

    changes: list[list[Any]] = field(default_factory=list)  # [when the user stopped, how many words]; 0 for typing taken back
    not_before: str = ""  # after a message that failed

    def leave_out_reviewed(self, last_review: str) -> None:
        if last_review:
            reviewed_at = datetime.fromisoformat(last_review)
            if reviewed_at.tzinfo is None:  # Drive can have only the day; the changes of that day count, because they may have come after the review
                reviewed_at = reviewed_at.replace(tzinfo=UTC)
            self.changes = [change for change in self.changes if datetime.fromisoformat(change[0]) > reviewed_at]

    def count_words(self) -> int:
        return sum(words for _, words in self.changes)

    def find_due_time(self) -> datetime | None:
        """When the owner is asked for a review, if the user types nothing more; None if they changed too little."""
        if self.count_words() <= REWRITE_WORDS:
            return None
        finish = datetime.fromisoformat(max(at for at, _ in self.changes)) + FINISHED_AFTER
        return max(finish, datetime.fromisoformat(self.not_before)) if self.not_before else finish


def is_quiet(watched: WatchedPage, now: datetime) -> bool:
    return now - datetime.fromisoformat(watched.changed_at) >= QUIET_TIME


def list_passages(before: str, after: str, shown_of_known_line: int | None = None) -> list[str]:
    """Each changed passage with the heading above it, as it was and as it is.

    shown_of_known_line: for a reader who has the text before. It gets so many characters of each old line, and of the line above the passage,
    which tells two alike apart. None: the whole old lines, and not the line above."""

    def shorten(line: str) -> str:
        return line if shown_of_known_line is None or len(line) <= shown_of_known_line else f"{line[:shown_of_known_line]}…"

    old, new = before.splitlines(), after.splitlines()
    headings = _list_headings_above(new)
    passages = []
    for kind, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if kind == "equal" or [line for line in old[i1:i2] if line.strip()] == [line for line in new[j1:j2] if line.strip()]:
            continue
        was = "\n".join(map(shorten, old[i1:i2])).strip("\n")
        is_now = "\n".join(new[j1:j2]).strip("\n")
        line_above = next((line for line in reversed(new[:j1]) if line.strip()), None) if shown_of_known_line is not None else None
        passages.append(
            f"Under: {headings[j1]}\n"
            + (f"After the line: {shorten(line_above)}\n" if line_above else "")
            + f"Before: {was or '(nothing)'}\nNow: {is_now or '(taken out)'}"
        )
    return passages


def _list_headings_above(lines: list[str]) -> list[str]:
    """For each line, and for the end, the last heading above it. A line in a code block is none."""
    headings, fence = ["the start of the page"], ""
    for line in lines:
        heading = headings[-1]
        if mark := _FENCE_RE.match(line):
            if not fence:
                fence = mark[1]
            elif line.rstrip() == mark[1] and mark[1].startswith(fence):
                fence = ""
        elif not fence and _HEADING_RE.match(line):
            heading = line.lstrip("# ")
        headings.append(heading)
    return headings


def count_changed_words(before: str, after: str) -> int:
    """The words that were put in, taken out or replaced. In each run of changed lines, the larger of the numbers put in and taken out counts, because
    a comparison finds common words such as "the" again by chance, also in a text that is all new."""
    old, new = _list_lines_with_words(before), _list_lines_with_words(after)
    count = 0
    for _, i1, i2, j1, j2 in _list_changes(old, new):
        changes = _list_changes(" ".join(old[i1:i2]).split(), " ".join(new[j1:j2]).split())
        count += max(sum(b - a for _, a, b, _, _ in changes), sum(d - c for _, _, _, c, d in changes))
    return count


def _list_lines_with_words(text: str) -> list[str]:
    """Each line's words, without the bars and dashes of tables and lists, and without a list item's number, which Google Docs changes by itself.
    Without the empty lines, because a paragraph that was split would be compared with only one of its halves."""
    lines = (_ITEM_NUMBER_RE.sub("", line).split() for line in text.splitlines())
    return [line for words in lines if (line := " ".join(word for word in words if any(character.isalnum() for character in word)))]


def _list_changes(old: list[str], new: list[str]) -> list[tuple[str, int, int, int, int]]:
    return [change for change in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes() if change[0] != "equal"]


def build_review_message(title: str, doc_id: str, words: int, *, owner: str, recipient: str) -> str:
    link = f"[{title}](https://docs.google.com/document/d/{doc_id}/edit)"
    parts = [
        f"{link} (Owner: {owner or 'none'}): the user has changed about {words} words since its last full review or the last message like this one.",
        *_ask_to_pass_on(owner, recipient),
        read_prompt_file(REVIEW_FILE),
    ]
    return "\n\n".join(parts)


def _ask_to_pass_on(owner: str, recipient: str) -> list[str]:
    return [f"You get this because a program can't message {owner}: please pass it on."] if owner and owner != recipient else []


def build_typing_message(title: str, doc_id: str, passages: list[str], watched: WatchedPage, *, owner: str, recipient: str, show_versions: str) -> str:
    shown, length = [], 0
    for passage in passages:
        length += len(passage)
        if shown and length > MAX_SHOWN_CHARACTERS:
            break
        shown.append(passage)
    left_out = len(passages) - len(shown)
    parts = [
        f"The user typed in [{title}](https://docs.google.com/document/d/{doc_id}/edit) (Owner: {owner or 'none'}). What changed:",
        *_ask_to_pass_on(owner, recipient),
        *shown,
        *([f"{left_out} more changed passages aren't shown: read the page."] if left_out else []),
        *(
            [
                (
                    "Some of these words can be an agent's, also your own, because the page changed in other ways at the same time. So first find out which are the user's, and "
                    "carry only those on. If the versions below don't show it, ask the agent that works on the page or else, in a comment, the user."
                )
            ]
            if watched.may_hold_agents_words
            else []
        ),
        *([f"The page's versions since the text before, one by one, on ned-box:\n{show_versions}"] if watched.may_hold_agents_words or left_out else []),
        read_prompt_file(WHAT_TO_DO_FILE),
    ]
    return "\n\n".join(parts)


if __name__ == "__main__":
    sys.stderr.write("user_typing: Run the package instead: uv run python -m nn.pinfo.docs_system.pages_folder_update\n")
    sys.exit(2)
