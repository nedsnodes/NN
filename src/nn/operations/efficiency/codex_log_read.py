"""Read token and context usage from a Codex session rollout (JSONL).

Codex writes one rollout per session under ~/.codex/sessions/. Each model
response adds a token_count event whose info holds last_token_usage (that
response) and total_token_usage (the session so far), plus
model_context_window. Codex's input_tokens includes cached_input_tokens, so
uncached input = input_tokens - cached_input_tokens - cache_write_input_tokens.

Context filled after a response is that response's input_tokens. Tokens spent
are the last total_token_usage minus the first event's starting point, so a
resumed session counts only what this file recorded. Several token_count
events can repeat one response's usage; context uses them as they come (repeats
don't change start, end or peak) and calls counts token_usage_record entries,
one per response. A compaction is a record of type compacted.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from nn.operations.efficiency.run_record__shared import (
    HarnessLogError,
    HarnessLogReading,
    RunTokens,
    seconds_between,
)


def read_codex_log(path: Path, since: str | None = None) -> HarnessLogReading:
    timestamps: list[str] = []
    filled: list[int] = []
    first_total: dict | None = None
    first_last: dict | None = None
    last_total: dict | None = None
    window: int | None = None
    model = ""
    calls = 0
    compactions = 0
    cutoff = datetime.fromisoformat(since) if since is not None else None
    with path.open(encoding="utf-8") as lines:
        for number, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise HarnessLogError(f"{path}:{number}: not JSON: {exc}") from exc
            stamp = record.get("timestamp")
            if cutoff is not None and (not stamp or datetime.fromisoformat(stamp) < cutoff):
                continue
            if stamp:
                timestamps.append(stamp)
            kind, payload = record.get("type"), record.get("payload") or {}
            if kind == "compacted":
                compactions += 1
            elif kind == "token_usage_record":
                calls += 1
                model = payload.get("model") or model
            elif kind == "turn_context":
                model = model or payload.get("model") or ""
            elif kind == "event_msg" and payload.get("type") == "token_count" and payload.get("info"):
                info = payload["info"]
                last, total = info.get("last_token_usage"), info.get("total_token_usage")
                if not isinstance(last, dict) or not isinstance(total, dict):
                    raise HarnessLogError(f"{path}:{number}: token_count without last_token_usage and total_token_usage")
                if first_total is None:
                    first_total, first_last = total, last
                last_total = total
                filled.append(last.get("input_tokens", 0))
                window = info.get("model_context_window") or window
    if not timestamps:
        raise HarnessLogError(f"{path}: no timestamps{f' at or after {since}' if since else ''}; can't time the session")
    if last_total is None or first_total is None or first_last is None:
        raise HarnessLogError(f"{path}: no token_count events")
    # The first event's total already includes its own response, so start from just before it.
    start = {name: first_total.get(name, 0) - first_last.get(name, 0) for name in first_total}
    spent = {name: last_total.get(name, 0) - start.get(name, 0) for name in last_total}
    cached, written = spent.get("cached_input_tokens", 0), spent.get("cache_write_input_tokens", 0)
    return HarnessLogReading(
        harness="codex",
        model=model,
        started_at=timestamps[0],
        wall_s=seconds_between(timestamps[0], timestamps[-1]),
        calls=calls or len(filled),
        tokens=RunTokens(
            input_uncached=max(spent.get("input_tokens", 0) - cached - written, 0),
            cache_write=written,
            cache_read=cached,
            output=spent.get("output_tokens", 0),
            reasoning=spent.get("reasoning_output_tokens"),
        ),
        filled_start=filled[0],
        filled_end=filled[-1],
        filled_peak=max(filled),
        compactions=compactions,
        window=window,
        source_log=str(path),
    )
