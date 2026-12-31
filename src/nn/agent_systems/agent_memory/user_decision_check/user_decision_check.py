"""Keep a copy of NN's Google Docs on ned-box, as the backup of the docs that exist only in Drive.

Usage:
    uv run --project ~/NN python -m nn.agent_systems.agent_memory.user_decision_check [--dry-run]

The timer nn-user-decision-check runs it once a day on ned-box. It reads only the docs that changed since the last run. The promises are in
agent_systems__contract, section 14.

The copy is ~/.local/state/user_decision_check/docs, with one file TITLE.md for each doc. Don't remove or move it, or turn this job off, without
putting another backup in its place. The docs are private: nothing there may go into the repo.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import NN_GDOCS_DEFAULT_BIN
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import COULD_NOT_ANSWER_EXIT_CODE, ToolArgumentParser, print_tool_output
from nn.common.file_lock__common import hold_lock
from nn.common.nn_agents_config__common import nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs

TOOL_NAME = "user_decision_check"
EXIT_CODES = {"copied": 0, "would_copy": 0, "busy": 1}
THROWAWAY_DOC_PREFIXES = ("NN Test", "trial_", "[EXP COPY]")
GOOGLE_DOC_MIME_TYPE = "application/vnd.google-apps.document"

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class UserDecisionCheckPaths:
    config: Path = field(default_factory=nn_agents_config_path)
    state_folder: Path = field(default_factory=lambda: Path.home() / ".local" / "state" / TOOL_NAME)

    @property
    def docs_folder(self) -> Path:
        return self.state_folder / "docs"

    @property
    def index_file(self) -> Path:
        """What each doc in the copy was when it was read, by its ID."""
        return self.state_folder / "docs_index.json"


def is_left_out(title: str, folder: str) -> bool:
    """Whether the doc isn't worth a backup. folder is its path in NN's folder."""
    return folder.split("/")[0] in ("archived", "temp") or title.startswith(THROWAWAY_DOC_PREFIXES) or title.endswith("__handoff") or "archive" in title.lower()


def update_docs_copy(paths: UserDecisionCheckPaths, dry_run: bool, run: Runner, output: dict[str, Any]) -> None:
    """Read the docs that changed, delete the files that no doc has any more, and fill in output. With dry_run, only find both.

    Raise NnAgentsConfigError or NnGdocsError if the config can't be used or the folder can't be listed."""

    def nn_gdocs(*arguments: str) -> dict[str, Any]:
        return run_nn_gdocs(arguments, account="claude", nn_gdocs=NN_GDOCS_DEFAULT_BIN, run=run)

    files = nn_gdocs("list-folder", read_nn_agents_config(paths.config)["folder_id"], "--drive_values")["files"]
    docs = [file for file in files if file["mimeType"] == GOOGLE_DOC_MIME_TYPE and not is_left_out(file["name"], file.get("folder") or "")]
    old_index = json.loads(paths.index_file.read_text(encoding="utf-8")) if paths.index_file.exists() else {}
    index = {doc["id"]: {"title": doc["name"], "file": f"{doc['name'].replace('/', '_')}.md", "modified_time": doc["modifiedTime"]} for doc in docs}
    # Also those of docs that can't be read now: another doc may have had the name before.
    files_to_keep = {entry["file"] for entry in index.values()}
    to_read = [doc_id for doc_id, entry in index.items() if old_index.get(doc_id) != entry or not (paths.docs_folder / entry["file"]).exists()]
    if not dry_run:
        paths.docs_folder.mkdir(mode=0o700, exist_ok=True)
    for doc_id in to_read:
        entry = index[doc_id]
        try:
            if not dry_run:
                write_file_atomically(paths.docs_folder / entry["file"], nn_gdocs("read", doc_id, "--pending_suggestions", "mark")["text"], 0o600)
                output["changed"] = True
            output["read"] += 1
        except NnGdocsError as error:
            output["warnings"].append(f"{entry['title']} can't be read, so the copy keeps its old text, if it has one: {error}")
            # The old entry differs from the doc, so that the next run tries again.
            index[doc_id] = old_index.get(doc_id)
    index = {doc_id: entry for doc_id, entry in index.items() if entry}
    files_to_keep |= {entry["file"] for entry in index.values()}
    old_titles = {entry["file"]: entry.get("title") for entry in old_index.values()}
    for file in sorted(paths.docs_folder.iterdir()) if paths.docs_folder.exists() else []:
        if file.name in files_to_keep:
            continue
        if not dry_run:
            file.unlink()
        output["deleted"].append(old_titles.get(file.name) or file.stem)
        output["changed"] = True
    if dry_run:
        output["changed"] = bool(output["read"] or output["deleted"])
        return
    write_file_atomically(paths.index_file, json.dumps(index, indent=1) + "\n", 0o600)
    if len(to_read) > 1 and not output["read"]:
        output["reasons"].append(f"none of the {len(to_read)} docs that changed could be read; warnings says why. The next run tries again")


def run_user_decision_check(paths: UserDecisionCheckPaths, dry_run: bool = False, run: Runner = subprocess.run) -> dict[str, Any]:
    """Bring the copy up to date, or with dry_run only say what would be read and deleted. Return the output, with the exit code."""
    output: dict[str, Any] = {"output_state": "error", "read": 0, "deleted": [], "reasons": [], "warnings": [], "changed": False, "dry_run": dry_run}
    try:
        if dry_run:
            update_docs_copy(paths, dry_run, run, output)
            output["output_state"] = "would_copy"
        else:
            paths.state_folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            with hold_lock(paths.state_folder / "lock") as is_held:
                if is_held:
                    update_docs_copy(paths, dry_run, run, output)
                    output["output_state"] = "error" if output["reasons"] else "copied"
                else:
                    output["output_state"] = "busy"
                    output["reasons"].append("another run is at work, so this one did nothing")
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output["output_state"] = "error"
        output["reasons"].append(f"the copy of the docs couldn't be brought up to date: {type(error).__name__}: {error}")
    return output | {"exit_code": EXIT_CODES.get(output["output_state"], COULD_NOT_ANSWER_EXIT_CODE)}


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog="uv run --project ~/NN python -m nn.agent_systems.agent_memory.user_decision_check",
        description="Bring the local copy of NN's Google Docs up to date, which is their backup. "
        "Exit 0 if that went well, also if there was nothing to do; 1 if another run is at work; 2 if something failed: see reasons. "
        "A single doc that can't be read is only a warning, and the next run tries it again.",
    )
    parser.add_argument("--dry-run", action="store_true", help="list the folder and say what would be read and deleted; read no doc and write nothing")
    return parser


def main(arguments: Sequence[str] | None = None, paths: UserDecisionCheckPaths | None = None, run: Runner = subprocess.run) -> int:
    options = build_parser().parse_args(arguments)
    output = run_user_decision_check(paths or UserDecisionCheckPaths(), dry_run=options.dry_run, run=run)
    del output["exit_code"]  # print_tool_output takes it from the same table
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: run it as: uv run --project ~/NN python -m nn.agent_systems.agent_memory.user_decision_check", file=sys.stderr)
    sys.exit(2)
