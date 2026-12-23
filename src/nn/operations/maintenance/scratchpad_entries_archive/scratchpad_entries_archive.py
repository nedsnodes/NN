"""Move the scratchpad's old entries to archive docs, keeping every entry an agent hasn't handled.

Google refuses appends to a doc at its size limit (the scratchpad reached it at 1.55 million characters), and every read
of the scratchpad costs time in proportion to its size. nn-gdocs archive-entries does the move: it copies whole entries
to the newest "NN Scratchpad Archive YYYY-MM-DD" doc in the NN folder, checks the copy, then deletes them here.

This module adds what nn-gdocs doesn't know: which entries an agent still needs. For each agent in nn-agents.json it
reads "Last scratchpad entry handled: [HEADER]" from NN NAME__checkpoint, and holds the first entry addressed to that
agent after it. An agent whose checkpoint doc names no cursor holds the first entry addressed to it.

The Mac's agents ("mac_agents": agy and nn-leader) never park and keep no current cursor, and nothing delivers their
entries while the Mac sleeps. So an entry addressed to one of them stays for MAC_AGENT_MIN_AGE, long enough for a weekend.

--post-problems posts to nn-leader when the run fails, or when an entry older than STUCK_AFTER still can't move. A full
scratchpad refuses that post too; the service then fails, and its journal holds the reason.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.named_agents.named_agent_scratchpad_entries import (
    CHECKPOINT_DOC_CURSOR_PATTERN,
    CHECKPOINT_DOC_TITLE_TEMPLATE,
    checkpoint_doc_first_body_line,
    find_scratchpad_entries_for,
    scratchpad_entry_time,
    split_scratchpad_entries,
)
from nn.named_agents.send_named_agent_message import build_send_named_agent_message_command

_TOOL_NAME = "scratchpad_entries_archive"
ARCHIVE_TITLE_PREFIX = "NN Scratchpad Archive"
SENDER = "scratchpad-entries-archive"
RECIPIENT = "agent_systems_manager"
DEFAULT_MIN_AGE_HOURS = 24.0
MAC_AGENT_MIN_AGE = timedelta(days=3)
STUCK_AFTER = timedelta(days=3)
NN_GDOCS_TIMEOUT_S = 600

Runner = Callable[..., subprocess.CompletedProcess]


class ScratchpadArchiveError(RuntimeError):
    """The config or an nn-gdocs call was unusable, so the run stopped."""


@dataclass
class ScratchpadArchivePaths:
    home: Path = field(default_factory=Path.home)

    @property
    def config(self) -> Path:
        return self.home / ".config" / "nn-agents" / "nn-agents.json"

    @property
    def nn_gdocs(self) -> Path:
        return self.home / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"


def read_archive_config(paths: ScratchpadArchivePaths) -> dict[str, Any]:
    try:
        config = json.loads(paths.config.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ScratchpadArchiveError(f"can't read {paths.config}: {error}") from error
    kinds = {"folder_id": str, "scratchpad_id": str, "agents": dict}
    wrong = [key for key, kind in kinds.items() if not isinstance(config, dict) or not isinstance(config.get(key), kind) or not config[key]]
    if wrong:
        raise ScratchpadArchiveError(f"{paths.config} lacks a usable {', '.join(wrong)}")
    return config


def run_nn_gdocs_json(paths: ScratchpadArchivePaths, docs_account: str, arguments: list[str], run: Runner) -> dict[str, Any]:
    command = [str(paths.nn_gdocs), "--account", docs_account, *arguments]
    try:
        done = run(command, capture_output=True, text=True, timeout=NN_GDOCS_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ScratchpadArchiveError(f"nn-gdocs {arguments[0]} failed: {type(error).__name__}: {error}") from error
    if done.returncode != 0:
        raise ScratchpadArchiveError(f"nn-gdocs {arguments[0]} exited {done.returncode}: {done.stderr.strip()}")
    try:
        return json.loads(done.stdout)
    except ValueError as error:
        raise ScratchpadArchiveError(f"nn-gdocs {arguments[0]} printed no JSON") from error


def find_held_entry_headers(config: dict[str, Any], paths: ScratchpadArchivePaths, docs_account: str, run: Runner, now: datetime) -> dict[str, str]:
    """Agent name -> header of the first scratchpad entry that must stay for it: the first after its checkpoint doc's
    cursor, or for a Mac agent the first younger than MAC_AGENT_MIN_AGE."""
    text = run_nn_gdocs_json(paths, docs_account, ["read", config["scratchpad_id"]], run)["text"]
    files = run_nn_gdocs_json(paths, docs_account, ["list-folder", config["folder_id"]], run)["files"]
    held: dict[str, str] = {}
    for name in sorted(config["agents"]):
        title = CHECKPOINT_DOC_TITLE_TEMPLATE.format(name=name)
        ids = [file["id"] for file in files if file.get("name") == title]
        if len(ids) != 1:
            raise ScratchpadArchiveError(
                f"found {len(ids)} docs titled {title!r} in the NN folder; expected exactly one, since it says what {name} has handled"
            )
        cursor = CHECKPOINT_DOC_CURSOR_PATTERN.search(checkpoint_doc_first_body_line(run_nn_gdocs_json(paths, docs_account, ["read", ids[0]], run)["text"]))
        pending = find_scratchpad_entries_for(text, name, cursor.group(1) if cursor else "")
        if pending:
            held[name] = pending[0]
    entries = split_scratchpad_entries(text)
    for name in config.get("mac_agents", []):
        # Every sender counts here, unlike above: park and daemon alerts wake no agent, but nn-leader must see them.
        young = [entry.header for entry in entries if name in entry.recipients and now - scratchpad_entry_time(entry.header) < MAC_AGENT_MIN_AGE]
        if young:
            held[name] = young[0]
    return held


def describe_stuck_entry(result: dict[str, Any], held: dict[str, str], now: datetime) -> str | None:
    """What an agent must do when the entry that stopped the run is older than STUCK_AFTER, else None."""
    stopped_at = result["stopped_at"]
    if stopped_at is None or stopped_at["reason"] in ("too_young", "newest_entry") or now - scratchpad_entry_time(stopped_at["header"]) < STUCK_AFTER:
        return None
    header, reason = stopped_at["header"], stopped_at["reason"]
    if reason == "held":
        agents = ", ".join(name for name, first in held.items() if first == header)
        cause = f"{agents} hasn't handled it: the cursor in its checkpoint doc is before it. Get the entry handled, or move that cursor past it."
    elif reason == "pending_suggestion":
        cause = "it holds a pending suggestion. Accept or reject that suggestion."
    else:
        cause = "it anchors an open comment thread. Get the thread resolved."
    return f"The scratchpad can't be archived past {header}, which is over {STUCK_AFTER.days} days old: {cause} Until then the scratchpad keeps growing."


def archive_scratchpad_entries(
    paths: ScratchpadArchivePaths, docs_account: str, run: Runner, *, min_age_hours: float, apply: bool, now: datetime
) -> dict[str, Any]:
    config = read_archive_config(paths)
    held = find_held_entry_headers(config, paths, docs_account, run, now)
    command = ["archive-entries", config["scratchpad_id"], "--folder", config["folder_id"], "--archive-title-prefix", ARCHIVE_TITLE_PREFIX]
    command += ["--min-age-hours", str(min_age_hours)]
    for header in sorted(set(held.values())):
        command += ["--hold-header", header]
    result = run_nn_gdocs_json(paths, docs_account, [*command, "--apply"] if apply else command, run)
    stuck = describe_stuck_entry(result, held, now)
    return {**result, "held": held, "warnings": [stuck] if stuck else []}


def run_scratchpad_entries_archive_cli(
    argv: list[str] | None = None,
    paths: ScratchpadArchivePaths | None = None,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    parser = argparse.ArgumentParser(
        prog="uv run python -m nn.operations.maintenance.scratchpad_entries_archive",
        description=(
            "Move scratchpad entries that are old, and handled by the agents they address, to the NN Scratchpad Archive docs. Previews unless "
            "--apply. Exit 0 if done (or nothing to move), 2 if it could not finish; a rerun picks up where it stopped."
        ),
        allow_abbrev=False,
    )
    parser.add_argument("--docs-account", default="claude", help="the Google Docs account that reads and writes (default %(default)s)")
    parser.add_argument("--min-age-hours", type=float, default=DEFAULT_MIN_AGE_HOURS, help="move only entries older than this (default %(default)g)")
    parser.add_argument("--apply", action="store_true", help="move the entries (default: only print what would move)")
    parser.add_argument("--post-problems", action="store_true", help=f"post a failure, or an entry stuck over {STUCK_AFTER.days} days, to {RECIPIENT}")
    args = parser.parse_args(argv)
    paths = paths or ScratchpadArchivePaths()
    try:
        result = archive_scratchpad_entries(paths, args.docs_account, run, min_age_hours=args.min_age_hours, apply=args.apply, now=now())
        problems = result["warnings"]
    except Exception as error:  # noqa: BLE001 - the one top-level catch: JSON error and exit 2
        problems = [f"The scratchpad archive run failed: {' '.join(str(error).split()) or type(error).__name__}"]
        result = {"output_state": "error", "dry_run": not args.apply, "reasons": problems}
    if args.post_problems and problems:
        try:
            sent = run(build_send_named_agent_message_command(SENDER, RECIPIENT, "\n".join(problems)), capture_output=True, text=True, timeout=120)
            if sent.returncode != 0:
                raise RuntimeError(f"send_named_agent_message exited {sent.returncode}: {sent.stderr.strip()[-300:]}")
        except Exception as error:  # noqa: BLE001 - keep the run's own result in the output
            result = {**result, "output_state": "error", "reasons": [*result.get("reasons", []), f"couldn't tell {RECIPIENT}: {error}"]}
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if result["output_state"] == "error":
        for reason in result["reasons"]:
            sys.stderr.write(f"{_TOOL_NAME}: {reason}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.scratchpad_entries_archive\n")
    sys.exit(2)
