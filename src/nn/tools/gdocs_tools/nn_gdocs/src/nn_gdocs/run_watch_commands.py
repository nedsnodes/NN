"""Run the nn-gdocs commands watch, human-edits-watch and entry-post."""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path
from typing import Any

from nn_gdocs.coordination_doc_entries_watch import READ_ERRORS, WatchState, print_first_read_error, watch
from nn_gdocs.coordination_doc_entries_watch import default_state_file_path as default_watch_state_file_path
from nn_gdocs.coordination_doc_entry_post import check_recipient_count, normalize_entry_body, normalize_recipients, post_entry, validate_sender
from nn_gdocs.doc_and_folder_ids__common import extract_doc_and_tab
from nn_gdocs.google_docs_client import GoogleDocsClient
from nn_gdocs.human_edits_doc_snapshot__common import parse_doc_snapshot
from nn_gdocs.human_edits_watch import print_first_human_edits_read_error, watch_human_edits
from nn_gdocs.human_edits_watch_state__common import build_state_snapshot, default_state_file_path
from nn_gdocs.ignored_accounts__common import resolve_ignored_accounts
from nn_gdocs.print_cli_result__common import _print_json, _replace_titles_by_ids, _with_output_state


def _run_watch(args: argparse.Namespace) -> int:
    """Run ``watch`` with a fresh client per read, so hour-long OAuth tokens refresh."""
    if not math.isfinite(args.interval) or args.interval < 0:
        raise ValueError("--interval must be a finite number of seconds, 0 or more.")
    if args.max_errors < 1:
        raise ValueError("--max-errors must be 1 or more.")
    if args.recipient is not None and not args.recipient.strip():
        raise ValueError("--to must not be empty.")
    if args.sender is not None and not args.sender.strip():
        raise ValueError("--from must not be empty.")

    if args.no_state_file and args.state_file is not None:
        raise ValueError("Cannot pass both --state-file and --no-state-file.")
    sender = args.sender.strip() if args.sender is not None else None
    recipient = args.recipient.strip() if args.recipient is not None else None
    try:
        _replace_titles_by_ids(args)
    except READ_ERRORS as exc:
        print_first_read_error(exc, sys.stdout)
        return 1
    state = None
    if not args.no_state_file:
        # The tab a read uses: --tab, else a ?tab= in the URL, so watches on two tabs never share state.
        doc_id, url_tab = extract_doc_and_tab(args.doc)
        tab = args.tab or url_tab
        scope = {"doc": doc_id, "tab": tab, "from": sender, "to": recipient}
        path = args.state_file or default_watch_state_file_path(doc_id, tab, sender, recipient)
        state = WatchState(path, scope)

    def read_text() -> str:
        with GoogleDocsClient(account=args.account) as client:
            return str(client.read_doc(args.doc, tab_id=args.tab)["text"])

    try:
        return watch(
            read_text,
            sender=sender,
            recipient=recipient,
            interval=args.interval,
            once=args.once,
            max_errors=args.max_errors,
            out=sys.stdout,
            state=state,
        )
    except KeyboardInterrupt:
        return 130


def _run_human_edits_watch(args: argparse.Namespace) -> int:
    """Run ``human-edits-watch`` with fresh clients per probe/read so OAuth tokens auto-refresh."""
    if not math.isfinite(args.interval) or args.interval <= 0:
        raise ValueError("--interval must be a finite number of seconds > 0.")
    if not math.isfinite(args.quiet_seconds) or args.quiet_seconds < 0:
        raise ValueError("--quiet-seconds must be a finite number of seconds >= 0.")
    if not math.isfinite(args.settle_seconds) or args.settle_seconds < 0:
        raise ValueError("--settle-seconds must be a finite number of seconds >= 0.")
    if args.max_errors < 1:
        raise ValueError("--max-errors must be 1 or more.")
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
            max_errors=args.max_errors,
            once=args.once,
            include_unsettled=args.include_unsettled,
            tab_id=effective_tab,
            tab_id_only=tab_id_only,
            state_file=effective_state_file,
            out=sys.stdout,
            err=sys.stderr,
        )
    except KeyboardInterrupt:
        return 130


def _run_entry_post(args: argparse.Namespace) -> int:
    """Append a dated addressed coordination entry and print one JSON line."""
    recipients = normalize_recipients(args.recipients)
    check_recipient_count(recipients, all_must_act=args.all_must_act)
    sender = validate_sender(args.sender) if args.sender is not None else None
    if args.text is None or args.text == "-":
        if args.text is None and sys.stdin.isatty():
            raise ValueError("Entry body is required: pass TEXT or pipe body on stdin.")
        raw_body = sys.stdin.read()
    else:
        raw_body = args.text
    body = normalize_entry_body(raw_body)
    _replace_titles_by_ids(args)
    with GoogleDocsClient(account=args.account) as client:
        result = post_entry(
            client,
            args.doc,
            recipients=recipients,
            body=body,
            sender=sender,
            tab_id=args.tab,
            dry_run=args.dry_run,
            all_must_act=args.all_must_act,
        )
    _print_json(_with_output_state(result), compact=True)
    return 0


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
