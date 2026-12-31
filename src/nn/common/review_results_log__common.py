"""One log for all kinds of reviews: what each review found, and later what became of its findings.

A review writes a run line when it ends, and an outcome line when it is known what became of the findings. nn.pinfo.prose_review.review_results makes a table of
them. prose_review__contract, section 11, says what each field means. Only this module writes to the log.
"""

from __future__ import annotations

import hashlib
import secrets
import sys
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn.common.json_file__common import append_json_line
from nn.common.program_run_log__common import log_unusual_event

LOG_FOLDER = Path(".local/state/NN_logs/pinfo/prose_review/review_results")  # in the home folder
RUNS_FILE, OUTCOMES_FILE = "runs.jsonl", "outcomes.jsonl"
KINDS = ("fast", "full", "reader_choice", "changed_paragraphs", "code_review", "tester", "tool_messages")
TARGET_TYPES = ("google_doc", "file", "pull_request", "program")
SETTLED_BY = ("owner", "text", None)
DECISIONS = ("taken", "declined", "mistaken", "not_sent", "unknown")
RESULTS = {"owner": DECISIONS, "model": DECISIONS, "text": ("quote_gone", "quote_stands", "unknown")}  # by the source that gives them


def _check(field: str, value: Any, allowed: Iterable[Any]) -> None:
    if value not in allowed:
        raise ValueError(f"{field} is {value!r}, but must be one of {', '.join(map(str, allowed))}")


@dataclass(frozen=True, kw_only=True)
class ReviewTarget:
    type: str
    id: str
    title: str
    tab_id: str | None = None
    version: str | None = None
    words: int | None = None

    def __post_init__(self) -> None:
        _check("the target's type", self.type, TARGET_TYPES)


@dataclass(frozen=True, kw_only=True)
class ReviewReader:
    reader: str
    model: str
    prompt_version: str
    output_state: str
    effort: str | None = None
    cost_usd: float | None = None
    seconds: float | None = None
    passes: list[dict[str, Any]] | None = None


@dataclass(frozen=True, kw_only=True)
class ReviewFinding:
    id: str
    found_by: list[str]
    quote_found: bool
    repeats_judged: bool
    severity: str | None = None
    quote: str | None = None


@dataclass(frozen=True, kw_only=True)
class ReviewRun:
    run_id: str
    at: str
    kind: str
    target: ReviewTarget
    readers: list[ReviewReader]
    findings: list[ReviewFinding]
    other_cost_usd: float
    started_by: str | None = None
    settled_by: str | None = None
    backfilled: bool = False

    def __post_init__(self) -> None:
        _check("kind", self.kind, KINDS)
        _check("settled_by", self.settled_by, SETTLED_BY)


@dataclass(frozen=True, kw_only=True)
class ReviewOutcome:
    run_id: str
    at: str
    source: str
    results: dict[str, str]
    real_faults: list[str] | None = None

    def __post_init__(self) -> None:
        _check("source", self.source, RESULTS)
        for id_, result in self.results.items():
            _check(f"the result of {id_}", result, RESULTS[self.source])


def new_run_id(now: datetime) -> str:
    return f"{now.astimezone(UTC):%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}"


def hash_prompt_files(paths: Iterable[Path]) -> str:
    """The version of a reader's prompt. paths: its prompt, answer-format and setup files, never a glossary or the text under review."""
    return hashlib.sha256(b"".join(path.read_bytes() for path in paths)).hexdigest()[:12]


def log_review_run(run: ReviewRun, *, home: Path, log: Callable[..., bool] = log_unusual_event, folder: Path | None = None) -> bool:
    """Whether the line was written. It never raises, because a review must not fail because of its log. folder: another one than that in home."""
    try:
        _append(RUNS_FILE, asdict(run), home, folder)
    except Exception as error:  # noqa: BLE001
        log("69afc6f68190c5280ba239e4f988b68e", "file_unusable", "a run line of review_results couldn't be written", error, run_id=str(run.run_id))
        return False
    return True


def log_review_outcome(outcome: ReviewOutcome, *, home: Path, log: Callable[..., bool] = log_unusual_event, folder: Path | None = None) -> bool:
    """Like log_review_run, for an outcome line."""
    try:
        _append(OUTCOMES_FILE, asdict(outcome), home, folder)
    except Exception as error:  # noqa: BLE001
        log("edc7d79f3ac1b3c1217d2442de6158c5", "file_unusable", "an outcome line of review_results couldn't be written", error, run_id=str(outcome.run_id))
        return False
    return True


def _append(name: str, line: dict[str, Any], home: Path, folder: Path | None) -> None:
    if folder is None:  # only the user's own account may read it: the quotes can come from chat replies and drafts
        folder = home / LOG_FOLDER
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        (folder / name).touch(mode=0o600)
    append_json_line(folder / name, line)


if __name__ == "__main__":
    print("review_results_log__common: a library module. The table of the log: uv run python -m nn.pinfo.prose_review.review_results report", file=sys.stderr)
    sys.exit(2)
