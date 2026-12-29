"""Find the names in a text that NN doesn't have yet. prose_review__contract, section 5, says what counts as a name, and as a new one.

An exported Markdown page writes _ as \\_, so each search takes both forms for the same.
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from pathlib import Path

GIT_TIMEOUT_S = 60
NAME = re.compile(
    r"(?:[/.]|&#)[\w#$-]*"  # no name: what follows a / or a dot, and an HTML entity
    r"|(?<![\w#$])(?=[\w#$]*[^\W\d_])(?P<name>"  # a name holds a letter, and is
    r"(?:[#$](?!\d)|__)?[^\W_]+(?:__?[^\W_]+)+(?!\w)"  # two or more words joined by _ or __,
    r"|(?:[#$](?!\d)|__)[^\W_]\w*)"  # or one that starts with #, $ or __
)
MARKER = re.compile(r"^(?:[#$]|__)")
JOINED_WORDS = re.compile(r"[^\W_]__?[^\W_]")
PIECE_OF_NAME_CHARACTERS = r"[[:alnum:]_\#$]*[_#$][[:alnum:]_\#$]*"  # for git grep -E; in the brackets, \ is a plain character

Runner = Callable[..., subprocess.CompletedProcess]


class NamesSearchError(Exception):
    """git couldn't search origin/main; the message says why."""


def list_names(text: str) -> list[str]:
    """Every name in the text, in its order and as it is written there."""
    return [match["name"] for match in NAME.finditer(_drop_escapes(text)) if match["name"]]


def find_name_key(name: str) -> str:
    """The same for every way to write a name: capital letters don't matter, and in a name of several words, a marker in front doesn't either."""
    return (MARKER.sub("", name) if JOINED_WORDS.search(name) else name).lower()


def find_new_names(names: Iterable[str], known_texts: Iterable[str], repo: Path, runner: Runner) -> list[str]:
    """Those of the names that stand neither in a known text nor on origin/main in repo, each once, as it is written first."""
    new: dict[str, str] = {}
    for name in names:
        new.setdefault(find_name_key(name), name)
    left = _leave_out_known(new.values(), "\n".join(known_texts))
    return _leave_out_known(left, _read_main_names(repo, runner)) if left else []


def _leave_out_known(names: Iterable[str], text: str) -> list[str]:
    text = _drop_escapes(text).lower()
    return [name for name in names if not _build_whole_name_pattern(name).search(text)]


def _build_whole_name_pattern(name: str) -> re.Pattern[str]:
    """For a text in small letters. Only a name that starts with __ also counts at the end of a longer one, as __runbook does in tools__runbook."""
    key = re.escape(find_name_key(name))
    if not JOINED_WORDS.search(name):
        before = "" if name.startswith("__") else r"(?<!\w)"
    else:
        before = r"(?:(?<!\w)|__)" if name.startswith("__") else r"(?<!\w)(?:__)?"
    return re.compile(rf"{before}{key}(?!\w)")


def _read_main_names(repo: Path, runner: Runner) -> str:
    """Everything in the files and paths of origin/main that could hold a name, each different piece on a line of its own.

    One search for all of it takes a tenth of a second. With a pattern for each name, git takes 3 seconds for 100 names and a minute for 750.
    """
    pieces = _run_git(["grep", "-I", "-h", "-o", "-E", "-e", PIECE_OF_NAME_CHARACTERS, "origin/main"], repo, runner)
    paths = _run_git(["ls-tree", "-r", "-z", "--name-only", "--full-tree", "origin/main"], repo, runner)
    return "\n".join({*pieces.splitlines(), *paths.split("\0")})


def _run_git(arguments: list[str], repo: Path, runner: Runner) -> str:
    try:
        done = runner(
            ["git", "-C", str(repo), *arguments], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT_S, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NamesSearchError(f"git {arguments[0]}: {type(error).__name__}: {str(error)[-300:]}") from error
    if done.returncode != 0 and not (arguments[0] == "grep" and done.returncode == 1):  # grep: 1 means that it found nothing
        raise NamesSearchError(f"git {arguments[0]} exited {done.returncode}: {(done.stderr or '').strip()[-300:]}")
    return done.stdout


def _drop_escapes(text: str) -> str:
    return text.replace(r"\_", "_")


if __name__ == "__main__":
    print("changed_paragraphs_cold_read: Run the package instead: uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read", file=sys.stderr)
    sys.exit(2)
