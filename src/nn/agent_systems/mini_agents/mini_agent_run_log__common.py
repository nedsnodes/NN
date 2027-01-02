"""Write down each run of a mini-agent: when, which kind, model and effort, who started it, what it cost and how it ended. And save its request
and its answer, so that the run can be repeated.

A mini-agent keeps no transcript, so without this nothing would show it. The functions that run one, run_mini_agent_job for Claude,
run_codex_reader for GPT and run_agy_reader for Gemini, have the decorator log_mini_agent_run, which never changes or stops a run.
- The log: one line in ~/.local/state/NN_logs/agent_systems/mini_agent_runs/DATE.jsonl. run and session are those of the calling program in
  program_run_log; pack_sha256 says which version of the prompt ran; saved_request says where the request is.
- The request and the answer: one line in runs.jsonl in SAVED_REQUESTS_FOLDER/DATE, with the sha256 of the pack and of the brief. Their texts are in
  texts/SHA256.txt.gz beside it, once a day each. They can hold private docs, so only the user's own account can read them, and hide_secrets goes over them.
  On a Mac nothing is saved, because nothing would delete the texts there after 90 days, and Time Machine would copy them.
Claude's code reviews are in neither: the merge gate's review log has them.
"""

from __future__ import annotations

import dataclasses
import functools
import gzip
import hashlib
import inspect
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from nn import log_unusual_event
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.json_file__common import append_json_line
from nn.common.program_run_log__common import RUN_VARIABLE, SESSION_VARIABLE, checkout_of_the_code, split_command_line, who_started_it
from nn.common.transcript_read__common import hide_secrets

MINI_AGENT_RUNS_FOLDER = ".local/state/NN_logs/agent_systems/mini_agent_runs"
SAVED_REQUESTS_FOLDER = ".local/state/nn-agents/agent_temp_files_kept/mini_agent_requests"
GIT_TIMEOUT_S = 5
REPLY_END_CHARACTERS = 500  # of a reply that held no usable answer, to show why
# The first keeps a review log of its own, and both promise to log nothing when they replay the review of an old commit.
UNLOGGED_PROGRAMS = ("pull_request_mini_agent_review", "pull_request_review_replay")
_COPIED_FIELDS = ("kind", "model", "pack_sha256", "cost_usd", "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")


@dataclasses.dataclass(frozen=True)
class FolderState:
    """Which commit the mini-agent's folder was at when the run began, for a mini-agent that can read files there."""

    commit: str | None = None
    has_uncommitted_changes: bool | None = None


def is_run_logged() -> bool:
    program = split_command_line(sys.orig_argv)
    return "PYTEST_VERSION" not in os.environ and not (program and program[0].rpartition(".")[2] in UNLOGGED_PROGRAMS)


def read_folder_state(folder: Path) -> FolderState:
    """An empty one if the folder isn't in a Git repo. Any other failure of Git raises an error."""
    # --no-optional-locks: else it can take the lock that another git command in this folder needs
    command = ["git", "--no-optional-locks", "-C", str(folder), "status", "--porcelain=v2", "--branch"]
    status = subprocess.run(command, capture_output=True, text=True, timeout=GIT_TIMEOUT_S, check=False, env={**os.environ, "LC_ALL": "C"})
    if status.returncode != 0:
        if "not a git repository" in status.stderr:
            return FolderState()
        raise OSError(f"git status failed in {folder}: {status.stderr.strip()}")
    lines = status.stdout.splitlines()
    commit = next((line.removeprefix("# branch.oid ") for line in lines if line.startswith("# branch.oid ")), "(initial)")
    return FolderState(None if commit == "(initial)" else commit, any(not line.startswith("#") for line in lines))


def find_agent_binary_version(agent_binary: str) -> str | None:
    """The version in the path of the installed program, such as ~/.local/share/claude/versions/2.1.358; None if the path has none, as agy's."""
    program = shutil.which(agent_binary)
    parts = Path(program).resolve().parts if program else ()
    return next((part for part in reversed(parts) if re.fullmatch(r"\d+(\.\d+)+", part)), None)


