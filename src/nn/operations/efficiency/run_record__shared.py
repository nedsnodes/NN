"""The run record every efficiency node reads and writes: one A/B benchmark run.

Defined in NN Token and Context Efficiency HLD, section 4. Each harness's log
reader (claude_log_read, codex_log_read, agy_log_read) fills tokens and context
from that harness's own logs, never from the agent's report; the A/B runner
fills the rest. Records are stored one JSON object per line (JSONL).

parse_run_record raises RunRecordError naming the field when a record is
malformed, so a bad line in a results file stops the report loudly instead of
skewing it.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

RUN_HARNESSES = ("claude-code", "codex", "agy")
RUN_STATUSES = ("ok", "timed_out", "error")


class RunRecordError(ValueError):
    """A run record is missing a field or holds a value of the wrong kind."""


@dataclass(frozen=True)
class RunTokens:
    input_uncached: int
    cache_write: int
    cache_read: int
    output: int
    reasoning: int | None = None  # None when the harness log doesn't report it


@dataclass(frozen=True)
class RunContext:
    filled_start: int
    filled_end: int
    filled_peak: int
    window: int
    compactions: int = 0

    @property
    def growth(self) -> int:
        return self.filled_end - self.filled_start

    @property
    def fraction_end(self) -> float:
        return self.filled_end / self.window


@dataclass(frozen=True)
class RunQuality:
    measure: str
    value: float | None  # None when the run failed before it could be scored


@dataclass(frozen=True)
class RunRecord:
    harness: str
    model: str
    effort: str
    variant: str
    task_id: str
    run_index: int
    started_at: str
    wall_s: float
    turns: int
    status: str
    tokens: RunTokens
    context: RunContext
    quality: RunQuality
    source_log: str
    error: str | None = None
    cost_usd: float | None = None
    prereq_sha256: str | None = None
    inter_call_elapsed_s: float | None = None

    def to_json(self) -> dict:
        return asdict(self)


def parse_run_record(data: dict) -> RunRecord:
    """Build a RunRecord from one decoded JSON object, checking every field."""
    if not isinstance(data, dict):
        raise RunRecordError(f"run record must be a JSON object, got {type(data).__name__}")
    harness = _field(data, "harness", str)
    if harness not in RUN_HARNESSES:
        raise RunRecordError(f"harness must be one of {', '.join(RUN_HARNESSES)}, got {harness!r}")
    status = _field(data, "status", str)
    if status not in RUN_STATUSES:
        raise RunRecordError(f"status must be one of {', '.join(RUN_STATUSES)}, got {status!r}")
    tokens = _field(data, "tokens", dict)
    context = _field(data, "context", dict)
    quality = _field(data, "quality", dict)
    record = RunRecord(
        harness=harness,
        model=_field(data, "model", str),
        effort=_field(data, "effort", str),
        variant=_field(data, "variant", str),
        task_id=_field(data, "task_id", str),
        run_index=_count(data, "run_index"),
        started_at=_field(data, "started_at", str),
        wall_s=_number(data, "wall_s"),
        turns=_count(data, "turns"),
        status=status,
        tokens=RunTokens(
            input_uncached=_count(tokens, "input_uncached", "tokens."),
            cache_write=_count(tokens, "cache_write", "tokens."),
            cache_read=_count(tokens, "cache_read", "tokens."),
            output=_count(tokens, "output", "tokens."),
            reasoning=_count(tokens, "reasoning", "tokens.", optional=True),
        ),
        context=RunContext(
            filled_start=_count(context, "filled_start", "context."),
            filled_end=_count(context, "filled_end", "context."),
            filled_peak=_count(context, "filled_peak", "context."),
            window=_count(context, "window", "context."),
            compactions=_count(context, "compactions", "context."),
        ),
        quality=RunQuality(
            measure=_field(quality, "measure", str, "quality."),
            value=_number(quality, "value", "quality.", optional=True),
        ),
        source_log=_field(data, "source_log", str),
        error=_field(data, "error", str, optional=True),
        cost_usd=_number(data, "cost_usd", optional=True),
        prereq_sha256=_field(data, "prereq_sha256", str, optional=True),
        inter_call_elapsed_s=_number(data, "inter_call_elapsed_s", optional=True),
    )
    if record.context.window <= 0:
        raise RunRecordError("context.window must be positive")
    if record.context.filled_peak < max(record.context.filled_start, record.context.filled_end):
        raise RunRecordError("context.filled_peak is below filled_start or filled_end")
    if record.status == "ok" and record.error:
        raise RunRecordError("status is ok but error is set")
    if record.status != "ok" and not record.error:
        raise RunRecordError(f"status is {record.status} but error is empty; say what went wrong")
    return record


def read_run_records(path: Path) -> Iterator[RunRecord]:
    """Yield the records in a JSONL file; a bad line raises RunRecordError with its line number."""
    with path.open("rb") as lines:
        for number, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                yield parse_run_record(json.loads(line.decode("utf-8")))
            except (UnicodeDecodeError, json.JSONDecodeError, RunRecordError) as exc:
                raise RunRecordError(f"{path}:{number}: {exc}") from exc


def write_run_records(path: Path, records: Iterable[RunRecord]) -> None:
    """Append records to a JSONL file, one per line."""
    with path.open("a", encoding="utf-8") as out:
        for record in records:
            out.write(json.dumps(record.to_json(), sort_keys=True) + "\n")


def _field(data: dict, name: str, kind: type, where: str = "", optional: bool = False):
    value = data.get(name)
    if value is None:
        if optional:
            return None
        raise RunRecordError(f"{where}{name} is missing")
    if not isinstance(value, kind) or (kind is not bool and isinstance(value, bool)):
        raise RunRecordError(f"{where}{name} must be {kind.__name__}, got {type(value).__name__}")
    return value


def _count(data: dict, name: str, where: str = "", optional: bool = False) -> int | None:
    value = _field(data, name, int, where, optional)
    if value is not None and value < 0:
        raise RunRecordError(f"{where}{name} must not be negative, got {value}")
    return value


def is_number_from_0(value: object) -> bool:
    """Whether value is an int or float, 0 or more, that fits in a finite float; true and false are not numbers."""
    try:
        return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value) and value >= 0
    except OverflowError:  # an int too large for a float
        return False


def _number(data: dict, name: str, where: str = "", optional: bool = False) -> float | None:
    value = data.get(name)
    if value is None:
        if optional:
            return None
        raise RunRecordError(f"{where}{name} is missing")
    if not is_number_from_0(value):
        raise RunRecordError(f"{where}{name} must be a finite number, 0 or more, got {value!r}")
    return float(value)


@dataclass(frozen=True)
class HarnessLogReading:
    """What one harness log says about one session: the part of a RunRecord a log reader fills.

    Every log reader (claude_log_read, codex_log_read, agy_log_read) returns one,
    so the A/B runner treats all harnesses the same way.
    """

    harness: str
    model: str
    started_at: str
    wall_s: float
    calls: int  # model calls (API requests) in the main session, subagents excluded
    tokens: RunTokens  # everything the session spent, subagents included
    filled_start: int  # context after the first call
    filled_end: int  # context after the last call
    filled_peak: int
    compactions: int
    window: int | None  # the context window, when the log reports it
    source_log: str


class HarnessLogError(ValueError):
    """A harness log has no usable usage data, or its records don't have the expected shape."""


