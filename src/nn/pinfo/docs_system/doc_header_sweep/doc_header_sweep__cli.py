"""The command line of doc_header_sweep: the report by default, the owners written to Drive with --apply."""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.nn_agents_config__common import nn_agents_config_path
from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep import (
    HEADER_FIELDS,
    TOOL_NAME,
    GdocsRunner,
    load_doc_header_sweep_config,
    sweep_doc_headers,
    wait_out_quota,
)
from nn.pinfo.docs_system.doc_header_sweep.doc_owners_write import MAX_DOCS_WRITTEN, PROBLEM_RECIPIENT, write_doc_owners
from nn.pinfo.docs_system.doc_header_sweep.new_doc_check import LAST_RECIPIENT, check_new_docs
from nn.pinfo.docs_system.docs_export.docs_export import DEFAULT_CONFIG_PATH as DEFAULT_EXPORT_CONFIG_PATH
from nn.pinfo.docs_system.docs_export.docs_export import make_subprocess_runner, resolve_nn_gdocs_bin

DEFAULT_AGENTS_CONFIG_PATH = nn_agents_config_path()
DEFAULT_STATE_PATH = Path.home() / ".local" / "state" / "nn-agents" / "doc_header_sweep" / "doc_records.json"
DEFAULT_NEW_DOCS_STATE_PATH = DEFAULT_STATE_PATH.with_name("new_doc_records.json")
EXIT_CODES = {"clean": 0, "done": 0, "differences_found": 1, "refused": 1}
FAILURE_RECIPIENT = "docs_manager"
DEFAULT_CREATED_DOCS_PATH = Path.home() / ".local" / "state" / "nn-gdocs" / "created_docs.jsonl"


def build_doc_header_sweep_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        prog=TOOL_NAME,
        tool_name=TOOL_NAME,
        description="List the parent, owner and approval of every NN Google Doc that differ from what the doc's place in the tree says. Changes nothing "
        "without --apply. Exit 0 if none differs, 1 if some do, 2 if it could not tell. "
        "With --apply, write the owner that each doc's folder gives to Drive, where Drive has none or another one that wasn't set on purpose, in at most "
        f"{MAX_DOCS_WRITTEN} docs per run (the rest are in left_over), and message {PROBLEM_RECIPIENT} once about each owner or approval that an agent must "
        "settle, and a doc's owner once about each wrong link in its header. Then exit 0 if every write landed or none was needed, 1 if nn-gdocs refused some, 2 if it could not finish.",
    )
    parser.add_argument("--field", action="append", choices=HEADER_FIELDS, help="In the report: only this field (repeatable; default: all).")
    parser.add_argument("--apply", action="store_true", help="Write owners to Drive.")
    parser.add_argument("--dry_run", action="store_true", help="With --apply: list what would be written, and write and send nothing.")
    parser.add_argument("--post_problems", action="store_true", help=f"With --apply: message {FAILURE_RECIPIENT} when the run could not finish.")
    parser.add_argument(
        "--check_new_docs",
        action="store_true",
        help=f"With --apply: also message the authors of new docs in another Drive folder than the Git path in their header names, with no Parent, a wrong one, or no link from their parent page, and of new handoffs in the wrong folder, and {LAST_RECIPIENT} a day later or if the author isn't known. They don't change the exit code.",
    )
    parser.add_argument(
        "--new_docs_state", type=Path, default=DEFAULT_NEW_DOCS_STATE_PATH, help="With --check_new_docs: the JSON file that remembers the docs seen."
    )
    parser.add_argument(
        "--created_docs", type=Path, default=DEFAULT_CREATED_DOCS_PATH, help="With --check_new_docs: where nn-gdocs create records each doc's author."
    )
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE_PATH, help="With --apply: the JSON file that remembers each doc's tag and what was told.")
    parser.add_argument(
        "--agents_config", type=Path, default=DEFAULT_AGENTS_CONFIG_PATH, help="JSON with folder_id, agents_roster_id, scratchpad_id and agents."
    )
    parser.add_argument("--export_config", type=Path, default=DEFAULT_EXPORT_CONFIG_PATH, help="docs_export's config, with doc_export_map.")
    parser.add_argument("--nn-gdocs-bin", help="Path to nn-gdocs (default: NN_GDOCS_BIN or the local venv).")
    return parser


def check_arguments(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.apply and args.field:
        parser.error("--field limits the report, so it can't go with --apply")
    if not args.apply and (args.dry_run or args.post_problems or args.check_new_docs):
        parser.error("--dry_run, --post_problems and --check_new_docs go with --apply; the report never writes")


def send_sweep_message(recipient: str, text: str, run_message: Callable[..., subprocess.CompletedProcess], *, can_wait: bool) -> str | None:
    outcome = run_send_named_agent_message(TOOL_NAME, recipient, text, run_message, can_wait=can_wait)
    return None if outcome.reached else outcome.problem


def run_doc_header_sweep_cli(
    argv: list[str] | None = None,
    runner: GdocsRunner | None = None,
    sleep: Callable[[float], None] = time.sleep,
    run_message: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    parser = build_doc_header_sweep_parser()
    args = parser.parse_args(argv)
    check_arguments(parser, args)
    started = now()

    def send(recipient: str, text: str) -> str | None:
        return send_sweep_message(recipient, text, run_message, can_wait=False)

    def send_can_wait(recipient: str, text: str) -> str | None:
        return send_sweep_message(recipient, text, run_message, can_wait=True)

    try:
        config = load_doc_header_sweep_config(args.agents_config, args.export_config)
        run = wait_out_quota(runner or make_subprocess_runner(resolve_nn_gdocs_bin(args.nn_gdocs_bin), config.export.account), sleep)
        if args.apply:
            output = write_doc_owners(run, config, args.state, send_can_wait, dry_run=args.dry_run)
        else:
            fields = tuple(name for name in HEADER_FIELDS if not args.field or name in args.field)
            output = sweep_doc_headers(run, config, fields)
    except Exception as error:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        output = {"output_state": "error", "changed": False, "reasons": [" ".join(str(error).split()) or type(error).__name__]}
    if args.check_new_docs and "written" in output:  # the owners are written, so a failure here can't lose them
        try:
            found = check_new_docs(
                run,
                config,
                args.new_docs_state,
                args.created_docs,
                started,
                send,
                dry_run=args.dry_run,
            )
        except Exception as error:  # noqa: BLE001 - the report on the owners must still be printed
            found = {"reasons": [f"New docs weren't checked: {' '.join(str(error).split()) or type(error).__name__}"]}
        if reasons := found.pop("reasons"):
            output["output_state"] = "error"
            output["reasons"] += reasons
        new_docs_changed = found.pop("changed", False)
        output["changed"] = output["changed"] or new_docs_changed
        output["new_docs"] = found
    if args.post_problems and not args.dry_run and output["reasons"]:
        text = f"{TOOL_NAME}: the timer run could not finish.\n" + "\n".join(output["reasons"])
        outcome = run_send_named_agent_message(TOOL_NAME, FAILURE_RECIPIENT, text, run_message)
        if not outcome.reached:
            output["reasons"].append(f"couldn't tell {FAILURE_RECIPIENT}: {outcome.problem}")
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run python -m nn.pinfo.docs_system.doc_header_sweep\n")
    sys.exit(2)
