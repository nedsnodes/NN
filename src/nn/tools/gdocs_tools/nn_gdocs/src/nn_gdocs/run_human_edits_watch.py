"""Run the nn-gdocs command human-edits-watch."""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path
from typing import Any

from nn_gdocs.doc_and_folder_ids__common import extract_doc_and_tab
from nn_gdocs.google_docs_client import GoogleDocsClient
from nn_gdocs.human_edits_doc_snapshot__common import parse_doc_snapshot
from nn_gdocs.human_edits_watch import MAX_ERRORS, READ_ERRORS, print_first_human_edits_read_error, watch_human_edits
from nn_gdocs.human_edits_watch_state__common import build_state_snapshot, default_state_file_path
from nn_gdocs.ignored_accounts__common import resolve_ignored_accounts
from nn_gdocs.print_cli_result__common import DOC_HELP, CommandList, _print_json, _replace_titles_by_ids


def _run_human_edits_watch(args: argparse.Namespace, _parser: argparse.ArgumentParser) -> int:
    """Run ``human-edits-watch`` with fresh clients per probe/read so OAuth tokens auto-refresh."""
    if not math.isfinite(args.interval) or args.interval <= 0:
        raise ValueError("--interval must be a finite number of seconds > 0.")
    if not math.isfinite(args.quiet_seconds) or args.quiet_seconds < 0:
        raise ValueError("--quiet-seconds must be a finite number of seconds >= 0.")
    if not math.isfinite(args.settle_seconds) or args.settle_seconds < 0:
        raise ValueError("--settle-seconds must be a finite number of seconds >= 0.")
    if args.tab is not None and not args.tab.strip():
        raise ValueError("--tab must not be empty.")
    if args.no_state_file and args.state_file is not None:
        raise ValueError("Cannot pass both --state-file and --no-state-file.")

    try:
        _replace_titles_by_ids(args)
    except READ_ERRORS as exc:
        if args.print_state:
            raise
        print_first_human_edits_read_error(exc, sys.stdout, sys.stderr)
        return 1
    doc_id, url_tab = extract_doc_and_tab(args.doc)
    effective_tab = args.tab.strip() if args.tab is not None else url_tab
    tab_id_only = args.tab is None and url_tab is not None

    def _probe_version() -> dict[str, Any]:
        with GoogleDocsClient(account=args.account) as c:
            return c.probe_file_version(doc_id)

    def _list_comments(since: str | None) -> list[dict[str, Any]]:
        with GoogleDocsClient(account=args.account) as c:
            return c.list_comments_since(doc_id, start_modified_time=since)

    def _read_raw_doc() -> dict[str, Any]:
        with GoogleDocsClient(account=args.account) as c:
            return c.get_raw_doc(doc_id, include_comments=True, suggestions_view_mode="SUGGESTIONS_INLINE")

    if args.print_state:
        meta = _probe_version()
        comments = _list_comments(None)
        raw_doc = _read_raw_doc()
        snap = parse_doc_snapshot(raw_doc, comments=comments, tab_id=effective_tab, tab_id_only=tab_id_only)
        _print_json(build_state_snapshot(meta=meta, snapshot=snap, comments=comments), compact=True)
        return 0

    def _resolve_identity(acct: str) -> dict[str, Any]:
        with GoogleDocsClient(account=acct) as c:
            return c.get_drive_user_identity()

    ignored = resolve_ignored_accounts(
        args.ignore_accounts,
        config_path=args.ignore_accounts_file,
        resolve_identity=_resolve_identity,
    )

    effective_state_file: Path | None
    if args.no_state_file:
        effective_state_file = None
    elif args.state_file is not None:
        effective_state_file = args.state_file
    else:
        effective_state_file = default_state_file_path(doc_id)

    try:
        return watch_human_edits(
            probe_version=_probe_version,
            list_comments=_list_comments,
            read_raw_doc=_read_raw_doc,
            ignored_accounts=ignored,
            interval=args.interval,
            quiet_seconds=args.quiet_seconds,
            settle_seconds=args.settle_seconds,
            once=args.once,
            tab_id=effective_tab,
            tab_id_only=tab_id_only,
            state_file=effective_state_file,
            out=sys.stdout,
            err=sys.stderr,
        )
    except KeyboardInterrupt:
        return 130


def add_human_edits_watch_command(sub: CommandList) -> None:
    wh = sub.add_parser(
        "human-edits-watch",
        help="Monitor a Google Doc for human answers, comments, replies, suggestions, and prose edits (one JSON line per event).",
        description=(
            "Poll lightweight Drive version metadata + comments delta without spending model tokens, "
            "print nothing when quiet, and emit one JSON line per settled human event "
            "(kind: answer, comment, reply, suggestion, or text). "
            f"Exit 0 after emitting with --once or --print-state, 1 if the first read fails or {MAX_ERRORS} later ones in a row, 2 on invalid arguments, 130 on Ctrl-C."
        ),
    )
    wh.add_argument("doc", help=DOC_HELP)
    wh.add_argument("--tab", help="Optional tab ID or title.")
    wh.add_argument(
        "--ignore-accounts",
        action="append",
        help=(
            "Comma-separated or repeated agent accounts to ignore (configured local nn-gdocs account names, "
            "emails, users/<id>, or name:<display name>). Unknown bare account names are refused. "
            "Defaults to ~/.config/nedsnodes/human-edits-watch.json if present, else all locally configured nn-gdocs accounts."
        ),
    )
    wh.add_argument(
        "--ignore-accounts-file",
        type=Path,
        help="Optional JSON config file listing ignore_accounts / ignore_emails / ignore_display_names.",
    )
    wh.add_argument(
        "--state-file",
        type=Path,
        help=(
            "JSON state file persisting emitted answers and tracked comments across --once "
            "and restarts (default: ~/.local/state/nn-gdocs/human-edits-watch/<doc_id>.json)."
        ),
    )
    wh.add_argument(
        "--no-state-file",
        action="store_true",
        help="Disable state-file persistence (start fresh from the live doc on every launch).",
    )
    wh.add_argument("--interval", type=float, default=10.0, help="Seconds between lightweight probes (default: 10).")
    wh.add_argument(
        "--quiet-seconds",
        type=float,
        default=60.0,
        help="Seconds of quiet after a human edit before flushing non-answer prose/suggestions (default: 60).",
    )
    wh.add_argument(
        "--settle-seconds",
        type=float,
        default=180.0,
        help="Seconds of doc-wide quiet after which an Answer: line without a later answer below it settles (default: 180).",
    )
    wh.add_argument("--once", action="store_true", help="Exit 0 after the first poll tick that emits event(s).")
    wh.add_argument(
        "--print-state",
        action="store_true",
        help="Print one compact JSON line with current parsed answers and hashes, then exit 0 immediately.",
    )
    wh.set_defaults(run_without_client=_run_human_edits_watch)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs human-edits-watch --help\n")
    sys.exit(2)
