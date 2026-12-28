"""Save the version of each file that agents keep in ~/.local/state/nn-agents, whenever it has changed since the last run.

A timer runs it every hour on ned-box. Tests that reopen an old session need its files as they were at that time. Each run saves the
files that changed as one compressed tar file in ~/.local/state/nn-agents/agent_temp_files_kept/files_outside_claude_tmp. Once in 7
days it saves all files instead, in files_outside_claude_tmp_all beside it, because a file that never changes would otherwise be in no
tar file once the first one is deleted. agent_temp_files_delete saves the files in claude_tmp, and deletes the tar files of both after 90 days.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.operations.maintenance.files_keep__common import KEPT_TAR_NAME, list_files_to_keep, save_kept_files

_TOOL_NAME = "agent_file_versions_keep"
VERSION_MAX_BYTES = 1_000_000
ALL_FILES_EVERY = timedelta(days=7)
# claude_tmp and the tar files themselves, what the Mac sent, and sign-in files.
ENTRIES_LEFT_OUT = {"claude_tmp", "agent_temp_files_kept", "mac-transcripts", "mac-codex-sessions", "mac-state", "github-app"}


def find_newest_tar_time(folder: Path) -> datetime:
    """When the run that saved the folder's newest tar file started, or 1970 if there is none."""
    names = sorted(file.name for file in folder.glob("*.tar.gz"))
    return datetime.strptime(names[-1], KEPT_TAR_NAME).replace(tzinfo=UTC) if names else datetime.fromtimestamp(0, UTC)


def run_agent_file_versions_keep(home: Path, now: datetime, dry_run: bool) -> dict[str, Any]:
    state = home / ".local" / "state" / "nn-agents"
    changes_folder = state / "agent_temp_files_kept" / "files_outside_claude_tmp"
    all_files_folder = changes_folder.with_name("files_outside_claude_tmp_all")
    all_files_time = find_newest_tar_time(all_files_folder)
    save_all = now - all_files_time > ALL_FILES_EVERY
    kept = all_files_folder if save_all else changes_folder
    since = 0.0 if save_all else max(all_files_time, find_newest_tar_time(changes_folder)).timestamp()
    files, unreadable = list_files_to_keep(state, VERSION_MAX_BYTES, since, ENTRIES_LEFT_OUT)
    target = kept / now.astimezone(UTC).strftime(KEPT_TAR_NAME)
    file_count = save_kept_files(state, files, target) if files and not dry_run else len(files)
    result: dict[str, Any] = {
        "output_state": "error" if unreadable else "kept" if files else "nothing_changed",
        "dry_run": dry_run,
        "changed": bool(files),
        "file_count": file_count,
        "kept": str(target) if files and not dry_run else None,
    }
    if unreadable:
        result["reasons"] = [f"couldn't read these files, so this version of them wasn't kept: {', '.join(unreadable)}"]
    if dry_run:
        result["planned_actions"] = [f"keep {len(files)} files in {target}"] if files else []
    return result


_EXIT_CODES = {"kept": 0, "nothing_changed": 0}


def run_agent_file_versions_keep_cli(argv: list[str] | None = None, home: Path | None = None, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> int:
    parser = ToolArgumentParser(
        tool_name=_TOOL_NAME,
        prog="uv run python -m nn.operations.maintenance.agent_file_versions_keep",
        description=(
            "Save the files under 1 MB in ~/.local/state/nn-agents that changed since the last run, for tests that reopen old sessions. "
            "They go into one tar file in its folder agent_temp_files_kept/files_outside_claude_tmp. Once in 7 days, all files go into one in "
            "files_outside_claude_tmp_all beside it. "
            "Exit 0 if that worked or nothing had changed, 2 if something couldn't be read or saved."
        ),
    )
    parser.add_argument("--dry-run", action="store_true", help="say what would be saved, but write nothing")
    args = parser.parse_args(argv)
    try:
        result = run_agent_file_versions_keep(home or Path.home(), now(), args.dry_run)
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    return print_tool_output(_TOOL_NAME, result, _EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.agent_file_versions_keep\n")
    sys.exit(2)
