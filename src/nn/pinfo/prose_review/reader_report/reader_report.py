"""Agents report NN pages and NN code that sent them the wrong way, some reports go to the owners, and we count how many lead to a fix.

Usage:
    uv run --project ~/NN python -m nn.pinfo.prose_review.reader_report save --where FILE_OR_DOC --quote TEXT --problem TEXT
    uv run --project ~/NN python -m nn.pinfo.prose_review.reader_report send [--dry_run]
    uv run --project ~/NN python -m nn.pinfo.prose_review.reader_report decide ID [ID ...] --decision DECISION [--reason TEXT]
    uv run --project ~/NN python -m nn.pinfo.prose_review.reader_report count

It is a trial of one week, for which pinfo_manager is responsible. save writes a report to the log of unusual events, if the trial is running.
send, which pinfo_manager runs once a day, sends a few of them, chosen at random. decide is for the owners who got one. The promises are in
prose_review__contract, section 8.
"""

from __future__ import annotations

import os
import random
import secrets
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn import log_unusual_event
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.transcript_read__common import hide_secrets
from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep import normalize_agent_name
from nn.pinfo.prose_review.reader_report.reader_report__common import half_of_session, read_window
from nn.pinfo.prose_review.reader_report.report_owners__common import find_text_owner
from nn.pinfo.prose_review.reader_report.report_places__common import PAGE, NoSuchFileError, find_place

TOOL_NAME = "reader_report"
COMMAND = f"uv run --project ~/NN python -m nn.pinfo.prose_review.{TOOL_NAME}"
SETTINGS_FILE = Path(".config/nn-agents/reader_report_trial.json")  # in the home folder
AGENT_VARIABLE, SESSION_VARIABLE = "NN_AGENT_NAME", "CLAUDE_CODE_SESSION_ID"
LONGEST_TEXT = 500  # log_unusual_event would cut the rest without a word
DECISIONS = ("fixed", "fixed_later", "right_but_not_worth_it", "already_known", "mistaken")
EXIT_CODES = {"saved": 0, "sent": 0, "nothing_to_send": 0, "recorded": 0, "counted": 0, "blocked": 1}

Runner = Callable[..., subprocess.CompletedProcess]


def save_report(
    where: str, quote: str, problem: str, *, home: Path, cwd: Path, env: Mapping[str, str], now: datetime, log: Callable[..., bool | None]
) -> dict[str, Any]:
    window = read_window(home / SETTINGS_FILE)
    if window is None or not window.holds(now):
        return _refuse("blocked", "the trial that collects these reports isn't running now. Nothing was saved. Go on with your work.")
    if missing := [name for name in (AGENT_VARIABLE, SESSION_VARIABLE) if not env.get(name)]:
        return _refuse(
            "blocked", f"only a named agent can report, and this shell doesn't have {' and '.join(missing)}. Nothing was saved. Go on with your work."
        )
    agent, half = env[AGENT_VARIABLE], half_of_session(env[SESSION_VARIABLE])
    where = where.strip().replace("\\_", "_")  # Markdown's way to write it, which is in no file's name
    errors = [f"--{name} is blank" for name, text in (("where", where), ("quote", quote), ("problem", problem)) if not text.strip()]
    owner = ""
    if where:
        try:
            place = find_place(where, home, cwd)
        except NoSuchFileError as error:
            errors.append(str(error))
        else:
            owner = find_text_owner(place, quote, home)
            if owner == normalize_agent_name(agent):
                return _refuse("blocked", f"you own {place.where} yourself. Nothing was saved. Correct the file instead.")
    if errors:
        return _refuse("error", *errors, "Nothing was saved. Correct the command and run it again once.")

    texts = {"page_or_file": hide_secrets(place.where), "quote": hide_secrets(quote), "problem": hide_secrets(problem)}
    cut = [name for name in ("quote", "problem") if len(texts[name]) > LONGEST_TEXT]
    texts.update({name: texts[name][:LONGEST_TEXT] for name in cut})
    report_id = secrets.token_hex(4)
    # Two calls, because a kind must stand in the call as a plain string.
    if place.kind == PAGE:
        saved = log(
            "a94e8e8182cf12baa01cbd88cb7873cc",
            "unclear_page",
            "A reader reports an unclear page",
            owner=owner,
            texts=texts,
            report_id=report_id,
            half=half,
            group=f"{place.kind}_{half}",
        )
    else:
        saved = log(
            "75eecadc5717b6ab41e25ef670001586",
            "wrong_code",
            "A reader reports wrong code",
            owner=owner,
            texts=texts,
            report_id=report_id,
            half=half,
            group=f"{place.kind}_{half}",
        )
    if saved is not True:
        return _refuse("error", "the report couldn't be written to the log of unusual events, so it isn't saved. Go on with your work.")
    return {"output_state": "saved", "id": report_id, "cut": cut}


