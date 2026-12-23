"""Read an Antigravity (agy) session log into a HarnessLogReading.

Supports both agy log formats (NN Token and Context Efficiency HLD, section 3):
  1. Interactive transcript JSONL (`transcript.jsonl` under
     `~/.gemini/antigravity/brain/<conv-id>/.system_generated/logs/`):
     each `PLANNER_RESPONSE` record carries `model`, `created_at`, `input_tokens`
     (uncached only), `cache_read_tokens`, and `output_tokens`; each `CHECKPOINT`
     record marks one context compaction. Thinking tokens are not broken out in
     transcript.jsonl, so `tokens.reasoning` is `None`.
  2. Headless `agy --output-format stream-json` NDJSON logs:
     `init` names the model, `step_update` (`step_type="agent_response"`,
     `state="DONE"`) gives per-call usage, and `result` gives final `status`,
     `duration_seconds`, `num_turns`, and aggregate `usage` including
     `thinking_tokens` (mapped to `tokens.reasoning`).

Critical agy accounting invariant (verified 2026-12-08): in both formats,
`input_tokens` ALREADY excludes `cache_read_tokens`, so a call's context filled
is `input_tokens + cache_read_tokens`. Neither format emits the model's context
window size, so `window` is `None` (filled from the model table by the runner or
report).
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


def read_agy_log(path: Path, since: str | None = None, *, started_at: str = "") -> HarnessLogReading:
    """Read an agy transcript.jsonl or stream-json NDJSON log into a HarnessLogReading.

    When `since` (ISO-8601 timestamp) is given for a `transcript.jsonl` log,
    only records with `created_at >= since` are counted (stream-json logs do
    not carry per-event timestamps and ignore `since`).

    Raises HarnessLogError naming `path` (and line number on malformed JSON or
    invalid fields) when the log has no usable usage data or reports an error.
    """
    records = _load_jsonl(path)
    if not records:
        raise HarnessLogError(f"{path}: log is empty")

    has_event = any("event" in rec for _, rec in records)
    has_type = any("type" in rec for _, rec in records)
    if has_event and has_type:
        raise HarnessLogError(f"{path}: mixed stream-json ('event') and transcript ('type') records")
    if has_event:
        return _read_stream_json(path, records, started_at=started_at)
    if has_type:
        return _read_transcript(path, records, since=since)
    raise HarnessLogError(f"{path}: unrecognized agy log format (expected 'type' or 'event' records)")


def _load_jsonl(path: Path) -> list[tuple[int, dict]]:
    try:
        raw_lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise HarnessLogError(f"{path}: could not read log: {exc}") from exc

    records: list[tuple[int, dict]] = []
    for line_no, line in enumerate(raw_lines, start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise HarnessLogError(f"{path}:{line_no}: invalid JSON: {exc}") from exc
        if not isinstance(obj, dict):
            raise HarnessLogError(f"{path}:{line_no}: expected JSON object, got {type(obj).__name__}")
        records.append((line_no, obj))
    return records


def _read_transcript(path: Path, records: list[tuple[int, dict]], *, since: str | None = None) -> HarnessLogReading:
    timestamps: list[str] = []
    compactions = 0
    calls = 0
    input_uncached = 0
    cache_read = 0
    output = 0
    filled_values: list[int] = []
    model = ""
    cutoff = datetime.fromisoformat(since) if since is not None else None

    for line_no, rec in records:
        stamp = rec.get("created_at")
        clean_stamp = stamp.strip() if isinstance(stamp, str) and stamp.strip() else ""
        if cutoff is not None:
            if not clean_stamp:
                continue
            try:
                if datetime.fromisoformat(clean_stamp) < cutoff:
                    continue
            except (TypeError, ValueError) as exc:
                raise HarnessLogError(f"{path}:{line_no}: invalid created_at timestamp: {exc}") from exc
        if clean_stamp:
            timestamps.append(clean_stamp)

        rec_type = rec.get("type")
        if rec_type == "CHECKPOINT":
            compactions += 1
            continue
        if rec_type != "PLANNER_RESPONSE":
            continue

        step_model = rec.get("model")
        if not isinstance(step_model, str) or not step_model.strip():
            raise HarnessLogError(f"{path}:{line_no}: PLANNER_RESPONSE missing model")
        model = step_model.strip()

        step_in = _require_nonneg_int(rec, "input_tokens", path, line_no)
        step_cache = _require_nonneg_int(rec, "cache_read_tokens", path, line_no)
        step_out = _require_nonneg_int(rec, "output_tokens", path, line_no)

        calls += 1
        input_uncached += step_in
        cache_read += step_cache
        output += step_out
        filled_values.append(step_in + step_cache)

    if calls == 0:
        raise HarnessLogError(f"{path}: no PLANNER_RESPONSE usage records found")
    if not timestamps:
        raise HarnessLogError(f"{path}: no created_at timestamps found")

    try:
        wall_s = seconds_between(timestamps[0], timestamps[-1])
    except (TypeError, ValueError) as exc:
        raise HarnessLogError(f"{path}: invalid created_at timestamp: {exc}") from exc
    if wall_s < 0:
        raise HarnessLogError(f"{path}: timestamps go backward ({timestamps[0]} -> {timestamps[-1]})")

    return HarnessLogReading(
        harness="agy",
        model=model,
        started_at=timestamps[0],
        wall_s=round(wall_s, 3),
        calls=calls,
        tokens=RunTokens(
            input_uncached=input_uncached,
            cache_write=0,
            cache_read=cache_read,
            output=output,
            reasoning=None,
        ),
        filled_start=filled_values[0],
        filled_end=filled_values[-1],
        filled_peak=max(filled_values),
        compactions=compactions,
        window=None,
        source_log=str(path),
    )


def _read_stream_json(path: Path, records: list[tuple[int, dict]], *, started_at: str) -> HarnessLogReading:
    model = ""
    step_calls: list[tuple[int, int, int, int | None]] = []  # (in_unc, cache_rd, out, think)
    result_obj: dict | None = None
    result_line = 0

    for line_no, rec in records:
        event = rec.get("event")
        if event == "init":
            init_data = rec.get("init")
            if isinstance(init_data, dict) and isinstance(init_data.get("model"), str):
                model = init_data["model"].strip()
        elif event == "step_update":
            upd = rec.get("step_update")
            if isinstance(upd, dict) and upd.get("step_type") == "agent_response" and upd.get("state") == "DONE" and isinstance(upd.get("usage"), dict):
                usage = upd["usage"]
                step_calls.append(
                    (
                        _require_nonneg_int(usage, "input_tokens", path, line_no),
                        _require_nonneg_int(usage, "cache_read_tokens", path, line_no),
                        _require_nonneg_int(usage, "output_tokens", path, line_no),
                        _optional_nonneg_int(usage, "thinking_tokens", path, line_no),
                    )
                )
        elif event == "result":
            res = rec.get("result")
            if not isinstance(res, dict):
                raise HarnessLogError(f"{path}:{line_no}: result event missing object body")
            result_obj = res
            result_line = line_no

    if result_obj is None:
        raise HarnessLogError(f"{path}: stream-json log has no result event")

    status = result_obj.get("status")
    if status != "SUCCESS":
        err = result_obj.get("error") or f"status={status!r}"
        raise HarnessLogError(f"{path}:{result_line}: agy run failed: {err}")

    if not model:
        res_model = result_obj.get("model")
        if isinstance(res_model, str) and res_model.strip():
            model = res_model.strip()
        else:
            raise HarnessLogError(f"{path}: stream-json log missing model (no init.model)")

    usage = result_obj.get("usage")
    if not isinstance(usage, dict):
        raise HarnessLogError(f"{path}:{result_line}: result missing usage object")

    res_in = _require_nonneg_int(usage, "input_tokens", path, result_line)
    res_cache = _require_nonneg_int(usage, "cache_read_tokens", path, result_line)
    res_out = _require_nonneg_int(usage, "output_tokens", path, result_line)
    res_think = _optional_nonneg_int(usage, "thinking_tokens", path, result_line)

    dur = result_obj.get("duration_seconds")
    if isinstance(dur, bool) or not isinstance(dur, int | float) or dur < 0:
        raise HarnessLogError(f"{path}:{result_line}: result.duration_seconds must be a non-negative number")

    if step_calls:
        calls = len(step_calls)
        filled_values = [u_in + u_cache for u_in, u_cache, _, _ in step_calls]
        total_in = sum(u_in for u_in, _, _, _ in step_calls)
        total_cache = sum(u_cache for _, u_cache, _, _ in step_calls)
        total_out = sum(u_out for _, _, u_out, _ in step_calls)
        think_vals = [t for _, _, _, t in step_calls if t is not None]
        reasoning: int | None = sum(think_vals) if len(think_vals) == len(step_calls) else res_think
    else:
        num_turns = result_obj.get("num_turns")
        if num_turns is not None:
            if isinstance(num_turns, bool) or not isinstance(num_turns, int) or num_turns <= 0:
                raise HarnessLogError(f"{path}:{result_line}: result.num_turns must be a positive int")
            calls = num_turns
        else:
            calls = 1
        filled_values = [res_in + res_cache]
        total_in, total_cache, total_out, reasoning = res_in, res_cache, res_out, res_think

    return HarnessLogReading(
        harness="agy",
        model=model,
        started_at=started_at,
        wall_s=round(float(dur), 3),
        calls=calls,
        tokens=RunTokens(
            input_uncached=total_in,
            cache_write=0,
            cache_read=total_cache,
            output=total_out,
            reasoning=reasoning,
        ),
        filled_start=filled_values[0],
        filled_end=filled_values[-1],
        filled_peak=max(filled_values),
        compactions=0,
        window=None,
        source_log=str(path),
    )


def _require_nonneg_int(obj: dict, key: str, path: Path, line_no: int) -> int:
    val = obj.get(key)
    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
        raise HarnessLogError(f"{path}:{line_no}: {key} must be a non-negative int, got {val!r}")
    return val


def _optional_nonneg_int(obj: dict, key: str, path: Path, line_no: int) -> int | None:
    if key not in obj or obj[key] is None:
        return None
    return _require_nonneg_int(obj, key, path, line_no)
