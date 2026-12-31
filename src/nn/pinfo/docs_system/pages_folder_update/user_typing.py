"""Tell a page's owner what the user typed in its Google Doc, once the user has been quiet for two minutes.

pages_folder_update gives it each new version of a page, with whether the user made the last change. From the user's first version until they are
quiet, it keeps the text as it would be without their typing: an agent's change goes into that text too, by a merge. So the difference
at the end is the user's. An agent's change that Google put into one version with the user's can't be told apart, and the message says so.
"""

from __future__ import annotations

import difflib
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

QUIET_TIME = timedelta(minutes=2)
MAX_SHOWN_CHARACTERS = 6000
# The page has its own way: nobody acts on an answer until the user tells nn-leader that they are done.
LEFT_OUT_TITLES = ("user_tasks__list",)
# Git takes changes in neighbouring lines, such as two bullets, for a conflict. With the same line between all lines, it doesn't.
_BETWEEN_LINES = "\n\x1e\n"
_HEADING_RE = re.compile(r"#{1,6} ")


@dataclass
class UserTyping:
    """What is known since the user's first change that the owner hasn't heard of."""

    text_without_it: str
    started_at: str
    last_at: str
    may_hold_agents_words: bool = False
    not_before: str = ""  # after a message that failed


@dataclass
class AgentsVersion:
    """A version that wasn't taken for the user's. If Google reports a change of theirs that it holds, it has words of the user too."""

    text_before: str  # without the user's typing that the owner hasn't heard of
    file_before: str  # with it
    previous_read_at: float  # when the page was read before it, 0.0 if that isn't known: an earlier change of the user's was in that version already
    read_at: float  # a later change of the user's isn't in it


def merge_change(ours: str, before: str, after: str) -> str | None:
    """ours with the change that led from before to after, or None if both changed the same lines."""
    with tempfile.TemporaryDirectory() as folder:
        paths = [Path(folder) / name for name in ("ours", "before", "after")]
        for path, text in zip(paths, (ours, before, after), strict=True):
            path.write_text(text.replace("\n", _BETWEEN_LINES), encoding="utf-8")
        done = subprocess.run(["git", "merge-file", "--stdout", *map(str, paths)], cwd=folder, capture_output=True, text=True, timeout=60, check=False)
    return done.stdout.replace(_BETWEEN_LINES, "\n") if done.returncode == 0 else None


def note_version(typing: UserTyping | None, before: str, after: str, *, is_users: bool, changed_at: str) -> UserTyping | None:
    """The state after one more version of the page."""
    if is_users:
        if typing is None:
            return UserTyping(before, changed_at, changed_at)
        typing.last_at = changed_at
    elif typing is not None:
        merged = merge_change(typing.text_without_it, before, after)
        if merged is None:
            typing.may_hold_agents_words = True
        else:
            typing.text_without_it = merged
    return typing


def is_quiet(typing: UserTyping, now: datetime) -> bool:
    return now - datetime.fromisoformat(typing.last_at) >= QUIET_TIME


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


def build_typing_message(title: str, doc_id: str, passages: list[str], typing: UserTyping, *, owner: str, recipient: str) -> str:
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
            if typing.may_hold_agents_words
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
