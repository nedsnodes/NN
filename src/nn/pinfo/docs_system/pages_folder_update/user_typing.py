"""Tell a page's owner what the user typed in its Google Doc, once the user has been quiet for two minutes.

From the user's change on, the page is watched, and the text that its owner last knew is kept. The message has the whole difference from it.
Google names only the last editor, so what an agent wrote in between can't be told apart for certain, and the message says so.
"""

from __future__ import annotations

import difflib
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta

QUIET_TIME = timedelta(minutes=2)
MAX_SHOWN_CHARACTERS = 6000
# The page has its own way: nobody acts on an answer until the user tells nn-leader that they are done.
LEFT_OUT_TITLES = ("user_tasks__list",)
_HEADING_RE = re.compile(r"#{1,6} ")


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

    def note_users_change(self, now: str) -> None:
        self.changed_at = now
        if not self.has_news:
            self.has_news, self.started_at = True, now


@dataclass
class VersionInDoubt:
    """A version that wasn't taken for the user's, in a page that isn't watched. Google can still report a change of the user's that it holds."""

    text_before: str
    previous_read_at: float  # when the page was read before it, 0.0 if that isn't known
    read_at: float


def is_quiet(watched: WatchedPage, now: datetime) -> bool:
    return now - datetime.fromisoformat(watched.changed_at) >= QUIET_TIME


def list_passages(before: str, after: str) -> list[str]:
    """Each changed passage with the heading above it, as it was and as it is."""
    old, new = before.splitlines(), after.splitlines()
    passages = []
    for kind, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        was, is_now = ("\n".join(line for line in lines if line.strip()) for lines in (old[i1:i2], new[j1:j2]))
        if kind == "equal" or was == is_now:
            continue
        heading = next((line.lstrip("# ") for line in reversed(new[:j1]) if _HEADING_RE.match(line)), "the start of the page")
        passages.append(f"Under: {heading}\nBefore: {was or '(nothing)'}\nNow: {is_now or '(taken out)'}")
    return passages


def build_typing_message(title: str, doc_id: str, passages: list[str], watched: WatchedPage, *, owner: str, recipient: str) -> str:
    shown, length = [], 0
    for passage in passages:
        length += len(passage)
        if shown and length > MAX_SHOWN_CHARACTERS:
            break
        shown.append(passage)
    left_out = len(passages) - len(shown)
    parts = [
        f"The user typed in [{title}](https://docs.google.com/document/d/{doc_id}/edit) (Owner: {owner or 'none'}). What changed:",
        *([f"You get this because a program can't message {owner}: please pass it on."] if owner and owner != recipient else []),
        *shown,
        *([f"{left_out} more changed passages aren't shown: read the page."] if left_out else []),
        *(
            [
                (
                    "Some of these words can be an agent's, because it changed the page at the same time. So first find out which are the user's, from the agent that works on the page "
                    "or else by a question to the user in a comment, and carry only those on."
                )
            ]
            if watched.may_hold_agents_words
            else []
        ),
        (
            "What to do, within minutes, because the user may still be in the page:\n"
            "- Take each change as the user's decision, and carry it on where it follows: the same thing elsewhere in this page or in others, a contradiction that it makes, a "
            "spelling mistake. A suggestion that the user rejected can be among the changes; then only leave it out.\n"
            "- In this page, make each proposal as a suggestion at its place, with nn-gdocs doc_change_list_apply --mode suggest, also if the page is #edit. On a #suggest page, only its header and PAC are changed directly (in AGENTS not even these). Don't ask first whether "
            "you should. Change the user's own words only by a suggestion. Other pages you change as their #edit or #suggest tag says.\n"
            "- Few and good suggestions, the most important first.\n"
            "- Read the page right before you suggest. If a passage has changed again since this message, leave it alone: somebody is still at it.\n"
            "- Write a comment only for a real question, or for a reason in one sentence. If nothing needs saying, do nothing: no Done, no thanks."
        ),
    ]
    return "\n\n".join(parts)


if __name__ == "__main__":
    sys.stderr.write("user_typing: Run the package instead: uv run python -m nn.pinfo.docs_system.pages_folder_update\n")
    sys.exit(2)
