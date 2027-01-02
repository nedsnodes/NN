"""Run nn-gdocs for a program that also asks check_cold_read, whose answer for a doc that is due comes with exit 1."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from nn.common.nn_gdocs_run__common import NnGdocsError, Runner, run_nn_gdocs

DUE_STATES = ("never", "changed", "changed_a_little")
# As in nn-gdocs check_cold_read:
MAX_WORDS_CHANGED = 100  # with more since the last read of the whole doc, it is due for another
MAX_WORDS_UNREAD = 10  # with more words that no reader has seen, the changed paragraphs are due for a read


def run_nn_gdocs_or_check(arguments: Sequence[str], *, account: str, nn_gdocs: Path | None = None, run: Runner = subprocess.run) -> dict[str, Any]:
    """As run_nn_gdocs, but if check_cold_read says that a cold read is due, that is an answer and no error."""
    try:
        return run_nn_gdocs(arguments, account=account, nn_gdocs=nn_gdocs, run=run)
    except NnGdocsError as error:
        if error.exit_code == 1 and error.output and error.output.get("output_state") in DUE_STATES:
            return error.output
        raise


if __name__ == "__main__":
    print("nn_gdocs_check__common: a module for other programs; it has no command.", file=sys.stderr)
    sys.exit(2)
