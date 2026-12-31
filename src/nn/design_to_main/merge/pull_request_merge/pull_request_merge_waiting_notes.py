"""The notes by which merge runs that wait for the same repo's merge lock find each other, so that one test can serve all.

Each run keeps a lock on its own note until it ends, so a note that nobody locks was left by a run that was killed.
"""

from __future__ import annotations

import fcntl
import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class WaitingNote:
    number: int
    head: str
    base: str
    # "waiting"; "alone": its group didn't merge, so it is tested by itself, before the PRs still "waiting"; "merged" or "unknown": what another run's
    # merge call for this PR gave.
    state: str = "waiting"
    # Once another run has made that call: the PRs tested together, the new commit if it merged, and the problem if not.
    group: list[int] = field(default_factory=list)
    merged_sha: str | None = None
    problem: str = ""  # With "unknown": what the author must know and do.

    def write(self, folder: Path) -> None:
        (folder / f"{self.number}.json").write_text(json.dumps(asdict(self)), encoding="utf-8")


def read_waiting_note(folder: Path, number: int) -> WaitingNote | None:
    """The PR's note; None if there is none, or if it is being written at this moment."""
    try:
        return WaitingNote(**json.loads((folder / f"{number}.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None


def is_waiting_note_held(folder: Path, number: int) -> bool:
    try:
        with (folder / f"{number}.json").open() as note:
            fcntl.flock(note, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except FileNotFoundError:
        pass
    return False


@contextmanager
def hold_waiting_note(folder: Path, note: WaitingNote) -> Iterator[bool]:
    """Keep the run's note while it waits and merges; yields False, with no note, if another run for the same PR has one."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{note.number}.json"
    with path.open("a") as held:
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        note.write(folder)
        try:
            yield True
        finally:
            path.unlink(missing_ok=True)


def list_note_numbers(folder: Path) -> list[int]:
    """The PRs that have a note, the one whose note was written first at the front. A note may be left by a run that was killed."""
    since = {}
    for path in folder.glob("*.json"):
        with suppress(FileNotFoundError):  # its run has just ended
            since[int(path.stem)] = path.stat().st_mtime_ns
    return sorted(since, key=since.__getitem__)


def find_first_alone_number(folder: Path) -> int | None:
    """The waiting PR that was marked alone first, whatever its base; None if there is none."""
    for number in list_note_numbers(folder):
        note = read_waiting_note(folder, number)
        if note and note.state == "alone" and is_waiting_note_held(folder, number):
            return number
    return None


def find_waiting_notes(folder: Path, own: WaitingNote) -> list[WaitingNote]:
    """The other runs' PRs that wait to merge into the same base and may be tested as a group, the one that waits longest first."""
    notes = [read_waiting_note(folder, number) for number in list_note_numbers(folder) if number != own.number and is_waiting_note_held(folder, number)]
    return [note for note in notes if note and note.base == own.base and note.state == "waiting"]


if __name__ == "__main__":
    sys.stderr.write("pull_request_merge_waiting_notes: Run the merge tool instead: uv run python -m nn.design_to_main.merge.pull_request_merge\n")
    sys.exit(2)