def _refuse(state: str, *reasons: str) -> dict[str, Any]:
    return {"output_state": state, "reasons": list(reasons)}


def record_decision(ids: list[str], decision: str, reason: str | None, home: Path) -> dict[str, Any]:
    from nn.pinfo.prose_review.reader_report.report_records__common import Records, open_records

    unknown: list[str] = []

    def record(records: Records) -> None:
        unknown.extend(report_id for report_id in dict.fromkeys(ids) if report_id not in records.sent)
        if not unknown:
            for report_id in ids:
                records.sent[report_id].update(decision=decision, reason=reason)

    file = open_records(home)
    file.change(record)
    if unknown:
        return _refuse("error", f"no report with the ID {', '.join(unknown)} was sent. Nothing was recorded. Copy the IDs from the message with the reports.")
    return {"output_state": "recorded", "changed": file.was_changed}


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(tool_name=TOOL_NAME, prog=COMMAND, description="Report NN pages and NN code that sent you the wrong way, or are plainly wrong.")
    commands = parser.add_subparsers(dest="command", required=True)
    save = commands.add_parser(
        "save",
        help="keep one report",
        description="Exit 0 if the report is saved, 1 if it is refused (the trial isn't running, no named agent runs this, or you own the file), 2 on an error. "
        "If a text begins with -, write it as --quote='-TEXT'.",
    )
    save.add_argument("--where", required=True, metavar="FILE_OR_DOC", help="the file's path, without a line number, or the Google Doc's title, ID or URL")
    save.add_argument("--quote", required=True, metavar="TEXT", help="the exact words; at most 500 characters are kept")
    save.add_argument("--problem", required=True, metavar="TEXT", help="what you took it to mean, or what is wrong; at most 500 characters are kept")
    send = commands.add_parser(
        "send",
        help="send some of the reports to the owners; pinfo_manager runs it once a day",
        description="Exit 0 if every message went out, or there was none to send, 2 if a lookup, a message or a write failed.",
    )
    send.add_argument("--dry_run", action="store_true", help="show what a run could send, chosen at random; send and write nothing")
    decide = commands.add_parser(
        "decide",
        help="record what you did about reports that you got",
        description="Exit 0 if the decision is recorded, 2 if an ID was never sent (then nothing is recorded) or on another error.",
    )
    decide.add_argument("ids", nargs="+", metavar="ID", help="the report's ID, from the message")
    decide.add_argument(
        "--decision",
        required=True,
        choices=DECISIONS,
        help="the first of these that fits: already_known: you knew of the problem before the report, or the text was corrected before you read it; "
        "fixed: because of the report, the text is corrected, or the correction is suggested in a #suggest doc; fixed_later: it is right, and you will "
        "correct the text, but may not change it yet; right_but_not_worth_it: it is right, but not worth a change; mistaken: the text was right and clear",
    )
    decide.add_argument("--reason", metavar="TEXT", help="why, in a sentence. With fixed it is required, and names the pull request or the doc")
    commands.add_parser(
        "count",
        help="count the reports of each group",
        description="Exit 0 with the counts for pages and code, each from both halves of the sessions, or 2 on an error. It reads all transcripts, which takes some seconds.",
    )
    return parser


def run_reader_report_cli(
    argv: Sequence[str],
    *,
    home: Path,
    cwd: Path,
    env: Mapping[str, str],
    now: Callable[[], datetime],
    runner: Runner,
    rng: random.Random,
    log: Callable[..., bool | None],
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "decide" and args.decision == "fixed" and not (args.reason or "").strip():
        parser.error("--decision fixed needs --reason with the pull request or the doc that has the fix")
    # What only one command needs is imported there, so that save, which runs just before an agent parks, stays quick.
    try:
        if args.command == "save":
            output = save_report(args.where, args.quote, args.problem, home=home, cwd=cwd, env=env, now=now(), log=log)
        elif args.command == "send":
            from nn.pinfo.prose_review.reader_report.reader_report_send import send_reports

            output = send_reports(home, now(), runner, rng, COMMAND, dry_run=args.dry_run)
        elif args.command == "decide":
            output = record_decision(args.ids, args.decision, args.reason, home)
        else:
            from nn.pinfo.prose_review.reader_report.reader_report_count import count_reports

            output = count_reports(home, read_window(home / SETTINGS_FILE), DECISIONS)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output = _refuse("error", f"{type(error).__name__}: {error}")
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


def main() -> int:
    return run_reader_report_cli(
        sys.argv[1:],
        home=Path.home(),
        cwd=Path.cwd(),
        env=os.environ,
        now=lambda: datetime.now(UTC),
        runner=subprocess.run,
        rng=random.Random(),
        log=log_unusual_event,
    )


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {COMMAND}", file=sys.stderr)
    sys.exit(2)
