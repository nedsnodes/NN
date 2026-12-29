"""Read token and context usage from a Claude Code session transcript (JSONL).

Claude Code writes one transcript per session under ~/.claude/projects/. Each
assistant record carries the API usage of its request. One request is written
as several records (one per content block) that share message.id and
requestId, so each request is counted once, using its last record.

Context filled after a request is its whole input: input_tokens +
cache_creation_input_tokens + cache_read_input_tokens. When the agent calls
the advisor tool, one record holds several requests, listed in
usage.iterations: the main model's (type "message"), which the record's own
counts add up, and the advisor's, which they leave out. The advisor's count
toward tokens spent, and the context is that of the main model's last one.

Subagent requests (isSidechain) have their own context, so they count toward
tokens spent but not toward context. Claude Code keeps them in files of their own, in a folder
beside the transcript (SESSION-ID/subagents/, at any depth); older versions
wrote them in the transcript itself. A forked subagent's file repeats a request
of its parent, which is counted once, as the parent's. A compaction is a
system record with subtype compact_boundary. The transcript doesn't report the
context window, so window is None; the A/B runner supplies it.
"""

from __future__ import annotations

from pathlib import Path

from nn.common.claude_api_price__common import list_extra_requests
from nn.operations.efficiency.run_record__common import (
    HarnessLogError,
    HarnessLogReading,
    RunTokens,
    log_count,
    log_wall_seconds,
    read_log_lines,
)


def read_claude_transcript_usage(path: Path) -> HarnessLogReading:
    requests: dict[tuple[str, str], dict] = {}
    compactions = 0
    timestamps: list[str] = []
    for number, record in read_log_lines(path):
        where = f"{path}:{number}"
        if record.get("timestamp"):
            timestamps.append(record["timestamp"])
        if record.get("type") == "system" and record.get("subtype") == "compact_boundary":
            compactions += 1
        request = _usage_request(record, where)
        if request:
            requests[_request_key(record, where)] = request
    main_keys = set(requests)
    for subagent_log in sorted(path.with_suffix("").glob("subagents/**/agent-*.jsonl")):
        for number, record in read_log_lines(subagent_log):
            where = f"{subagent_log}:{number}"
            request = _usage_request(record, where)
            key = _request_key(record, where)
            if request and key not in main_keys:
                requests[key] = request | {"sidechain": True}
    if not timestamps:
        raise HarnessLogError(f"{path}: no timestamps; can't time the session")
    if not requests:
        raise HarnessLogError(f"{path}: no assistant records with usage")
    totals = {"input": 0, "write": 0, "read": 0, "output": 0, "thinking": 0}
    has_thinking = False
    filled: list[int] = []
    model = ""
    for request in requests.values():
        usage, where = request["usage"], request["where"]
        for spent in [usage, *(extra for _, extra in list_extra_requests(request["model"], usage))]:
            totals["input"] += log_count(spent, "input_tokens", where)
            totals["write"] += log_count(spent, "cache_creation_input_tokens", where)
            totals["read"] += log_count(spent, "cache_read_input_tokens", where)
            totals["output"] += log_count(spent, "output_tokens", where)
        details = usage.get("output_tokens_details")
        if isinstance(details, dict) and details.get("thinking_tokens") is not None:
            has_thinking = True
            totals["thinking"] += log_count(details, "thinking_tokens", where)
        if not request["sidechain"]:
            filled.append(_context_filled(usage, where))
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


def _context_filled(usage: dict, where: str) -> int:
    main_requests = [entry for entry in usage.get("iterations") or [] if entry.get("type") == "message"]
    last = main_requests[-1] if len(main_requests) > 1 else usage
    return sum(log_count(last, key, where) for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))


def _usage_request(record: dict, where: str) -> dict | None:
    """The usage of a model request, or None if the record isn't one."""
    message = record.get("message")
    if record.get("type") != "assistant" or not isinstance(message, dict) or not isinstance(message.get("usage"), dict) or not message["usage"]:
        return None
    if message.get("model") == "<synthetic>":  # Claude Code's own placeholder after an API error, not a model call
        return None
    return {
        "usage": message["usage"],
        "model": message.get("model") or "",
        "sidechain": bool(record.get("isSidechain")),
        "where": where,
    }


def _request_key(record: dict, where: str) -> tuple[str, str]:
    message = record.get("message")
    message_id = message.get("id") if isinstance(message, dict) else None
    return (message_id or where, record.get("requestId") or "")
