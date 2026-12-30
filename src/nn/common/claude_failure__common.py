"""Why a headless claude (claude -p) failed, in its own words, for the program that ran it.

claude can print a mere note on stderr while the cause stands in its JSON, so stderr counts only if the JSON gives no cause.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

CLAUDE_FAILURE_MAX_CHARACTERS = 300


def find_claude_own_words(output: Mapping[str, Any]) -> str:
    """What claude says in its JSON output or, with stream-json, in its line of type result: its result or, without one, its errors. "" if it says nothing."""
    result, errors = output.get("result"), output.get("errors")
    said = result.strip() if isinstance(result, str) else ""
    return said or "; ".join(map(str, errors if isinstance(errors, list) else [])).strip()


def describe_claude_failure(stdout: str, stderr: str) -> str:
    """The beginning of what claude --output-format json said about its failure."""
    try:
        output = json.loads(stdout)
    except ValueError:
        output = None
    said = find_claude_own_words(output) if isinstance(output, dict) else ""
    said = said or "".join(stderr.strip().splitlines()[-1:]) or stdout.strip()
    return said[:CLAUDE_FAILURE_MAX_CHARACTERS] or "claude said nothing"
