"""What a maintenance command prints when its own code can't be imported.

An uncaught exception exits 1, which these commands' systemd units count as a normal run that found something. Exit 2
makes it a failed run, so nn-job-failure-alert reports it.
"""

import json
import sys
from typing import NoReturn


def exit_import_failed(command: str, error: Exception) -> NoReturn:
    reason = f"can't import its own code ({type(error).__name__}: {error}), so it did nothing"
    print(json.dumps({"output_state": "error", "reasons": [reason]}, ensure_ascii=False))
    print(f"{command}: {' '.join(reason.split())}", file=sys.stderr)
    sys.exit(2)
