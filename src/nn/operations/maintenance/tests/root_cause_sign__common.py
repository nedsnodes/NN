"""A made-up sign for the tests of recurrence_patterns and of the digest that runs its search."""

import json
from pathlib import Path


def make_sign(sign_id="boom_sign", **fields):
    sign = {
        "id": sign_id,
        "problem": "the boiler bursts",
        "report": "PR 98765",
        "owner": "boiler_manager",
        "fixed": "2026-12-01T00:00:00Z",
        "kinds": ["FAIL"],
        "pattern": "boom",
        "but_not": "",
        "known_case": "2026-11-20T12:00:00Z",
    }
    return {**sign, **fields}


def write_signs(path: Path, *signs) -> Path:
    path.write_text(json.dumps(signs))
    return path


def read_counts(home: Path) -> dict:
    path = home / ".local/state/nn-agents/maintenance_manager/recurrence_patterns_counts.json"
    return json.loads(path.read_text()) if path.exists() else {}
