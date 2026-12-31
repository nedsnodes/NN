"""Start the readers of changed_paragraphs_cold_read, and drop those that nobody waits for."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    JobRunner,
    MiniAgentContextPack,
    MiniAgentSetup,
    run_job_in_empty_folder,
    run_mini_agent_job,
)
from nn.pinfo.prose_review.cold_read.run_cold_read.reader_jobs import usable_findings

READERS_AT_ONCE = 10
TRIES_PER_READER = 2


@dataclass(frozen=True)
class Reader:
    """What one reader is started with. read_findings gives the findings of its answer, or None if they aren't usable."""

    setup: MiniAgentSetup
    pack: MiniAgentContextPack
    brief: str
    read_findings: Callable[[dict[str, Any]], list[dict[str, Any]] | None] = usable_findings


@dataclass(frozen=True)
class ReaderResult:
    findings: list[dict[str, Any]] | None  # None if the reader failed or was dropped
    why_failed: str
    calls: tuple[dict[str, Any], ...]  # the answer record of each try
    is_dropped: bool = False

    @property
    def cost_usd(self) -> float:
        return sum(call.get("cost_usd") or 0.0 for call in self.calls)


def ask_reader(reader: Reader, job_runner: JobRunner, pack_dir: Path, tries: int = TRIES_PER_READER) -> ReaderResult:
    why, calls = "", []
    for _ in range(tries):
        record = run_job_in_empty_folder(
            job_runner, reader.setup, reader.pack, reader.brief, pack_dir=pack_dir, folder_prefix="nn_changed_paragraphs_cold_read_"
        )
        calls.append(record)
        if record.get("output_state") == "unparsed_answer":
            why = "its reply held no JSON object with an output_state"
        elif record.get("output_state") != "answered":
            why = "; ".join(record.get("reasons") or []) or f"it ended as {record.get('output_state')}"
        elif record["answer"].get("output_state") != "answered":
            why = f"its answer has output_state {record['answer'].get('output_state')}, not answered"
        elif (findings := reader.read_findings(record["answer"])) is None:
            why = "its answer has no list of findings that each have what its prompt asks for"
        else:
            return ReaderResult(findings, "", tuple(calls))
    return ReaderResult(None, why, tuple(calls))


class EndableRuns:
    """Its run stands in for subprocess.run, and end kills all programs that are still running, with the programs that they started."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running: set[subprocess.Popen[str]] = set()
        self._is_ended = False

    def run(
        self, command: Sequence[str], *, input: str, timeout: float, cwd: str, env: Mapping[str, str], **_as_always: object
    ) -> subprocess.CompletedProcess[str]:
        with self._lock:
            if self._is_ended:
                raise OSError("this reader was dropped before it started")
            program = subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=cwd, env=env, start_new_session=True
            )
            self._running.add(program)
        try:
            out, errors = program.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill(program)
            program.communicate()
            raise
        finally:
            with self._lock:
                self._running.discard(program)
        return subprocess.CompletedProcess(command, program.returncode, out, errors)

    def end(self) -> None:
        with self._lock:
            self._is_ended = True
            for program in self._running:
                _kill(program)


def _kill(program: subprocess.Popen[str]) -> None:
    if program.returncode is None:
        try:
            os.killpg(program.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass  # it has just ended


class DroppableReaders:
    """Readers that run beside the others, one try each. Leaving the with block ends those that still run."""

    def __init__(self, job_runner: JobRunner | None, pack_dir: Path) -> None:
        """job_runner: None for the real one, whose claude processes can be ended."""
        self._runs = EndableRuns()
        self._job_runner = job_runner or partial(run_mini_agent_job, runner=self._runs.run)
        self._pack_dir = pack_dir
        self._pool = ThreadPoolExecutor(max_workers=READERS_AT_ONCE)
        self._jobs: list[Future[ReaderResult]] = []

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._runs.end()

    def start(self, readers: Sequence[Reader]) -> None:
        self._jobs = [self._pool.submit(ask_reader, reader, self._job_runner, self._pack_dir, 1) for reader in readers]

    def collect(self, *, is_waiting: bool) -> list[ReaderResult]:
        """The result of each reader. Without is_waiting, one that hasn't ended yet is dropped. One that never started has no calls."""
        self._pool.shutdown(wait=is_waiting, cancel_futures=not is_waiting)
        results = [_read_result(job) for job in self._jobs]
        self._runs.end()
        return results


def _read_result(job: Future[ReaderResult]) -> ReaderResult:
    if job.cancelled():
        return ReaderResult(None, "it was dropped", (), is_dropped=True)
    if not job.done():
        return ReaderResult(None, "it was dropped", ({},), is_dropped=True)  # nobody knows what this call cost
    if error := job.exception():
        return ReaderResult(None, f"unexpected {type(error).__name__}: {error}", ({},))
    return job.result()


if __name__ == "__main__":
    print("paragraph_readers_run: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read", file=sys.stderr)
    sys.exit(2)