def save_mini_agent_request(
    record: dict[str, Any], request: dict[str, Any], agent_binary: str, agent_binary_version: str | None, folder_state: FolderState, day: str
) -> str:
    """Save what the mini-agent got and answered; return where, as DAY/ID. request has the arguments setup, pack, brief and cwd of the run."""
    day_folder = Path.home() / SAVED_REQUESTS_FOLDER / day
    texts_folder = day_folder / "texts"
    for folder in (day_folder.parent.parent, day_folder.parent, day_folder, texts_folder):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    secrets_hidden = False

    def hide(text: str) -> str:
        nonlocal secrets_hidden
        shown = hide_secrets(text)
        secrets_hidden = secrets_hidden or shown != text
        return shown

    def save_text(text: str) -> str:
        sha256, shown = hashlib.sha256(text.encode("utf-8")).hexdigest(), hide(text)
        file = texts_folder / f"{sha256}.txt.gz"
        if not file.exists():
            write_file_atomically(file, gzip.compress(shown.encode("utf-8"), mtime=0), 0o600)
        return sha256

    run_id = secrets.token_hex(6)
    answer = record.get("result")
    line = {
        "id": run_id,
        "setup": dataclasses.asdict(request["setup"]),
        "pack": save_text(request["pack"].text),
        "brief": save_text(request["brief"]),
        "answer": None if answer is None else hide(answer),
        "reasons": [hide(reason) for reason in record.get("reasons", [])],
        "cwd": str(Path(request["cwd"]).absolute()),
        "cwd_commit": folder_state.commit,
        "cwd_has_uncommitted_changes": folder_state.has_uncommitted_changes,
        "agent_binary": agent_binary,
        "agent_binary_version": agent_binary_version,
    }
    runs_file = day_folder / "runs.jsonl"
    runs_file.touch(mode=0o600)
    append_json_line(runs_file, {**line, "secrets_hidden": secrets_hidden})
    return f"{day}/{run_id}"


def write_mini_agent_run(record: dict[str, Any], effort: str | None, seconds: float, saved_request: str | None, now: time.struct_time) -> None:
    program = split_command_line(sys.orig_argv)
    line = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", now),
        **{key: record.get(key) for key in _COPIED_FIELDS},
        "effort": effort,
        "seconds": round(seconds, 1),
        "output_state": record.get("output_state"),
        "program": program[0] if program else "",
        "run": os.environ.get(RUN_VARIABLE, "").partition(" ")[0],
        "session": os.environ.get(SESSION_VARIABLE, ""),
        "started_by": who_started_it(),
        "checkout": checkout_of_the_code(),
        "reply_end": hide_secrets(record.get("result") or "")[-REPLY_END_CHARACTERS:] if record.get("output_state") == "unparsed_answer" else None,
        "saved_request": saved_request,
    }
    append_json_line(Path.home() / MINI_AGENT_RUNS_FOLDER / time.strftime("%Y-%m-%d.jsonl", now), line)


def log_mini_agent_run[**P](agent_binary: str) -> Callable[[Callable[P, dict[str, Any]]], Callable[P, dict[str, Any]]]:
    """For a function that runs agent_binary (claude, codex or agy), has the parameters setup, pack, brief and cwd, and returns the answer record."""

    def decorate(run_job: Callable[P, dict[str, Any]]) -> Callable[P, dict[str, Any]]:
        @functools.wraps(run_job)
        def run_and_log(*args: P.args, **kwargs: P.kwargs) -> dict[str, Any]:
            if not is_run_logged():
                return run_job(*args, **kwargs)
            request = inspect.signature(run_job).bind(*args, **kwargs).arguments
            problems: list[tuple[str, Exception]] = []  # a run that was paid for must never fail because of its log
            agent_binary_version, folder_state, saved_request = None, FolderState(), None
            is_request_saved = sys.platform != "darwin"
            try:  # before the run, because an update or a commit can come while it goes on
                if is_request_saved:
                    agent_binary_version = find_agent_binary_version(agent_binary)
                if is_request_saved and request["setup"].tools:
                    folder_state = read_folder_state(request["cwd"])
            except Exception as error:  # noqa: BLE001
                problems.append(("the program's version or the commit of this run's folder isn't saved", error))
            began = time.monotonic()
            record = run_job(*args, **kwargs)
            seconds, now = time.monotonic() - began, time.gmtime()
            try:
                if is_request_saved:
                    saved_request = save_mini_agent_request(record, request, agent_binary, agent_binary_version, folder_state, time.strftime("%Y-%m-%d", now))
            except Exception as error:  # noqa: BLE001
                problems.append(("this run's request and answer aren't saved", error))
            try:
                write_mini_agent_run(record, request["setup"].effort, seconds, saved_request, now)
            except Exception as error:  # noqa: BLE001
                problems.append(("this run isn't in the log", error))
            if problems:
                text = "; ".join(f"{what}: {type(error).__name__}: {error}" for what, error in problems)
                print(f"mini_agent_run_log: {' '.join(text.split())}", file=sys.stderr)
                log_unusual_event(
                    "b9d8da1679be21a82d34251e4baa010a",
                    "file_unusable",
                    "A mini-agent run is missing in the log or in the saved requests, whole or in part",
                    problems[0][1],
                )
            return record

        return run_and_log

    return decorate


if __name__ == "__main__":
    sys.stderr.write("mini_agent_run_log__common isn't a command: the functions that run a mini-agent use it\n")
    sys.exit(2)
