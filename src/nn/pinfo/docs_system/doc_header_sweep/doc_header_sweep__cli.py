"""The command line of doc_header_sweep: the report by default, the writes with --apply."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.nn_agents_config__common import nn_agents_config_path
from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep import (
    HEADER_FIELDS,
    SETTLED_OWNERS_PATH,
    TOOL_NAME,
    GdocsRunner,
    load_doc_header_sweep_config,
    sweep_doc_headers,
    wait_out_quota,
)
from nn.pinfo.docs_system.doc_header_sweep.doc_header_write import MAX_DOCS_WRITTEN, WRITABLE_FIELDS, write_doc_headers
from nn.pinfo.docs_system.doc_header_sweep.new_doc_check import LAST_RECIPIENT, check_new_docs
from nn.pinfo.docs_system.docs_export.docs_export import DEFAULT_CONFIG_PATH as DEFAULT_EXPORT_CONFIG_PATH
from nn.pinfo.docs_system.docs_export.docs_export import make_subprocess_runner, resolve_nn_gdocs_bin

DEFAULT_AGENTS_CONFIG_PATH = nn_agents_config_path()
DEFAULT_STATE_PATH = Path.home() / ".local" / "state" / "nn-agents" / "doc_header_sweep" / "header_records.json"
DEFAULT_NEW_DOCS_STATE_PATH = DEFAULT_STATE_PATH.with_name("new_doc_records.json")
PROBLEMS_RECIPIENT = "docs_manager"
DEFAULT_CREATED_DOCS_PATH = Path.home() / ".local" / "state" / "nn-gdocs" / "created_docs.jsonl"


def build_doc_header_sweep_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=TOOL_NAME,
        description="List every NN Google Doc header field that differs from what the doc's place in the tree says. Changes nothing without --apply. "
        "Exit 0 if no header differs, 1 if some do, 2 if it could not tell. "
        f"With --apply, write the fields given by --field ({' or '.join(WRITABLE_FIELDS)}) where the right value is certain, in at most {MAX_DOCS_WRITTEN} "
        "docs per run. It leaves the owner of a doc that has one in Drive: correct that with nn-gdocs doc_owner_set. Then exit 0 if every write landed or none was needed (docs over the limit are listed in left_over, and docs whose last_edit value is unreadable in waiting), 1 if some were refused, "
        "2 if it could not finish.",
        allow_abbrev=False,
    )
    choices = tuple(dict.fromkeys((*HEADER_FIELDS, *WRITABLE_FIELDS)))
    parser.add_argument("--field", action="append", choices=choices, help="Only this field (repeatable; the report's default is all; --apply needs it).")
    parser.add_argument("--apply", action="store_true", help="Write the fields given by --field.")
    parser.add_argument(
        "--doc", action="append", default=[], metavar="ID", help="With --apply: only this doc (repeatable), read even if Drive's list shows no change."
    )
    parser.add_argument("--dry_run", action="store_true", help="With --apply: list what would be written, and write nothing.")
    parser.add_argument("--post_problems", action="store_true", help=f"With --apply: message {PROBLEMS_RECIPIENT} when the run could not finish.")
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
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE_PATH, help="With --apply: the JSON file that remembers each doc's text.")
    parser.add_argument(
        "--agents_config", type=Path, default=DEFAULT_AGENTS_CONFIG_PATH, help="JSON with folder_id, agents_roster_id, scratchpad_id and agents."
    )
    parser.add_argument("--export_config", type=Path, default=DEFAULT_EXPORT_CONFIG_PATH, help="docs_export's config, with doc_export_map.")
    parser.add_argument("--settled_owners", type=Path, default=SETTLED_OWNERS_PATH, help="JSON of docs whose owner differs from their folder's on purpose.")
    parser.add_argument("--nn-gdocs-bin", help="Path to nn-gdocs (default: NN_GDOCS_BIN or the local venv).")
    return parser


def check_arguments(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    given = args.field or []
    if args.apply and (not given or not set(given) <= set(WRITABLE_FIELDS)):
        parser.error(f"--apply writes only the fields named with --field, and only these: {', '.join(WRITABLE_FIELDS)}")
    if not args.apply and "last_edit" in given:
        parser.error("the report can't show last_edit, which is judged against the last --apply run: use --apply --dry_run --field last_edit")
    if not args.apply and (args.doc or args.dry_run or args.post_problems or args.check_new_docs):
        parser.error("--doc, --dry_run, --post_problems and --check_new_docs go with --apply; the report never writes")
    if args.doc and args.check_new_docs:
        parser.error("--check_new_docs looks at all docs, so it can't go with --doc")


def send_new_docs_message(recipient: str, text: str, run_message: Callable[..., subprocess.CompletedProcess]) -> str | None:
    outcome = run_send_named_agent_message(TOOL_NAME, recipient, text, run_message)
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
    try:
        config = load_doc_header_sweep_config(args.agents_config, args.export_config, args.settled_owners)
        run = wait_out_quota(runner or make_subprocess_runner(resolve_nn_gdocs_bin(args.nn_gdocs_bin), config.export.account), sleep)
        if args.apply:
            fields = tuple(name for name in WRITABLE_FIELDS if name in args.field)
            output = write_doc_headers(run, config, fields, args.state, dry_run=args.dry_run, doc_ids=tuple(args.doc))
        else:
            fields = tuple(name for name in HEADER_FIELDS if not args.field or name in args.field)
            output = sweep_doc_headers(run, config, fields)
    except Exception as error:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        output = {"output_state": "error", "changed": False, "reasons": [" ".join(str(error).split()) or type(error).__name__]}
    if args.check_new_docs and "written" in output:  # the header writes are finished, so a failure here can't lose them
        try:
            found = check_new_docs(
                run,
                config,
                args.new_docs_state,
                args.created_docs,
                started,
                lambda recipient, text: send_new_docs_message(recipient, text, run_message),
                dry_run=args.dry_run,
            )
        except Exception as error:  # noqa: BLE001 - the report on the header writes must still be printed
            found = {"reasons": [f"New docs weren't checked: {' '.join(str(error).split()) or type(error).__name__}"]}
        if reasons := found.pop("reasons"):
            output["output_state"] = "error"
            output["reasons"] += reasons
        new_docs_changed = found.pop("changed", False)
        output["changed"] = output["changed"] or new_docs_changed
        output["new_docs"] = found
    if args.post_problems and not args.dry_run and output["reasons"]:
        text = f"{TOOL_NAME}: the timer run could not finish.\n" + "\n".join(output["reasons"])
        outcome = run_send_named_agent_message(TOOL_NAME, PROBLEMS_RECIPIENT, text, run_message)
        if not outcome.reached:
            output["reasons"].append(f"couldn't tell {PROBLEMS_RECIPIENT}: {outcome.problem}")
    for reason in output["reasons"]:
        print(f"{TOOL_NAME}: {reason}", file=sys.stderr)
    print(json.dumps(output, indent=1, ensure_ascii=False))
    return {"clean": 0, "done": 0, "differences_found": 1, "refused": 1, "error": 2}[output["output_state"]]


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run python -m nn.pinfo.docs_system.doc_header_sweep\n")
    sys.exit(2)
