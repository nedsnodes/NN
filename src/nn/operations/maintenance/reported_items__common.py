"""How maintenance's jobs remember what they have reported, so that they don't report it again too soon: a JSON file of keys and times."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path


def read_reported_items(path: Path, now: datetime, keep: timedelta) -> dict[str, str]:
    """The key of each reported item and when it was reported (ISO 8601), without those reported keep ago or earlier."""
    if not path.exists():
        return {}
    start_fresh = "delete it to start fresh (what it holds may be reported once more)"
    try:
        reported = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise ValueError(f"{path} is not valid JSON ({error}); {start_fresh}") from error
    if not isinstance(reported, dict):
        raise TypeError(f"{path} is not a JSON object; {start_fresh}")
    return {key: when for key, when in reported.items() if now - datetime.fromisoformat(when) < keep}
