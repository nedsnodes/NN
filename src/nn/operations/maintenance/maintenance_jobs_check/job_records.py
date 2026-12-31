"""Read what maintenance's jobs leave behind: one function for each kind of file, which knows everything that its writer can write there.

A file that is missing gives None or an empty list. One that is damaged raises an error that names it.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# This job exits 1 when it has found something. For every other job of the Mac, only 0 is a good end.
MAC_JOB_THAT_EXITS_1 = "com.nedsnodes.nn-instructions-drift-check"


@dataclass(frozen=True)
class LogLine:
    at: datetime
    text: str


@dataclass(frozen=True)
class MacStatus:
    at: datetime | None
    unknown: str | None  # why the Mac couldn't list its jobs
    loaded_jobs: set[str]
    failed_jobs: dict[str, str]  # the exit code of the last run, by job
    pages_fetched: dict[str, datetime]  # the last good fetch of each folder of pages


def read_time(text: str) -> datetime:
    """A time without a zone is in this machine's own, which is the Mac's too."""
    return datetime.fromisoformat(text).astimezone(UTC)


def _read_lines(file: Path) -> list[str]:
    """The Mac's logs also have what ssh and rsync print, which can hold any bytes."""
    return file.read_text(encoding="utf-8", errors="replace").split("\n") if file.exists() else []


def _read_records_backwards(file: Path) -> Iterator[dict[str, Any]]:
    for line in reversed(_read_lines(file)):
        if line.startswith("{"):
            try:
                yield json.loads(line)
            except ValueError as error:
                raise ValueError(f"{file} has a damaged line: {line[:100]} ({error})") from error


def read_last_record(file: Path, *good_states: str) -> dict[str, Any] | None:
    """The last JSON object in a log with one for each run; with good_states, the last one that has such an output_state."""
    return next((record for record in _read_records_backwards(file) if not good_states or record.get("output_state") in good_states), None)


def read_last_run_time(file: Path, *good_states: str) -> datetime | None:
    record = read_last_record(file, *good_states)
    return read_time(record["time"]) if record else None


def read_last_saved_moment(kept_files: Path) -> datetime | None:
    """session_state_save_hook makes moments.jsonl before it saves, and writes to it only after it has saved."""
    statuses = [file.stat() for file in kept_files.glob("session_*/moments.jsonl")]
    return max((datetime.fromtimestamp(status.st_mtime, UTC) for status in statuses if status.st_size), default=None)


def read_last_btrbk_success(log: Path) -> datetime | None:
    """btrbk ends each run with a line "TIME finished RESULT ...", whose result is success only if every snapshot was made."""
    times = [line.split()[0] for line in _read_lines(log) if re.match(r"\S+ finished success\b", line)]
    return read_time(times[-1]) if times else None


def _find_log_lines(log: Path, start: str) -> list[LogLine]:
    """The lines that start like this pattern, whose first group is the time."""
    found = [(line, re.match(start, line)) for line in _read_lines(log)]
    return [LogLine(read_time(match[1]), line) for line, match in found if match]


def read_unconfirmed_alerts(log: Path) -> list[LogLine]:
    """job_failure_alert writes "DATE TIME JOB not told: REASON" when its message was refused, or when it can't tell whether it arrived.

    A later "DATE TIME JOB told" says that somebody has since heard that the job fails, so the lines before it no longer count.
    """
    told = {line.text.split()[2]: line.at for line in _find_log_lines(log, r"(\S+ \S+) \S+ told")}
    missed = _find_log_lines(log, r"(\S+ \S+) \S+ not told")
    return [line for line in missed if (job := line.text.split()[2]) not in told or line.at > told[job]]


def read_save_errors(log: Path) -> list[LogLine]:
    """session_state_save_hook writes "TIME SESSION CALL ERROR". The text of the error can go on over several lines."""
    return _find_log_lines(log, r"(\d{4}-\d\d-\d\dT\S+)")


def read_mac_status(file: Path) -> MacStatus:
    """mac_files_push writes "time: DATE TIME ZONE", "fetched FOLDER: DATE TIME ZONE" for each folder of pages, and below "launchd:" either launchctl's line for each job (PID, exit code, name) or why
    it has none."""
    text = "\n".join(_read_lines(file))
    time = re.search(r"^time: (\S+ \S+)", text, re.MULTILINE)
    unknown = re.search(r"^unknown .*", text, re.MULTILINE)
    jobs = re.findall(r"^\S+\t(\S+)\t(com\.nedsnodes\.\S+)$", text, re.MULTILINE)
    failed = {job: code for code, job in jobs if code != "0" and not (code == "1" and job == MAC_JOB_THAT_EXITS_1)}
    fetched = {folder: read_time(at) for folder, at in re.findall(r"^fetched (\S+): (\S+ \S+)", text, re.MULTILINE)}
    return MacStatus(read_time(time[1]) if time else None, unknown[0] if unknown else None, {job for _, job in jobs}, failed, fetched)


if __name__ == "__main__":
    print("maintenance_jobs_check: Run the package instead: uv run python -m nn.operations.maintenance.maintenance_jobs_check", file=sys.stderr)
    sys.exit(2)
