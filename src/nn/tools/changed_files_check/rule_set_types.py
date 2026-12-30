"""What a rule set of changed_files_check gets and returns.

A rule set is a module with a function judge(changes, file_lookup) that returns its findings. Beside it stands
MODULE__messages.md, with one "## RULE" section for each rule: the rule and why it exists, as the agent reads them.
{NAME} in a section stands for the finding's value of that name. A rule set may import only this module, the standard
library and files of its own folder, and never touches a file. changed_files_check__HLD says how to add one.
"""

from __future__ import annotations

import sys
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Literal, Protocol


@dataclass(frozen=True)
class Change:
    path: str  # relative to the top of the repo, as every path here
    kind: Literal["new", "changed", "moved", "deleted"]
    old_path: str | None = None  # of a moved file


@dataclass(frozen=True)
class Finding:
    path: str  # of a file that exists
    rule: str
    right_path: str | None = None  # only if this path alone can be right
    values: Mapping[str, str] = field(default_factory=dict)  # for the message
    # move needs a right_path. set_aside: the file is surely wrong, although only its maker knows the right path.
    # remind: the finding is about the file's text, not its path.
    action: Literal["move", "set_aside", "tell", "remind"] = "tell"


class FileLookup(Protocol):
    def exists(self, path: str) -> bool: ...

    def read(self, path: str) -> str | None:
        """None for a file that is missing, isn't UTF-8 or is larger than 1 MB."""

    def read_on_main(self, path: str) -> str | None:
        """The same, for main: origin/main as last fetched, or the base commit that check_changes --base got."""


class Judge(Protocol):
    def __call__(self, changes: Collection[Change], file_lookup: FileLookup) -> list[Finding]: ...


if __name__ == "__main__":
    sys.stderr.write("changed_files_check: run the package instead: uv run python -m nn.tools.changed_files_check --help\n")
    sys.exit(2)
