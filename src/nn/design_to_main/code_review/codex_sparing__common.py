"""How codex's reviews are kept cheap until its weekly limit starts anew: medium effort, short repeat reviews, and none of plain pages.

At CODEX_SPARED_UNTIL the last two end by themselves. Medium effort goes on until CODEX_MEDIUM_EFFORT_UNTIL, except for changes where a fault does lasting
harm: medium finds clearly fewer serious faults (12 at high against 7, on 14 pull requests). In a short repeat review, codex's deciding model looks in one pass only at the changes since codex's
last review of the whole pull request, at codex's own earlier findings, and at those of agy's latest review if that requests changes. It is enough if only
the description has changed since that review, or, once codex has reviewed the whole pull request twice, at most SHORT_REPEAT_MAX_LINES lines.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from nn.design_to_main.code_review.agy_sparing__common import changes_risky_program, is_program

CODEX_SPARED_UNTIL = datetime(2027, 1, 6, 1, 48, tzinfo=UTC)
CODEX_MEDIUM_EFFORT_UNTIL = datetime(2027, 1, 8, 8, 0, tzinfo=UTC)  # 00:00 PST
# Besides RISKY_PATHS of agy: programs whose path says that they delete, send, publish, write to others' pages, or handle keys, rights or backups.
# Only the path counts, because words like send_ stand in most programs. Put a program here that does such a thing and whose path doesn't say so.
LASTING_HARM_WORDS = re.compile(
    r"backup|cloud_copy|delet|sweep|cleanup|trash|send|push|mail|publish|website|from_files_update|page_change|rename_or_move|processes_stop|records_fetch"
    r"|token|secret|credential|sign_in|login|oauth|permission|sudo|(^|[/_])keys?([/_.]|$)|/nn_gdocs/src/",
    re.IGNORECASE,
)
WHOLE_REVIEWS_FIRST = 2  # before a new commit can get a short one: a second whole look finds real faults that the first one missed
SHORT_REPEAT_MAX_LINES = 40  # added and removed, since codex's last review of the whole pull request
SHORT_REPEAT_LINE = re.compile(r"<!-- short_repeat_review since=[0-9a-f]{40} -->")

GhRunner = Callable[[list[str]], bytes]


@dataclass(frozen=True)
class ShortRepeat:
    """What a short repeat review gets besides the usual brief."""

    since: str  # the commit of codex's last review of the whole pull request
    changes: str  # the diff from there to the head, empty if it is the same commit
    earlier_reviews: str  # that review, codex's later ones and an open request by agy, as posted


def is_codex_spared(now: datetime) -> bool:
    return now < CODEX_SPARED_UNTIL


def is_codex_at_medium_effort(now: datetime, changed: list[str] | None) -> bool:
    """changed: the pull request's changed paths, old and new, or None if they can't be read."""
    if now >= CODEX_MEDIUM_EFFORT_UNTIL or changed is None or changes_risky_program(changed):
        return False
    return not any(is_program(path) and LASTING_HARM_WORDS.search(path) for path in changed)


def build_short_repeat_line(since: str) -> str:
    """The line in a posted review that marks it as a short one, so that the next one counts the changes from the last whole review."""
    return f"<!-- short_repeat_review since={since} -->"


def is_short_repeat_body(body: str) -> bool:
    return any(SHORT_REPEAT_LINE.fullmatch(line.strip()) for line in body.splitlines())


def find_short_repeat(gh: GhRunner, repo: str, head: str, earlier: list[tuple[str, str]], agy_request: str | None = None) -> ShortRepeat | None:
    """The short repeat review that is enough for head, or None if codex has to review the whole pull request.

    earlier: the commit and the posted text of each of codex's reviews against the present base branch, oldest first.
    agy_request: the posted text of agy's latest review, if it requests changes."""
    whole = [index for index, (_, body) in enumerate(earlier) if not is_short_repeat_body(body)]
    if not whole:
        return None
    since = earlier[whole[-1]][0]
    changes = ""
    if since != head:  # on the same commit, only what is in dispute has to be settled
        if len(whole) < WHOLE_REVIEWS_FIRST:
            return None
        path = f"repos/{repo}/compare/{since}...{head}"
        compared = json.loads(gh(["api", path]))
        if compared["status"] != "ahead" or sum(file["additions"] + file["deletions"] for file in compared["files"]) > SHORT_REPEAT_MAX_LINES:
            return None
        changes = gh(["api", path, "-H", "Accept: application/vnd.github.diff"]).decode("utf-8", "replace")
    return ShortRepeat(since, changes, "\n\n".join([*(body for _, body in earlier[whole[-1] :]), *([agy_request] if agy_request else [])]))


if __name__ == "__main__":
    print("codex_sparing__common: a library module of codex's reviews; there is nothing to run", file=sys.stderr)
    sys.exit(2)
