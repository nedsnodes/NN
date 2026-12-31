"""Compare docs with what cold reads found in them, and show how much each reader finds and how much of it is taken.

The log has two files: runs.jsonl, with a line for each review, and outcomes.jsonl, with a line for each time that it became known what became of a review's
findings (nn.common.review_results_log__common writes both). prose_review__contract, section 11, says the rest.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn import log_output_state
from nn.common.command_frame__common import ToolArgumentParser, run_and_print_tool_output
from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.common.review_results_log__common import KINDS, LOG_FOLDER, OUTCOMES_FILE, RUNS_FILE, ReviewOutcome, log_review_outcome
from nn.pinfo.prose_review.changed_docs_cold_read.page_queue import QUEUE_LOG
from nn.pinfo.prose_review.changed_paragraphs_cold_read.doc_changed_paragraphs import NN_GDOCS
from nn.pinfo.prose_review.review_results.cold_read_run_line__common import compare_form, stands_in
from nn.pinfo.prose_review.review_results.review_results_table import build_rows, show_table, show_value

TOOL_NAME = "review_results"
COMMAND = f"uv run --project ~/NN python -m nn.pinfo.prose_review.{TOOL_NAME}"
GATE_FOLDER = Path("/var/lib/nn-merge-gate/code-review/review_results")  # code reviews run as another Unix user, and write there
TOO_YOUNG, TOO_OLD = timedelta(hours=3), timedelta(hours=48)  # a page's fixes are mostly made in between
DOCS_AT_ONCE = 2  # Google's quota is that of all agents of an account together
EXIT_CODES = {"settled": 0, "reported": 0}
_FIELDS = {
    RUNS_FILE: ("run_id", "at", "kind", "target", "readers", "findings"),
    OUTCOMES_FILE: ("run_id", "at", "source", "results"),
    QUEUE_LOG.name: (
        "at",
        "queue_length",
        "docs_held_back_by_owner_limit",
        "owners_with_two_unrecorded_docs",
        "longest_waiting_doc",
        "longest_waiting_since",
        "reads_per_run",
    ),
}

Json = dict[str, Any]


def read_log(name: str, folders: Sequence[Path], warnings: list[str]) -> list[Json]:
    """The lines of this file in all folders. One that can't be used is left out, and counted in warnings."""
    lines = []
    for folder in folders:
        file, unusable = folder / name, 0
        for text in file.read_text(encoding="utf-8", errors="replace").split("\n") if file.exists() else []:
            if not text.strip():
                continue
            try:
                line = json.loads(text)
                datetime.fromisoformat(line["at"])
                lines.append({**line, **{field: line[field] for field in _FIELDS[name]}})
            except (ValueError, TypeError, KeyError):
                unusable += 1
        if unusable:
            warnings.append(f"lines of {file} that can't be read, and are left out: {unusable}.")
    return lines


def settle(home: Path, gate_folder: Path, now: datetime, runner: Callable[..., subprocess.CompletedProcess], *, dry_run: bool) -> Json:
    """Write for each cold read of a doc whether the quotes of its findings still stand there."""
    warnings: list[str] = []
    folders = [home / LOG_FOLDER, gate_folder]
    has_outcome = {line["run_id"] for line in read_log(OUTCOMES_FILE, folders, warnings)}
    due: dict[str, list[Json]] = {}
    left = 0
    for run in read_log(RUNS_FILE, folders, warnings):
        age = now - datetime.fromisoformat(run["at"])
        if run["target"]["type"] != "google_doc" or run.get("settled_by") != "text" or not run["findings"] or run["run_id"] in has_outcome or age > TOO_OLD:
            continue
        if age < TOO_YOUNG:
            left += 1
        else:
            due.setdefault(run["target"]["id"], []).append(run)

    def read_text(doc_id: str) -> str | None:
        try:
            check, why = run_nn_gdocs(["check_cold_read", doc_id, "--with_text"], account="claude", nn_gdocs=home / NN_GDOCS, run=runner), "it gave no text"
        except NnGdocsError as error:  # its exit code only says whether a read is due
            check, why = error.output or {}, str(error)
        text = check.get("text")
        if isinstance(text, str) and text:
            return text
        warnings.append(f"the doc {doc_id} couldn't be read, so its reads are tried again until they are {TOO_OLD // timedelta(hours=1)} hours old: {why}")
        return None

    with ThreadPoolExecutor(DOCS_AT_ONCE) as pool:
        texts = list(pool.map(read_text, due))
    if len(texts) >= 2 and not any(texts):  # one alone can be in the trash
        raise OSError(f"none of the {len(texts)} docs could be read, so nothing is settled, and the next start tries it again. {warnings[-1]}")
    settled = 0
    for runs, text in zip(due.values(), texts, strict=True):
        if text is None:
            left += len(runs)
            continue
        text_form = compare_form(text)
        for run in runs:
            results = {finding["id"]: compare_quote(finding, text_form) for finding in run["findings"]}
            outcome = ReviewOutcome(run_id=run["run_id"], at=now.isoformat(timespec="seconds"), source="text", results=results)
            if not dry_run and not log_review_outcome(outcome, home=home):
                raise OSError(f"{home / LOG_FOLDER / OUTCOMES_FILE} couldn't be written, so only {settled} runs are settled")
            settled += 1
    return {"output_state": "settled", **({"dry_run": True} if dry_run else {}), "runs_settled": settled, "runs_left": left, "warnings": warnings}


