"""Read token and context usage from a Codex session rollout (JSONL).

Codex writes one rollout per session under ~/.codex/sessions/. Each model
response adds a token_count event whose info holds last_token_usage (that
response) and total_token_usage (the session so far), plus
model_context_window. Codex's input_tokens includes cached_input_tokens, so
uncached input = input_tokens - cached_input_tokens - cache_write_input_tokens.

Context filled after a response is that response's input_tokens. Tokens spent
are the last total_token_usage minus the first event's starting point, so a
resumed session counts only what this file recorded. A total below the one
before it, or below the starting point plus its own response, is an error.
Several token_count events can repeat one response's usage; context uses them
as they come (repeats don't change start, end or peak) and calls counts
token_usage_record entries, one per response. A compaction is a record of type
compacted.
"""

from __future__ import annotations

from pathlib import Path

from nn.operations.efficiency.run_record__common import (
    HarnessLogError,
    HarnessLogReading,
    RunTokens,
    is_before,
    log_count,
    log_wall_seconds,
    parse_since,
    read_log_lines,
)

_COUNTERS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens", "reasoning_output_tokens")
_REASONING = "reasoning_output_tokens"  # optional: None unless every counted usage reports it


def read_codex_log(path: Path, since: str | None = None) -> HarnessLogReading:
    timestamps: list[str] = []
    filled: list[int] = []
    before: dict | None = None  # what the session had spent before its first counted response
    last_total: dict | None = None
    reported: set[str] | None = None  # the numbers this log reports, without reasoning
    has_reasoning = True
    window: int | None = None
    model = ""
    calls = 0
    compactions = 0
    cutoff = parse_since(since)
    for number, record in read_log_lines(path):
        stamp = record.get("timestamp")
        if is_before(stamp, cutoff, f"{path}:{number}"):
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
            for usage in (last, total):
                names = {name for name in _COUNTERS if usage.get(name) is not None}
                has_reasoning = has_reasoning and _REASONING in names
                names.discard(_REASONING)
                if reported is None:
                    reported = names
                elif names != reported:  # a number that is only sometimes there can't be added up
                    raise HarnessLogError(f"{path}:{number}: usage reports {sorted(names)}, but earlier usage {sorted(reported)}")
            last, total = ({name: log_count(usage, name, f"{path}:{number}") for name in _COUNTERS} for usage in (last, total))
            if before is None:
                before = {name: total[name] - last[name] for name in _COUNTERS}  # the total includes this response
            for name in _COUNTERS:
                own_floor = max(before[name], 0) + last[name]  # before is negative if the first total is below its response
                previous = last_total[name] if last_total else 0
                if total[name] < max(own_floor, previous) and (name != _REASONING or has_reasoning):
                    raise HarnessLogError(
                        f"{path}:{number}: total {name} is below the previous total, or what was spent before the first response plus this one"
                    )
            last_total = total
            filled.append(last["input_tokens"])
            window = info.get("model_context_window") or window
    if not timestamps:
        raise HarnessLogError(f"{path}: no timestamps{f' at or after {since}' if since else ''}; can't time the session")
    if last_total is None or before is None:
        raise HarnessLogError(f"{path}: no token_count events")
    spent = {name: last_total[name] - before[name] for name in _COUNTERS}
    cached, written = spent["cached_input_tokens"], spent["cache_write_input_tokens"]
    return HarnessLogReading(
        harness="codex",
        model=model,
        started_at=timestamps[0],
        wall_s=log_wall_seconds(path, timestamps),
        calls=calls or len(filled),
        tokens=RunTokens(
            input_uncached=max(spent["input_tokens"] - cached - written, 0),
            cache_write=written,
            cache_read=cached,
            output=spent["output_tokens"],
            reasoning=spent[_REASONING] if has_reasoning else None,
        ),
        filled_start=filled[0],
        filled_end=filled[-1],
        filled_peak=max(filled),
        compactions=compactions,
        window=window,
        source_log=str(path),
    )
