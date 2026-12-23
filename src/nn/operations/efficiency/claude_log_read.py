"""Read token and context usage from a Claude Code session transcript (JSONL).

Claude Code writes one transcript per session under ~/.claude/projects/. Each
assistant record carries the API usage of its request. One request is written
as several records (one per content block) that share message.id and
requestId, so each request is counted once, using its last record.

Context filled after a request is its whole input: input_tokens +
cache_creation_input_tokens + cache_read_input_tokens. Subagent requests
(isSidechain) have their own context, so they count toward tokens spent but
not toward context. A compaction is a system record with subtype
compact_boundary. The transcript doesn't report the context window, so window
is None; the A/B runner supplies it.

A session forked with --resume <base> --fork-session starts with a copy of the
base session's records. Pass since (the fork's start time) to count only
records at or after it, so the base's priming isn't charged to the fork.
"""

from __future__ import annotations

from pathlib import Path

from nn.operations.efficiency.run_record__shared import (
    HarnessLogError,
    HarnessLogReading,
    RunTokens,
    is_before,
    log_count,
    log_wall_seconds,
    parse_since,
    read_log_lines,
)


def read_claude_log(path: Path, since: str | None = None) -> HarnessLogReading:
    requests: dict[tuple[str, str], dict] = {}
    compactions = 0
    timestamps: list[str] = []
    cutoff = parse_since(since)
    for number, record in read_log_lines(path):
        stamp = record.get("timestamp")
        if is_before(stamp, cutoff, f"{path}:{number}"):
            continue
        if stamp:
            timestamps.append(stamp)
        if record.get("type") == "system" and record.get("subtype") == "compact_boundary":
            compactions += 1
        message = record.get("message")
        if record.get("type") != "assistant" or not isinstance(message, dict) or not isinstance(message.get("usage"), dict) or not message["usage"]:
            continue
        if message.get("model") == "<synthetic>":  # Claude Code's own placeholder after an API error, not a model call
            continue
        key = (message.get("id") or f"line-{number}", record.get("requestId") or "")
        requests[key] = {
            "usage": message["usage"],
            "model": message.get("model") or "",
            "sidechain": bool(record.get("isSidechain")),
            "where": f"{path}:{number}",
        }
    if not timestamps:
        raise HarnessLogError(f"{path}: no timestamps{f' at or after {since}' if since else ''}; can't time the session")
    if not requests:
        raise HarnessLogError(f"{path}: no assistant records with usage")
    totals = {"input": 0, "write": 0, "read": 0, "output": 0, "thinking": 0}
    has_thinking = False
    filled: list[int] = []
    model = ""
    for request in requests.values():
        usage, where = request["usage"], request["where"]
        uncached = log_count(usage, "input_tokens", where)
        write = log_count(usage, "cache_creation_input_tokens", where)
        read = log_count(usage, "cache_read_input_tokens", where)
        totals["input"] += uncached
        totals["write"] += write
        totals["read"] += read
        totals["output"] += log_count(usage, "output_tokens", where)
        details = usage.get("output_tokens_details")
        if isinstance(details, dict) and details.get("thinking_tokens") is not None:
            has_thinking = True
            totals["thinking"] += log_count(details, "thinking_tokens", where)
        if not request["sidechain"]:
            filled.append(uncached + write + read)
            model = request["model"] or model
    if not filled:
        raise HarnessLogError(f"{path}: only subagent requests; no main-session context to measure")
    return HarnessLogReading(
        harness="claude-code",
        model=model,
        started_at=timestamps[0],
        wall_s=log_wall_seconds(path, timestamps),
        calls=len(filled),
        tokens=RunTokens(
            input_uncached=totals["input"],
            cache_write=totals["write"],
            cache_read=totals["read"],
            output=totals["output"],
            reasoning=totals["thinking"] if has_thinking else None,
        ),
        filled_start=filled[0],
        filled_end=filled[-1],
        filled_peak=max(filled),
        compactions=compactions,
        window=None,
        source_log=str(path),
    )
