"""When a named agent's session has ended, copies of it propose corrections to NN's pages, and the pages are put right.

pinfo__contract, section 1, has the promises, and session_end_page_corrections__HLD the reasons.
"""

from __future__ import annotations

import argparse
import subprocess
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.nn_gdocs_run__common import Runner
from nn.pinfo.session_end_page_corrections.corrections__common import (
    COMMAND,
    LOG_FILE,
    MAX_USD_KEY,
    SHARE_KEY,
    TOOL_NAME,
    CorrectionsLog,
    Now,
    SettingsError,
    read_settings,
    refuse_direct_run,
)
from nn.pinfo.session_end_page_corrections.daily import Telling
from nn.pinfo.session_end_page_corrections.propose import Proposing

EXIT_CODES = {"done": 0, "already_handled": 0, "switched_off": 0, "not_drawn": 0, "sent": 0, "nothing_to_send": 0, "over_daily_limit": 1}


def build_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        description="Exit 0 if the command did its work, had nothing to do or is switched off in nn-agents.json; 1 if today's price limit is reached; 2 on an error. "
        "Copies of an ended session propose corrections to NN's pages, which are then changed, suggested or kept for the page's owner.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    propose = commands.add_parser("propose", help="ask two copies of one session and handle what they propose; named_agent_park starts it")
    propose.add_argument("--agent", required=True, metavar="NAME", help="the named agent whose session it was")
    propose.add_argument("--transcript", required=True, type=Path, metavar="PATH", help="the session's .jsonl transcript")
    daily = commands.add_parser("daily", help="tell each owner what was changed on its pages and what waits for it; a timer starts it")
    daily.add_argument("--dry_run", action="store_true", help="show the messages; send and log nothing")
    return parser


def main(
    arguments: Sequence[str] | None = None,
    home: Path | None = None,
    run: Runner = subprocess.run,
    now: Now = lambda: datetime.now(UTC),
) -> int:
    args = build_parser().parse_args(arguments)
    try:
        output = run_command(args, home or Path.home(), run, now)
    except Exception as error:  # noqa: BLE001 - the caller must get JSON and exit 2
        output = {"output_state": "error", "reasons": [f"{type(error).__name__}: {error}"]}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


def run_command(args: argparse.Namespace, home: Path, run: Runner, now: Now) -> dict[str, Any]:
    try:
        settings = read_settings(home)
    except SettingsError as error:
        return {"output_state": "error", "reasons": [str(error)]}
    if not settings.is_on:
        return {"output_state": "switched_off"}
    log = CorrectionsLog(home / LOG_FILE, now)
    if args.command == "daily":
        return Telling(home, run, log, args.dry_run).go()
    if settings.max_usd_a_day is None:
        return {"output_state": "error", "reasons": [f"{MAX_USD_KEY} in nn-agents.json is missing or isn't a number above 0; set it there"]}
    if settings.share is None:
        return {
            "output_state": "error",
            "reasons": [f"{SHARE_KEY} in nn-agents.json isn't a number above 0 and at most 1; correct it there, or take it out to handle every session"],
        }
    return Proposing(args.agent, args.transcript, home, run, settings, log).go()


if __name__ == "__main__":
    refuse_direct_run()