def compare_quote(finding: Json, text_form: str) -> str:
    if not finding.get("quote") or not finding["quote_found"]:
        return "unknown"
    return "quote_stands" if stands_in(finding["quote"], text_form) else "quote_gone"


def report(home: Path, gate_folder: Path, now: datetime, *, by: str, kind: str | None, days: int) -> Json:
    warnings: list[str] = []
    folders = [home / LOG_FOLDER, gate_folder]
    runs = [
        run
        for run in read_log(RUNS_FILE, folders, warnings)
        if (run["kind"] == kind if kind else run["kind"] != "reader_choice") and now - datetime.fromisoformat(run["at"]) <= timedelta(days=days)
    ]
    queue = [
        {field: line[field] for field in _FIELDS[QUEUE_LOG.name]}
        for line in read_log(QUEUE_LOG.name, [home / QUEUE_LOG.parent], warnings)
        if now - datetime.fromisoformat(line["at"]) <= timedelta(days=days)
    ]
    return {"output_state": "reported", "rows": build_rows(runs, read_log(OUTCOMES_FILE, folders, warnings), by), "queue": queue, "warnings": warnings}


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        description="How much each reader of our reviews finds, and how much of it is taken. Exit 0 if the command did its work, 2 if something failed.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    settle_parser = commands.add_parser(
        "settle",
        help="for each cold read of a Google Doc that ended 3 to 48 hours ago, write whether the quotes of its findings still stand in the doc",
        description="A timer runs this every 4 hours. Exit 0 if it ran, also if there was nothing to settle, 2 if the log can't be read or written, or if none of several docs could be read.",
    )
    settle_parser.add_argument("--dry_run", action="store_true", help="read the docs and count, but write nothing")
    report_parser = commands.add_parser(
        "report",
        help="the table, and how long the queue of changed_docs_cold_read is",
        description="One row for each group, kind of review and reader, the newest group first. Exit 0, also if there is no review, or 2 if the log can't be read. "
        "taken_share counts what the owner recorded as taken. quote_gone_share counts the findings whose quote no longer stands in the text some hours later, which is no exact count: "
        "it misses a third of the real fixes, and a quarter of what it counts is something else, but the share comes out about right (17.8% against 20.3% on 8,834 findings), "
        "and a little lower for defect_hunt than for others. Never add up the two shares. prose_review__contract, section 11, defines every column.",
    )
    report_parser.add_argument("--by", choices=("week", "prompt_version"), default="week", help="what a group is (default: week, from Monday, UTC)")
    report_parser.add_argument("--kind", choices=KINDS, help="only this kind of review (default: all except reader_choice)")
    report_parser.add_argument("--days", type=int, default=56, metavar="N", help="the reviews of the last N days (default: 56)")
    report_parser.add_argument("--format", choices=("text", "json"), default="text", help="a table to read, or one JSON object (default: text)")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    home: Path | None = None,
    gate_folder: Path = GATE_FOLDER,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> int:
    args = build_parser().parse_args(argv)
    home = home or Path.home()
    if args.command == "settle":
        return run_and_print_tool_output(TOOL_NAME, lambda: settle(home, gate_folder, now(), runner, dry_run=args.dry_run), EXIT_CODES)

    def work() -> Json:
        return report(home, gate_folder, now(), by=args.by, kind=args.kind, days=args.days)

    if args.format == "json":
        return run_and_print_tool_output(TOOL_NAME, work, EXIT_CODES)
    try:
        output = work()
    except Exception as error:  # noqa: BLE001 - whatever goes wrong, the caller gets a line and exit code 2
        print(f"{TOOL_NAME}: error: {type(error).__name__}: {error}", file=sys.stderr)
        log_output_state("error")
        return 2
    print(show_table(output["rows"]) if output["rows"] else "No reviews in the log for these options.")
    print("\nOnly the reviews made on this machine are in this table.")
    if output["queue"]:
        print(f"\nThe queue of changed_docs_cold_read: {', '.join(f'{field} {show_value(value)}' for field, value in output['queue'][-1].items())}")
    for warning in output["warnings"]:
        print(f"{TOOL_NAME}: warning: {warning}", file=sys.stderr)
    log_output_state(output["output_state"])
    return 0


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {COMMAND}", file=sys.stderr)
    sys.exit(2)
