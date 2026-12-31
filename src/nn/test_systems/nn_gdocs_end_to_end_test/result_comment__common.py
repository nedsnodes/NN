"""The comment on a pull request that holds the result of a run: how the command writes it and how pull_request_merge reads it."""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence

NN_GDOCS_CODE = "src/nn/tools/gdocs_tools/nn_gdocs/src/"
CHECK_NAME = "nn_gdocs_end_to_end_test"
COMMAND = f"uv run python -m nn.test_systems.{CHECK_NAME}"
RESULT_LINE = re.compile(rf"{CHECK_NAME}: (success|failure) ([0-9a-f]{{40}})")


def build_result_line(state: str, head: str) -> str:
    return f"{CHECK_NAME}: {state} {head}"


def changes_nn_gdocs(files: Sequence[dict]) -> bool:
    """files as GitHub lists them for a pull request. A renamed file counts by its old path too."""
    return any(path.startswith(NN_GDOCS_CODE) for file in files for path in (file["filename"], file.get("previous_filename") or ""))


def find_result(comments: Sequence[dict], head: str) -> str | None:
    """success or failure from the newest comment whose last line names head, or None. The caller leaves out authors who don't count."""
    for comment in sorted(comments, key=lambda comment: comment["created_at"], reverse=True):
        lines = (comment.get("body") or "").splitlines()
        found = RESULT_LINE.fullmatch(lines[-1]) if lines else None
        if found and found[2] == head:
            return found[1]
    return None


if __name__ == "__main__":
    sys.stderr.write("nn_gdocs_end_to_end_test: run it as a package: uv run python -m nn.test_systems.nn_gdocs_end_to_end_test NUMBER\n")
    sys.exit(2)
