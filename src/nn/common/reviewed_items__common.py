"""How a job that reviews many items remembers what it reviewed, so that it reviews only what is due, and less often while it finds nothing.

The rule is in maintenance__AA, "Review Only What Is Due". The record is a file of JSON lines that only grows, one line for each review and for each round's result.
So a run that is cut off loses nothing that it wrote, and an owner can settle a round's result while another run goes on.
A round is one run that reviewed items. The job keeps two runs of its own from going at the same time.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal, get_args

from nn.common.json_file__common import append_json_line

WhyDue = Literal["new", "content_changed", "check_changed"]
# found: something worth fixing, also in a round that was cut off. empty: nothing, in a whole round. cut_off: nothing yet, when the round was cut off.
# open: not known yet, for example until the owners say which findings they take.
RoundResult = Literal["found", "empty", "cut_off", "open"]
LONGEST_WAIT = timedelta(days=30)


@dataclass(frozen=True)
class Review:
    """The last review of an item."""

    at: datetime
    content_hash: str
    check_version: int
    result: Any


@dataclass(frozen=True)
class Round:
    ended_at: datetime
    result: RoundResult


def hash_content(*texts: str) -> str:
    """One hash of the item's own text and of every text that it depends on, in this order."""
    return hashlib.sha256(json.dumps(texts).encode("ascii")).hexdigest()


class ReviewedItems:
    """The record in one file, as it was when this object was made, with what this object added since."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.reviews: dict[str, Review] = {}  # by item
        self.rounds: dict[str, Round] = {}  # by ID, in the order in which they were first written down
        # split, not splitlines: only a line feed ends a line
        for number, line in enumerate(path.read_text(encoding="utf-8").split("\n") if path.exists() else [], start=1):
            if line:
                try:
                    self._take_in(json.loads(line))
                except (ValueError, KeyError, TypeError) as error:
                    raise ValueError(f"{path}, line {number}, can't be read ({type(error).__name__}: {error}); correct or delete that line") from error

    def why_due(self, item: str, content_hash: str, check_version: int) -> WhyDue | None:
        """Why the item must be reviewed, or None if it needn't be. A job can pass a higher check_version for only some of its items."""
        review = self.reviews.get(item)
        if review is None:
            return "new"
        if review.content_hash != content_hash:
            return "content_changed"
        return "check_changed" if review.check_version < check_version else None

    def add_review(self, item: str, content_hash: str, check_version: int, result: Any, at: datetime) -> None:
        """Write the review down at once, so that it isn't lost if the round is cut off. result is anything that JSON can hold."""
        self._add({"item": item, "at": _to_text(at), "content_hash": content_hash, "check_version": check_version, "result": result})

    def set_round_result(self, round_id: str, result: RoundResult, at: datetime) -> None:
        """Write down how a round ended. For a round that is already there, this only replaces the result: its time and its place stay."""
        if result not in get_args(RoundResult):
            raise ValueError(f"a round's result is one of {', '.join(get_args(RoundResult))}, not {result!r}")
        self._add({"round": round_id, "at": _to_text(at), "result": result})

    def count_empty_rounds(self) -> int:
        """The empty rounds since the last one that found something. Rounds that were cut off or are open neither count nor start the count again."""
        count = 0
        for past in self.rounds.values():
            count = 0 if past.result == "found" else count + (past.result == "empty")
        return count

    def find_next_round_time(self, *, shortest_wait: timedelta, first_wait: timedelta, longest_wait: timedelta = LONGEST_WAIT) -> datetime | None:
        """When the wait since the last round is over, or None before the first round. An empty round doubles the wait, and a find halves it.
        It goes through all rounds again each time, so a round whose result is settled late still counts at its place."""
        if not self.rounds:
            return None
        wait = first_wait
        for past in self.rounds.values():
            if past.result == "empty":
                wait = min(wait * 2, longest_wait)
            elif past.result == "found":
                wait = max(wait / 2, shortest_wait)
        return max(past.ended_at for past in self.rounds.values()) + wait

    def _add(self, record: dict[str, Any]) -> None:
        append_json_line(self.path, record)
        self._take_in(record)

    def _take_in(self, record: dict[str, Any]) -> None:
        at = datetime.fromisoformat(record["at"])
        if "item" in record:
            self.reviews[record["item"]] = Review(at, record["content_hash"], record["check_version"], record["result"])
        else:
            earlier = self.rounds.get(record["round"])
            self.rounds[record["round"]] = Round(earlier.ended_at if earlier else at, record["result"])


def _to_text(at: datetime) -> str:
    if at.tzinfo is None:
        raise ValueError("the time needs a time zone, such as datetime.now(UTC)")
    return at.isoformat()