def read_log_lines(path: Path) -> Iterator[tuple[int, dict]]:
    """Yield (line number, record) for each non-blank line; raise HarnessLogError if the file or a line can't be read."""
    try:
        with path.open(encoding="utf-8") as lines:
            for number, line in enumerate(lines, start=1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise HarnessLogError(f"{path}:{number}: not JSON: {exc}") from exc
                if not isinstance(record, dict):
                    raise HarnessLogError(f"{path}:{number}: expected JSON object, got {type(record).__name__}")
                yield number, record
    except (OSError, UnicodeDecodeError) as exc:
        raise HarnessLogError(f"{path}: could not read log: {exc}") from exc


def parse_since(since: str | None) -> datetime | None:
    """The since cutoff as a time; raise ValueError if it isn't ISO 8601 with a time zone."""
    if since is None:
        return None
    cutoff = datetime.fromisoformat(since)
    if cutoff.tzinfo is None:
        raise ValueError(f"since must have a time zone, got {since!r}")
    return cutoff


def log_count(usage: dict, name: str, where: str) -> int:
    """A usage number from a claude or codex log: 0 if missing or null; raise HarnessLogError if it isn't a count."""
    value = usage.get(name)
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise HarnessLogError(f"{where}: {name} must be a non-negative int, got {value!r}")
    return value


def is_before(stamp: str | None, cutoff: datetime | None, where: str) -> bool:
    """Whether a record is excluded by a since cutoff; a record without a time is."""
    if cutoff is None:
        return False
    if not stamp:
        return True
    try:
        return datetime.fromisoformat(stamp) < cutoff
    except (TypeError, ValueError) as exc:
        raise HarnessLogError(f"{where}: invalid timestamp: {exc}") from exc


def log_wall_seconds(path: Path, timestamps: list[str]) -> float:
    """Seconds from the first timestamp to the last; raise HarnessLogError if either isn't valid or the last is earlier."""
    try:
        seconds = seconds_between(timestamps[0], timestamps[-1])
    except (TypeError, ValueError) as exc:
        raise HarnessLogError(f"{path}: invalid timestamp: {exc}") from exc
    if seconds < 0:
        raise HarnessLogError(f"{path}: timestamps go backward ({timestamps[0]} -> {timestamps[-1]})")
    return seconds


def seconds_between(start: str, end: str) -> float:
    """Seconds from one ISO 8601 timestamp to another (a trailing Z means UTC)."""

    def parse(stamp: str) -> datetime:
        return datetime.fromisoformat(stamp)

    return (parse(end) - parse(start)).total_seconds()
