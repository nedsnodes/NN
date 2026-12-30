"""How often agents read each doc, by the counts that skill_mini_agent_doc_use_summary makes each week. The jobs of prose_review take the most read docs first."""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

USE_COUNTS_FOLDER = Path(".local/state/NN_logs/operations/skill_mini_agent_doc_uses")  # in the home folder
_WEEK_FILE = re.compile(r"(\d{4}-\d\d-\d\d)_to_(\d{4}-\d\d-\d\d)\.json")


class DocUseCountsError(Exception):
    """The counts are missing or can't be read; the message says which."""


def read_doc_use_counts(home: Path) -> dict[str, int]:
    """How often agents read each doc in the last two weeks that were counted, by the doc's title."""

    def is_week(file: Path) -> bool:
        dates = _WEEK_FILE.fullmatch(file.name)
        return dates is not None and date.fromisoformat(dates[2]) - date.fromisoformat(dates[1]) == timedelta(days=7)

    folder = home / USE_COUNTS_FOLDER
    files = sorted(filter(is_week, folder.glob("*.json")))[-2:]
    if not files:
        raise DocUseCountsError(f"{folder} has no file for a week")
    counts: Counter[str] = Counter()
    for file in files:
        try:
            counts.update({title: doc["uses"] for title, doc in json.loads(file.read_text(encoding="utf-8"))["summary"]["doc"].items()})
        except (OSError, ValueError, LookupError, TypeError, AttributeError) as error:
            raise DocUseCountsError(f"{file} can't be read: {type(error).__name__}: {error}") from error
    return counts


if __name__ == "__main__":
    print("doc_use_counts__common is a module for other programs; it has no command.", file=sys.stderr)
    sys.exit(2)
