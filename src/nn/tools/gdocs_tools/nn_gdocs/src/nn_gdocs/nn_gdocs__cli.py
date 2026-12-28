"""Command-line interface for nn-gdocs (conforms to NN How to Write a Tool §3)."""

from __future__ import annotations

import argparse
import datetime as dt
import difflib
import json
import math
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx

from nn_gdocs.agent_oauth_tokens import (
    client_secret_path,
    config_dir,
    list_accounts,
    login,
    read_token_metadata,
    refresh_token_expires_in,
    token_path,
)
from nn_gdocs.check_table_widths import check_table_widths
from nn_gdocs.cold_read_check import MAX_WORDS_CHANGED, RECORDS_FOLDER
from nn_gdocs.coordination_doc_entries_watch import READ_ERRORS, WatchState, print_first_read_error, watch
from nn_gdocs.coordination_doc_entries_watch import default_state_file_path as default_watch_state_file_path
from nn_gdocs.coordination_doc_entry_post import (
    check_recipient_count,
    normalize_entry_body,
    normalize_recipients,
    post_entry,
    validate_sender,
)
from nn_gdocs.dead_threads_delete import delete_dead_threads
from nn_gdocs.doc_and_folder_ids__common import extract_doc_and_tab
from nn_gdocs.doc_change_list_apply import apply_doc_change_list
from nn_gdocs.doc_draft import apply_draft, save_draft
from nn_gdocs.doc_drive_values_change import CHANGES_LOG, change_notified_agents, record_approval, record_full_review, set_doc_owner
from nn_gdocs.doc_old_versions import add_version_commands, run_version_command
from nn_gdocs.doc_read_trim import drop_closed_threads, lines_with_words, trim_doc_read
from nn_gdocs.docs_text_find import find_text_in_docs, is_text_to_find
from nn_gdocs.docs_text_save import save_docs_text
from nn_gdocs.drive_changes import list_drive_changes
from nn_gdocs.google_docs_client import (
    FOUND_BESIDE_FIELDS,
    FOUND_DOC_FIELDS,
    GoogleDocsClient,
    WriteResult,
    add_threads_awaiting_agent,
    agent_account_matcher,
    find_doc_id_of_title,
    found_by_title,
)
from nn_gdocs.human_edits_doc_snapshot__common import parse_doc_snapshot
from nn_gdocs.human_edits_watch import print_first_human_edits_read_error, watch_human_edits
from nn_gdocs.human_edits_watch_state__common import build_state_snapshot, default_state_file_path
from nn_gdocs.ignored_accounts__common import resolve_ignored_accounts
from nn_gdocs.link_doc_names import link_doc_names
from nn_gdocs.nn_agents_config import nn_folder
from nn_gdocs.nn_gdocs_errors import (
    AmbiguousTextError,
    ApiNotFoundError,
    ExportTargetExistsError,
    HeaderLossRefusedError,
    RenameRefusedError,
    ReplyRefusedError,
    RevisionConflictError,
    SoleEditorRefusedError,
    SuggestionAcceptRefusedError,
    SuggestTagRefusedError,
    TargetNotFoundError,
    ThreadSettleRefusedError,
)
from nn_gdocs.notified_agents import note_calling_agent_after
from nn_gdocs.plan_table_column_widths__common import DEFAULT_MAX_TABLE_WIDTH_PT, DEFAULT_MIN_COL_PT, WIDE_MAX_TABLE_WIDTH_PT
from nn_gdocs.rename_docs import rename_doc_and_links, rename_docs
from nn_gdocs.writing_guide_print import print_writing_guide

_TOOL_NAME = "nn-gdocs"


def _one_line(exc: BaseException) -> str:
    return " ".join(str(exc).split()) or type(exc).__name__


DOC_HELP = "Document ID or URL, or the doc's exact title in the NN folder, such as NN_glossary."


def _print_json(data: dict[str, Any], *, compact: bool = False) -> None:
    if found := found_by_title.get({}):
        data = {"output_state": data["output_state"], **found, **data} if "output_state" in data else {**found, **data}
    if compact:
        print(json.dumps(data, ensure_ascii=False))
    else:
        print(json.dumps(data, indent=2, ensure_ascii=False))


def _with_output_state(data: dict[str, Any], state: str = "ok") -> dict[str, Any]:
    if "output_state" in data:
        return data
    return {"output_state": state, **data}


def _with_how_to_change(result: WriteResult) -> dict[str, Any]:
    """Return a write's result as the command prints it, with the rules for changing the doc near the top, as in a read."""
    return {"output_state": result.output_state, "how_to_change": result.how_to_change, **result.model_dump()}


OCCURRENCE_HELP = "Which match to use, counted from 1. Without it, text that occurs more than once is refused."
EDIT_MODE_HELP = (
    "auto (default): a direct edit, except on a doc whose header carries #suggest: there, only a change wholly inside one header line is "
    "direct, unless it touches the #edit or #suggest tag, and any other is a Suggested Edit. edit: always direct; on a #suggest doc, "
    "only for PAC (NN_glossary)."
)


def _is_plain_text_read(args: argparse.Namespace) -> bool:
    """Whether the command is a read whose stdout holds only text of the doc, so nothing else, such as an error, may be printed there."""
    return args.command == "read" and (args.format or ("text" if args.lines_with else "json")) == "text"


def _say_that_lines_are_plain_text(args: argparse.Namespace) -> None:
    """Say on stderr that read --lines_with gives no JSON, for an agent whose JSON parser is about to fail on stdout."""
    if args.command == "read" and args.lines_with and not args.format:
        print(f"{_TOOL_NAME}: --lines_with prints plain text on stdout; --format json gives JSON.", file=sys.stderr)


def _print_text_of_read(args: argparse.Namespace, read: dict[str, Any]) -> None:
    """Print only the text of a read, and on stderr what an agent must not miss from the rest."""
    trimmed = trim_doc_read(read, section=args.section, tail_chars=args.tail_chars)
    print(trimmed["text"], flush=True)
    for warning in (*trimmed.get("warnings", ()), *filter(None, [trimmed.get("threads_awaiting_agent_warning")])):
        print(f"{_TOOL_NAME}: {warning}", file=sys.stderr)
    tag = read["how_to_change"].split()[0]
    waiting = len(trimmed["threads_awaiting_agent"])
    print(f"{_TOOL_NAME}: {tag} doc" + (f"; threads_awaiting_agent: {waiting} (read without --format gives them)" if waiting else ""), file=sys.stderr)


def _edit_write_mode(mode: str) -> str:
    """Map an edit command's --mode to the client's write mode: auto follows the doc's tag, edit forces EDIT."""
    return "AUTO" if mode == "auto" else "EDIT"


def _replace_titles_by_ids(args: argparse.Namespace) -> None:
    """Put the doc's ID in place of its exact title in the arguments, and note both for the result, so that a wrong doc shows at once."""
    found: dict[str, str] = {}
    for argument, fields in (("doc", FOUND_DOC_FIELDS), ("beside", FOUND_BESIDE_FIELDS)):
        if doc_ref := getattr(args, argument, None):
            doc_id, title = find_doc_id_of_title(doc_ref, lambda: GoogleDocsClient(account=args.account))
            if title:
                setattr(args, argument, doc_id)
                found |= zip(fields, (title, doc_id), strict=True)
    found_by_title.set(found)
    if found and (args.command in {"watch", "human-edits-watch"} or _is_plain_text_read(args)):  # their stdout has a form of its own
        print(f"{_TOOL_NAME}: {found['resolved_from_title']!r} is the doc {found['document_id']}", file=sys.stderr)
        found_by_title.set({})


def _default_folder(explicit: str | None) -> str | None:
    return explicit or nn_folder()


# auth status warns when a refresh token has fewer hours left than this (two days' notice).
REFRESH_TOKEN_WARN_HOURS = 48


def _run_auth_status(explicit_account: str | None) -> int:
    """Verify token refreshability and Google userinfo for one or all accounts."""
    try:
        cfg_dir = str(config_dir())
        secret_exists = client_secret_path().exists()
    except (OSError, RuntimeError, ValueError) as exc:
        msg = f"Failed to resolve nn-gdocs configuration directory: {exc}"
        print(f"{_TOOL_NAME}: {msg}", file=sys.stderr)
        _print_json(
            {
                "output_state": "error",
                "ok": False,
                "config_dir": None,
                "client_secret_exists": False,
                "accounts": [],
                "error": msg,
                "reasons": [msg],
            }
        )
        return 2

    if explicit_account is not None:
        accounts = [explicit_account]
    else:
        try:
            accounts = list_accounts()
        except OSError as exc:
            msg = f"Failed to list configured accounts: {exc}"
            print(f"{_TOOL_NAME}: {msg}", file=sys.stderr)
            _print_json(
                {
                    "output_state": "error",
                    "ok": False,
                    "config_dir": cfg_dir,
                    "client_secret_exists": secret_exists,
                    "accounts": [],
                    "error": msg,
                    "reasons": [msg],
                }
            )
            return 2

    if not accounts:
        msg = "No authenticated accounts found. Run: nn-gdocs auth login <account>"
        print(f"{_TOOL_NAME}: {msg}", file=sys.stderr)
        _print_json(
            {
                "output_state": "unhealthy",
                "ok": False,
                "config_dir": cfg_dir,
                "client_secret_exists": secret_exists,
                "accounts": [],
                "error": msg,
                "reasons": [msg],
            }
        )
        return 1

    results: list[dict[str, Any]] = []
    reasons: list[str] = []
    warnings: list[str] = []
    all_ok = True
    for acct in accounts:
        entry: dict[str, Any] = {"account": acct}
        try:
            entry["token_path"] = str(token_path(acct))
        except ValueError:
            pass

        try:
            meta = read_token_metadata(acct)
            entry["has_refresh_token"] = bool(meta.get("has_refresh_token"))
        except (OSError, ValueError, TypeError):
            entry["has_refresh_token"] = False

        try:
            with GoogleDocsClient(account=acct, force_refresh=True) as client:
                who = client.whoami()
            email = who.get("email")
            if not email:
                raise RuntimeError(f"Google userinfo did not return an email address for account {acct!r}.")
            entry["status"] = "ok"
            entry["email"] = email
            entry["has_refresh_token"] = True
            try:
                expires_in = refresh_token_expires_in(acct)
            except (RuntimeError, OSError, ValueError, TypeError) as exc:
                # The token works; only the optional expiry lookup failed, so warn without failing the account.
                expires_in = None
                entry["refresh_token_expiry_error"] = _one_line(exc)
                warnings.append(f"{acct}: could not check the refresh token expiry: {_one_line(exc)}")
            if expires_in is not None:
                expires_at = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=expires_in)
                entry["refresh_token_expires_at"] = expires_at.isoformat(timespec="minutes").replace("+00:00", "Z")
                hours = expires_in / 3600
                warning = (
                    f"{acct}: refresh token expires in {hours:.1f} h ({entry['refresh_token_expires_at']}): a 7-day grant from when "
                    f"the OAuth app was in Testing. Publish the app In production, then run: nn-gdocs auth login {acct}"
                )
                if hours < REFRESH_TOKEN_WARN_HOURS:
                    entry["warning"] = warning
                    warnings.append(warning)
        except (RuntimeError, FileNotFoundError, ValueError, TypeError, OSError, httpx.HTTPError) as exc:
            err_text = _one_line(exc)
            entry["status"] = "error"
            entry["error"] = err_text
            reasons.append(f"{acct}: {err_text}")
            all_ok = False

        results.append(entry)

    payload: dict[str, Any] = {
        "output_state": "ok" if all_ok else "unhealthy",
        "ok": all_ok,
        "config_dir": cfg_dir,
        "client_secret_exists": secret_exists,
        "accounts": results,
    }
    if warnings:
        payload["warnings"] = warnings
    if reasons:
        payload["reasons"] = reasons
    for line in warnings + reasons:
        print(f"{_TOOL_NAME}: {line}", file=sys.stderr)
    _print_json(payload)
    return 0 if all_ok else 1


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


def _time_with_zone(value: str) -> dt.datetime:
    try:
        time = dt.datetime.fromisoformat(value)
    except ValueError:
        time = None
    if time is None or time.tzinfo is None:
        raise argparse.ArgumentTypeError(f"{value!r} isn't an ISO 8601 time with a time zone, such as 2026-12-24T15:36:00Z")
    return time


def _non_empty(value: str) -> str:
    if not value.strip():
        raise argparse.ArgumentTypeError("must not be empty")
    return value.strip()


class StoreOnce(argparse.Action):
    """Keep an option's one value, and refuse the option when it is given twice: argparse would silently keep only the last value."""

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace, values: Any, option_string: str | None = None) -> None:
        given = f"{self.dest} was given"
        if option_string and hasattr(namespace, given):
            raise argparse.ArgumentError(self, "given twice, but it takes one value; run the command once for each value")
        setattr(namespace, given, True)
        setattr(namespace, self.dest, values)


class NnGdocsParser(argparse.ArgumentParser):
    """argparse makes each subcommand's parser of this class too, so StoreOnce holds for every option that takes one value."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.register("action", None, StoreOnce)

    def _check_value(self, action: argparse.Action, value: Any) -> None:
        """argparse calls this for each value that has to be one of a few. For an unknown command, name the nearest ones above the usage."""
        if isinstance(action, argparse._SubParsersAction) and value not in action.choices and (near := _nearest_commands(value, action)):
            print(f"{_TOOL_NAME}: {value!r} is no command. Nearest: {' or '.join(near)}.", file=sys.stderr)
        super()._check_value(action, value)


def _command_names(commands: argparse._SubParsersAction[Any]) -> Iterator[str]:
    for parser in commands.choices.values():
        below = next((action for action in parser._actions if isinstance(action, argparse._SubParsersAction)), None)
        yield from _command_names(below) if below else [parser.prog.removeprefix(f"{_TOOL_NAME} ")]


def _nearest_commands(typed: str, commands: argparse._SubParsersAction[Any]) -> list[str]:
    """The one or two commands whose names are nearest to what was typed, best first. Of a name of two words, the second alone counts too."""

    def nearness(name: str) -> float:
        plain = [text.lower().replace("-", "_") for text in (typed, name, name.split()[-1])]
        return max(difflib.SequenceMatcher(None, plain[0], other).ratio() for other in plain[1:])

    near = sorted((name for name in _command_names(commands) if nearness(name) >= 0.6), key=nearness, reverse=True)[:2]
    return near[:1] if near and nearness(near[0]) == 1 else near


def build_parser() -> argparse.ArgumentParser:
    parser = NnGdocsParser(
        prog="nn-gdocs",
        description=(
            "Shared Google Docs CLI with native Suggested Edits and anchored comments. "
            "Exit 0 if the command succeeded, 1 if the target was not found / check failed / "
            "write was refused, 2 on usage, config, auth, API, or unexpected error "
            "(watch streams events and may exit 130 on Ctrl-C)."
        ),
        epilog=(
            "Read a doc before you change it, and follow how_to_change, which says what the doc's #edit or #suggest tag allows. read gives it, and so does the result of each command that "
            "places a change or a comment in a doc's text, except entry-post and link_doc_names, for a doc that you haven't read. Before your first change in a "
            "session, auth whoami must show your own agent account (agy, claude or codex) and its email, never the user's; if it doesn't, change nothing and tell "
            "whoever gave you the task."
        ),
    )
    parser.add_argument(
        "--account",
        "-a",
        help="Agent account name (or set NN_GDOCS_ACCOUNT, e.g. agy, claude, codex).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # auth
    auth_p = sub.add_parser(
        "auth",
        help="Manage per-agent Google OAuth logins.",
        description="Manage per-agent Google OAuth logins. Exit 0 if healthy/succeeded, 1 if unhealthy, 2 on error.",
    )
    auth_sub = auth_p.add_subparsers(dest="auth_cmd", required=True)
    login_p = auth_sub.add_parser(
        "login",
        help="Sign in a named agent via browser OAuth.",
        description="Sign in a named agent via browser OAuth. Exit 0 if signed in, 2 on error.",
    )
    login_p.add_argument("agent_name", help="Short handle, e.g. agy, claude, codex.")
    login_p.add_argument("--no-browser", action="store_true", help="Print URL instead of opening browser.")
    auth_sub.add_parser(
        "list",
        help="List locally authenticated agent accounts.",
        description="List locally authenticated agent accounts. Exit 0 on success, 2 on error.",
    )
    auth_sub.add_parser(
        "whoami",
        help="Verify active token identity against Google userinfo.",
        description="Verify active token identity. Exit 0 if authenticated, 2 on error.",
    )
    status_p = auth_sub.add_parser(
        "status",
        help="Force-refresh and verify all (or one) configured agent OAuth tokens.",
        description=(
            "Force-refresh and verify configured agent OAuth tokens. "
            "Exit 0 if all checked accounts are healthy, 1 if any account is unhealthy or none exist, 2 on config/OS error."
        ),
    )
    status_p.add_argument(
        "--account",
        "-a",
        dest="account_to_check",
        help="Optional single account handle to check (defaults to all saved accounts).",
    )

    # list-folder
    lf = sub.add_parser(
        "list-folder",
        help="List files in a shared Google Drive folder and the folders below it.",
        description='List files in a shared Drive folder and every folder below it (each file names its folder path) as {"output_state": "ok", "files": [...], "folders": [...]}; folders has the ID and path of each folder below. For a doc in the NN folder you need no ID: every command that takes one doc also takes its exact title. Exit 0 if listed, 1 if folder not found, 2 on error.',
    )
    lf.add_argument("folder", nargs="?", help="Folder ID or URL (defaults to the NN folder).")
    lf.add_argument(
        "--drive_values",
        action="store_true",
        help="Give each Google Doc drive_values: owner, owner_is_chosen, last_full_review and user_approval (each with time and fingerprint), as Drive holds them. null: Drive has none, but the doc's header may.",
    )
    lf.add_argument(
        "--open_to_anyone",
        action="store_true",
        help="Give each file open_to_anyone: true if anyone with its link can open it, without signing in as someone it is shared with; else false. null: Drive doesn't say, as for a file that this account can't edit.",
    )

    # check-table-widths
    twc = sub.add_parser(
        "check-table-widths",
        help="List Pageless tables wider than the cap in every doc in a folder and the folders below it.",
        description=(
            "Read every Google Doc in a Drive folder and every folder below it, and list its Pageless tables wider than the cap "
            "(a table wider than the reader's window scrolls sideways instead of wrapping). Fix one with format-tables. "
            "Exit 0 if none, 1 if any (or folder not found), 2 on error."
        ),
    )
    twc.add_argument("folder", nargs="?", help="Folder ID or URL (defaults to the NN folder).")
    twc.add_argument(
        "--max-width",
        type=float,
        default=WIDE_MAX_TABLE_WIDTH_PT,
        help=f"Widest allowed table in points (default: {WIDE_MAX_TABLE_WIDTH_PT:g}, the most format-tables gives a Pageless table).",
    )

    add_version_commands(sub, doc_help=DOC_HELP)

    # check_cold_read
    crc = sub.add_parser(
        "check_cold_read",
        help="Say whether a doc has changed since its last cold read.",
        description=(
            f"Compare a doc with the record of its last cold read, kept on ned-box in {RECORDS_FOLDER}. Prints output_state: current, "
            f"changed (more than {MAX_WORDS_CHANGED} words, counting pending suggestions but not the header), never, exempt (a kind of doc that "
            "needs no cold read, or one outside the NN folder) or unknown (reasons says why, such as a machine with no records folder). An exempt kind is "
            "decided first, before the record is read, and the NN folder is looked up only for changed or never. "
            "fingerprint stands for the text that this compares; pass it to doc_full_review_record after a full review of that text. "
            f"words_changed (which stops counting at {MAX_WORDS_CHANGED + 1}) and read_at are set when there is a record, and line is the reminder reads and edits show, or null. "
            "Exit 0 if current or exempt, 1 if changed or never (or the doc isn't found), 2 if unknown or on error."
        ),
    )
    crc.add_argument("doc", help=DOC_HELP)
    crc.add_argument("--with_text", action="store_true", help="Add text: what a cold read covers, with suggestions applied and the header left out.")

    # read
    rd = sub.add_parser(
        "read",
        help="Read doc text, inline suggestions, links, and open threads.",
        description="Read a Google Doc. threads_awaiting_agent, above the text, lists every open comment or suggestion thread "
        "whose last message is from a person. closed_threads_left_out counts the resolved comments and the accepted or rejected "
        "suggestions that the output leaves out. owner is the agent that looks after the doc. last_full_review and user_approval have time, and text_changed: whether "
        "the text below the header has changed since, or null if that isn't known. If Drive doesn't give these, drive_values_error says why. how_to_change says what the doc's #edit or #suggest tag allows. [[TITLE]] in the text is a link "
        "to the NN doc with that title, also in text that you write. <chip: WORDS> is a smart chip (a date, person, file or dropdown), which can't be found or changed as text. With --lines_with, stdout is plain text unless --format json is given. Plain text is empty if nothing is found or on an error. "
        "Exit 0 if read, 1 if the doc, the tab or a line with WORDS isn't found, or the doc kept changing during a read with --pending_suggestions apply (conflict), 2 on error.",
    )
    rd.add_argument("doc", help=DOC_HELP)
    rd.add_argument("--tab", help="Optional tab ID or title.")
    rd.add_argument(
        "--include-closed",
        action="store_true",
        help="Give closed threads too (resolved comments, accepted or rejected suggestions). With a trimmed read, only the kinds it asks for.",
    )
    rd.add_argument(
        "--link_addresses",
        action="store_true",
        help="Give every link's address, also of a link to an NN doc by its title, which otherwise reads as [[TITLE]]. For programs that need the addresses.",
    )
    rd.add_argument(
        "--lines_with",
        metavar="WORDS",
        action="append",
        help="Print only the lines that hold WORDS (any case, with or without the [[ and ]] around a doc's name), as plain text: each below its heading, a table's row also below the table's first row. "
        "Give it again for other WORDS: a line needs only one of them. With --section, only that section is searched.",
    )
    rd.add_argument(
        "--format",
        choices=["json", "text"],
        help="'json' gives JSON with --lines_with too: lines (the lines found) and text (what is otherwise printed). 'text' prints only the doc's text, "
        "or the part that --section or --tail-chars asks for. Default: text with --lines_with, else json.",
    )
    rd.add_argument(
        "--pending_suggestions",
        choices=["mark", "apply"],
        default="mark",
        help="'mark' (default) shows pending suggestions in the text as [+SUGGESTED_INS:...] and [-SUGGESTED_DEL:...]. 'apply' gives the text, header and links as if all were accepted, "
        "without marks, and lists their IDs in applied_suggestion_ids. It doesn't go with --include-suggestions. "
        "Agents follow a page with its pending suggestions in it, unless anyone with its link can open it (list-folder --open_to_anyone).",
    )
    trim = rd.add_argument_group(
        "trimmed read",
        "Any of these returns only what is asked for plus counts of open comments and suggestion threads, "
        "like the MCP gdocs_read; without them the full read is returned.",
    )
    narrow = trim.add_mutually_exclusive_group()
    narrow.add_argument("--section", help="Only the section under the first heading containing this text (any case).")
    narrow.add_argument("--tail-chars", type=int, help="Only the last N characters of the text.")
    narrow.add_argument("--outline-only", action="store_true", help="Only the headings.")
    trim.add_argument("--include-comments", action="store_true", help="Add the open comment threads.")
    trim.add_argument("--include-suggestions", action="store_true", help="Add the open suggestion threads.")
    trim.add_argument("--include-links", action="store_true", help="Add the links with their addresses, and show every address in the text too.")

    # probe-doc
    pd = sub.add_parser(
        "probe-doc",
        help="Lightweight Drive probe returning version, modified_time, last_modifying_user, and optional comments.",
        description="Probe a Google Doc's Drive metadata without fetching the full doc body. Exit 0 if probed, 1 if not found, 2 on error.",
    )
    pd.add_argument("doc", help=DOC_HELP)
    pd.add_argument("--since-modified-time", help="Optional RFC 3339 UTC timestamp; when set, includes comments modified since then.")
    pd.add_argument("--include-comments", action="store_true", help="Include all comments even without --since-modified-time.")

    # list-changes
    lc = sub.add_parser(
        "list-changes",
        help="List the files in the account's Drive that changed since an earlier call.",
        description=(
            "List the files that changed after TOKEN, with their modified_time, and give the token for the next call as next_token. "
            "A rename or a move is listed too, and one change can be listed twice: compare modified_time. Exit 0 if listed, 2 on error."
        ),
    )
    lc.add_argument("--since", metavar="TOKEN", help="The next_token of an earlier call. Without it, no change is listed, and next_token stands for now.")

    # watch
    wt = sub.add_parser(
        "watch",
        help="Print each new dated entry ([YYYY-MM-DD HH:MM ... — sender] or [... — sender → recipient]) added to a doc.",
        description=(
            "Stream new dated coordination entries as they settle (streaming exception to single-JSON stdout). "
            "Exit 0 after emitting with --once, 1 after read failure(s), 2 on invalid arguments, 130 on Ctrl-C."
        ),
    )
    wt.add_argument("doc", help=DOC_HELP)
    wt.add_argument("--tab", help="Optional tab ID or title.")
    wt.add_argument(
        "--from",
        dest="sender",
        help="Only report entries whose header names this sender, e.g. agy.",
    )
    wt.add_argument(
        "--to",
        dest="recipient",
        help="Only report entries addressed to this recipient (after → or ->), e.g. agy.",
    )
    wt.add_argument("--interval", type=float, default=60.0, help="Seconds between reads (default: 60).")
    wt.add_argument(
        "--once",
        action="store_true",
        help="Exit 0 after the first read that finds new entries (prints every entry it found).",
    )
    wt.add_argument(
        "--state-file",
        type=Path,
        help=(
            "JSON file recording the entries already printed, so a restart (--once, a re-armed watcher) delivers "
            "entries that were still settling or arrived in between, instead of skipping them "
            "(default: ~/.local/state/nn-gdocs/watch/<doc>__tab-__from-__to-<recipient>.json)."
        ),
    )
    wt.add_argument(
        "--no-state-file",
        action="store_true",
        help="Start fresh from the live doc on every launch (entries posted while no watch ran are not printed).",
    )
    wt.add_argument(
        "--max-errors",
        type=int,
        default=5,
        help="Exit 1 after this many failed reads in a row (default: 5).",
    )

    # human-edits-watch
    wh = sub.add_parser(
        "human-edits-watch",
        help="Monitor a Google Doc for human answers, comments, replies, suggestions, and prose edits (one JSON line per event).",
        description=(
            "Poll lightweight Drive version metadata + comments delta without spending model tokens, "
            "print nothing when quiet, and emit one JSON line per settled human event "
            "(kind: answer, comment, reply, suggestion, or text). "
            "Exit 0 after emitting with --once or --print-state, 1 after read failure(s), 2 on invalid arguments, 130 on Ctrl-C."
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
            "JSON state file persisting emitted answers and tracked comments across --once, --max-errors, "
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
        help="Seconds of quiet after a human edit before flushing non-answer prose/suggestions or unsettled answers (default: 60).",
    )
    wh.add_argument(
        "--settle-seconds",
        type=float,
        default=180.0,
        help="Seconds of doc-wide quiet after which an Answer: line without a later answer below it settles (default: 180).",
    )
    wh.add_argument(
        "--max-errors",
        type=int,
        default=10,
        help="Exit 1 with a JSON error line after this many consecutive probe/read failures (default: 10).",
    )
    wh.add_argument("--once", action="store_true", help="Exit 0 after the first poll tick that emits event(s).")
    wh.add_argument(
        "--print-state",
        action="store_true",
        help="Print one compact JSON line with current parsed answers and hashes, then exit 0 immediately.",
    )
    wh.add_argument(
        "--include-unsettled",
        action="store_true",
        help="Also emit Answer: edits with settled=false before they settle (default: emit only once settled).",
    )

    # entry-post
    ep = sub.add_parser(
        "entry-post",
        help=(
            "Append a dated addressed entry ([YYYY-MM-DD HH:MM TZ — SENDER → RECIPIENTS]) built from "
            "the clock and active account; refuses empty bodies or body lines starting with a dated header."
        ),
        description=(
            "Append a dated addressed coordination entry built from the system clock and active account, "
            "printing one JSON line. Exit 0 if posted (or dry-run previewed), 1 if target doc/tab not found, "
            "2 on usage, invalid handle/body, auth, or API error."
        ),
    )
    ep.add_argument("doc", help=DOC_HELP)
    ep.add_argument(
        "text",
        nargs="?",
        default=None,
        help="Entry body text (omit or pass '-' to read body from stdin; body lines must not start with a dated header).",
    )
    ep.add_argument(
        "--to",
        dest="recipients",
        action="append",
        required=True,
        help="Lowercase recipient handle(s), comma-separated or repeated (e.g. --to agy or --to agy,codex).",
    )
    ep.add_argument(
        "--from",
        dest="sender",
        default=None,
        help="Optional lowercase sender handle override for named agents sharing one Docs account (defaults to the signed-in account).",
    )
    ep.add_argument("--tab", help="Optional tab ID or title.")
    ep.add_argument(
        "--all-must-act",
        action="store_true",
        help=(
            "Allow more than 3 recipients: says each of them has work in this entry. Every addressed agent wakes, so without it entry-post refuses more than 3."
        ),
    )
    ep.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate inputs and print the formatted header JSON without appending to the doc.",
    )

    # export
    ex = sub.add_parser(
        "export",
        help="Export accepted Google Doc content to Markdown (.md).",
        description=(
            "Export accepted Google Doc content to Markdown via Docs API PREVIEW_WITHOUT_SUGGESTIONS "
            "(omitting pending Suggested Edits and comments by default). "
            "Exit 0 if exported, 1 if doc/tab not found or target exists without overwrite, 2 on error."
        ),
    )
    ex.add_argument("doc", help=DOC_HELP)
    ex.add_argument("-o", "--output", type=Path, help="Optional destination .md file path.")
    ex.add_argument("--tab", help="Optional tab ID or title.")
    ex.add_argument(
        "--pending-suggestions",
        choices=["exclude", "apply"],
        default="exclude",
        help=(
            "How to handle pending Suggested Edits: "
            "'exclude' (default, PREVIEW_WITHOUT_SUGGESTIONS) exports already-accepted text only; "
            "'apply' (PREVIEW_SUGGESTIONS_ACCEPTED) applies pending suggestions and lists applied_suggestion_ids."
        ),
    )

    # create
    cr = sub.add_parser(
        "create",
        help="Create a new Google Doc in a shared folder.",
        description="Create a new Google Doc. writing_guide in the result, if there, links the guide for that kind of page. Exit 0 if created, 1 if the folder or the --beside doc was not found, 2 on error.",
    )
    cr_title = cr.add_mutually_exclusive_group(required=True)
    cr_title.add_argument("title", nargs="?", metavar="TITLE", help="Document title.")
    cr_title.add_argument("--title", dest="title_option", metavar="TITLE", help="The same as TITLE without the option.")
    cr_place = cr.add_mutually_exclusive_group()
    cr_place.add_argument("--folder", help="Folder ID or URL (defaults to the NN folder).")
    cr_place.add_argument("--beside", metavar="DOC", help="Put the new doc in the same folder as this one (document ID, URL or exact title).")
    cr.add_argument("--from-md", type=Path, help="Optional Markdown file to import with formatting & links.")
    cr.add_argument(
        "--no-pageless",
        action="store_true",
        help="Keep default Google Docs Pages mode instead of enabling Pageless + tables fitted to the fewest lines.",
    )

    # suggest-replace / edit-replace
    for name, mode_desc in [
        ("suggest-replace", "Submit a native Suggested Edit replacing text."),
        ("edit-replace", "Replace live text directly (on a #suggest doc, a Suggested Edit unless only its header changes or --mode edit is passed)."),
    ]:
        rp = sub.add_parser(
            name,
            help=mode_desc,
            description=f"{mode_desc} Exit 0 if applied, 1 if doc/tab/text not found, the text occurs more than once, or the doc changed, 2 on error.",
        )
        rp.add_argument("doc", help=DOC_HELP)
        rp.add_argument("--find", required=True, help="Exact substring to replace.")
        rp.add_argument("--replace", required=True, help="Replacement text.")
        rp.add_argument("--occurrence", type=int, help=OCCURRENCE_HELP)
        rp.add_argument("--tab", help="Optional tab ID or title.")
        if name == "edit-replace":
            rp.add_argument(
                "--mode",
                choices=("auto", "edit"),
                default="auto",
                help=EDIT_MODE_HELP,
            )
        rp.add_argument(
            "--no-preserve-link",
            action="store_true",
            help="Do not preserve an existing hyperlink when replacing uniformly linked text.",
        )
        rp.add_argument(
            "--dry-run",
            action="store_true",
            help="Validate inputs and preview the edit without modifying the doc.",
        )

    # suggest-insert / edit-insert
    for name, mode_desc in [
        ("suggest-insert", "Submit a native Suggested Insertion after anchor text."),
        (
            "edit-insert",
            "Insert text after anchor text directly (on a #suggest doc, a Suggested Edit unless only its header changes or --mode edit is passed).",
        ),
    ]:
        ins = sub.add_parser(
            name,
            help=mode_desc,
            description=f"{mode_desc} Exit 0 if applied, 1 if doc/tab/anchor not found, the anchor occurs more than once, or the doc changed, 2 on error.",
        )
        ins.add_argument("doc", help=DOC_HELP)
        ins.add_argument("--after", required=True, help="Exact substring to insert after.")
        ins.add_argument("--text", required=True, help="Text to insert.")
        ins.add_argument("--occurrence", type=int, help=OCCURRENCE_HELP)
        ins.add_argument("--tab", help="Optional tab ID or title.")
        if name == "edit-insert":
            ins.add_argument(
                "--mode",
                choices=("auto", "edit"),
                default="auto",
                help=EDIT_MODE_HELP,
            )
        ins.add_argument(
            "--dry-run",
            action="store_true",
            help="Validate inputs and preview the insertion without modifying the doc.",
        )

    # edit-append
    ap = sub.add_parser(
        "edit-append",
        help="Append text to the end of a doc/tab.",
        description="Append text to a doc/tab. Exit 0 if appended, 1 if doc/tab not found, 2 on error.",
    )
    ap.add_argument("doc", help=DOC_HELP)
    ap.add_argument("--text", required=True, help="Text to append.")
    ap.add_argument("--suggest", action="store_true", help="Append as a Suggested Edit instead of live edit.")
    ap.add_argument("--tab", help="Optional tab ID or title.")
    ap.add_argument(
        "--mode",
        choices=("auto", "edit"),
        default="auto",
        help="auto (default): a Suggested Edit if the doc's header carries #suggest, else a direct edit. edit: always direct; on a #suggest doc, only for PAC (NN_glossary).",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate inputs and preview the append without modifying the doc.",
    )

    # edit-replace-all
    ra = sub.add_parser(
        "edit-replace-all",
        help="Replace an entire working doc/tab body in one live edit (requires --expected-revision-id).",
        description=(
            "Replace body below the first horizontal rule in one live edit. Without such a rule it replaces the whole tab. It is refused if that "
            "tab has header lines (Parent:, Index: or Owner:, or only tags such as #live, and those below), unless the new text starts with such lines too, with a #tag if the old ones have one, and with #suggest if they have that. "
            "Requires --expected-revision-id from a recent read and pins the batchUpdate with requiredRevisionId. "
            "Also runs Drive revisions.list as an extra sole-editor check (note: Drive merges Google Docs revisions, "
            "so that check can miss recent edits by others and is not a safety guarantee on its own). "
            "Exit 0 if replaced, 1 if refused or revision/target conflict, 2 on error."
        ),
    )
    ra.add_argument("doc", help=DOC_HELP)
    ra_src = ra.add_mutually_exclusive_group(required=True)
    ra_src.add_argument("--text", help="Full replacement text.")
    ra_src.add_argument(
        "--from-md",
        type=Path,
        help=(
            "Read replacement Markdown from a local file. Headings, top-level '- ' bullets, numbered lines from 1. up and inline links are formatted; "
            "tables and code fences go in as plain text, pipes and backticks included."
        ),
    )
    ra.add_argument(
        "--expected-revision-id",
        required=True,
        help="Required revision ID from a recent read; pinned via writeControl.requiredRevisionId so any concurrent edit fails cleanly.",
    )
    ra.add_argument("--tab", help="Optional tab ID or title.")
    ra.add_argument(
        "--mode",
        choices=("auto", "edit"),
        default="auto",
        help="auto (default): refused if the doc's header carries #suggest, else a direct edit. edit: always direct; on a #suggest doc, only for PAC (NN_glossary).",
    )
    ra.add_argument(
        "--dry-run",
        action="store_true",
        help="Run sole-editor/revision checks and preview the replace-all without modifying the doc.",
    )

    # doc_draft_save, doc_draft_apply
    ds = sub.add_parser(
        "doc_draft_save",
        help="Save a doc's text as a Markdown file to edit; doc_draft_apply then makes your changes in the doc.",
        description=(
            "Write a doc's text to TITLE.md in DIR, for you to edit with any file tool, and its open comments and suggestions to TITLE.threads.json. "
            "The text leaves pending suggestions out. Then run doc_draft_apply. Exit 0 if saved, 1 if the doc isn't found or the file is already there, 2 on error."
        ),
    )
    ds.add_argument("doc", help=DOC_HELP)
    ds.add_argument("--dir", required=True, type=Path, help="Folder for the files, outside any Git checkout; made if it isn't there.")
    ds.add_argument("--tab", help="Optional tab ID or title.")
    ds.add_argument("--with_text", action="store_true", help="Print the text too, so that you needn't read the file.")
    da = sub.add_parser(
        "doc_draft_apply",
        help="Find what you changed in a draft from doc_draft_save, and make those changes in the doc.",
        description=(
            "Compare an edited draft with the doc and make only the changes you made, as edits or suggestions by the doc's tag: all of them, or nothing if any can't be made. "
            "Then not_made lists each one with the reason; correct the draft and run the same command again. What others have changed in the doc since the draft was saved stays. "
            "If they changed the same line as you, conflicts gives the versions and nothing is written; save a new draft and make your changes again in it. "
            "A line that starts with - becomes a bullet, one with # to ###### a heading, a new | row | in a table a row, and [words](address) or [[TITLE]] a link. "
            "A numbered item shows its number, but only Google counts, so when you add one the numbers below it can stay as they are. New lines from 1. up, right below each other, become a new list. "
            "A list item under another one shows without a mark, and so does one with a letter: a line without a mark below it goes on with that list, unless a heading or list line is added with it. "
            "The draft shows a horizontal line as --- and a picture that stands alone as <!-- something that the draft can't show -->; leave those lines where they are. "
            "It shows a smart chip (a date, person, file or dropdown) as <chip: WORDS>. Change the words around it, but leave the mark as it is, where it is. "
            "Tables, horizontal lines and list items under another one can't be added, and table rows can't be deleted. "
            "Splitting or joining paragraphs types a part of their words again, which takes the comments off that part. Moving a paragraph types all of it again, "
            "so its comments go. In a direct edit, warnings names each open comment that loses all its words. "
            "Empty lines that you add are left out, except in a typed ``` code block, in a doc that has at least one for every three lines with text, and in a doc whose title ends in __prompt or __instructions. "
            "If TITLE.comments.json is beside the draft, its comments and replies are posted too. Exit 0 if everything was done, 1 if nothing was or the doc kept changing, 2 on error. "
            "On a #suggest doc, changes to the header are written after the suggestions; if only those fail, the state is partly_applied (exit 1) or error (exit 2), and reasons says what to do."
        ),
    )
    da.add_argument("draft", type=Path, help="The TITLE.md that doc_draft_save wrote.")
    da.add_argument("--mode", choices=("auto", "edit", "suggest"), default="auto", help="As in doc_change_list_apply.")
    da.add_argument("--dry-run", action="store_true", help="Say what would be done, and write nothing.")

    # doc_change_list_apply
    ca = sub.add_parser(
        "doc_change_list_apply",
        help="Apply a batch of replace/insert/append/comment/reply changes in one read, one pinned write, and one verify.",
        description=(
            "Apply a JSON list of changes to one doc: read once, locate every change, write them all in one batchUpdate "
            "pinned to that read, then re-read to confirm each text change. Changes that can't be placed safely are refused "
            'and listed; the rest are applied. A doc_change_list may span docs: give each change a "doc" field, an ID, URL or exact title (one write per doc, or two when a #suggest doc gets both suggestions and header edits). Exit 0 if every change was applied (or would be, with --dry-run), '
            "1 if any change was refused, the doc kept changing under the write, or it is no longer at --expected-revision-id (output_state conflict), 2 on error. "
            'Change objects: {"op": "replace", "find": T, "text": NEW, "occurrence": N?} (NEW "" deletes), '
            '{"op": "insert_after", "find": T, "text": NEW, "ends_list": true?} (ends_list: below a list item, new lines without a mark or a number are normal text), '
            '{"op": "insert_before", "find": T, "text": NEW, "ends_list": true?} (end whole lines with a line break), {"op": "append", "text": NEW}, '
            '{"op": "paragraph_kind_set", "find": T, "kind": "h1" to "h6", "bullet" or "normal_text"} (makes the paragraph that holds T a heading, a bullet or '
            "normal text and keeps its words, links and comments; use this when only the kind changes, because a replace types the words again and detaches their comments), "
            '{"op": "comment", "find": T, "text": COMMENT}, {"op": "reply", "comment_id" or "suggestion_id": ID, "text": REPLY, "resolve": true?}, '
            '{"op": "table_row_insert", "find": TEXT_IN_A_ROW, "cells": [CELL, ...]}, '
            '{"op": "table_row_delete", "row_key": FIRST_CELL} (refused for a table\'s first row and for a row with a person\'s open comment or suggestion; the result has its cells), '
            '{"op": "table_cell_set", "row_key": FIRST_CELL, "column": HEADER, "text": NEW, "expect": OLD} (refused unless the cell reads OLD). '
            'In NEW, a line that starts with "- " becomes a bullet, and one that starts with one to six # and a space a heading. Lines that start with 1. , 2. and so on, right below '
            "each other, become a numbered list, or items of the one right above or below them; warnings names those that stay as typed, and why. In table cells and code blocks all of them "
            "stay as typed, and so do # and new numbered lists in a doc whose title ends in __prompt or __instructions. For a paragraph that is there already, use paragraph_kind_set. "
            "Each change made as a suggestion returns its suggestion_ids. In a person's thread, a reply that starts with Suggested must name them, "
            "so send it in the next call, after its suggestion; one that starts with Deferred must link where the work is tracked."
        ),
    )
    ca.add_argument("doc", nargs="?", help='Document ID, URL or exact title for every change that has no "doc" field of its own.')
    ca_file = ca.add_mutually_exclusive_group(required=True)
    ca_file.add_argument(
        "file",
        nargs="?",
        metavar="FILE",
        help="Path to a JSON file holding the list of changes, or - to read it from stdin. A single argument is the doc: then give the file with --changes.",
    )
    ca_file.add_argument("--changes", metavar="FILE", help="The same as FILE without the option.")
    ca.add_argument(
        "--expected-revision-id",
        help="Write nothing unless the doc is still at this revision, so that each occurrence is the one you saw: the doc's revision_id "
        "in the result of docs_text_find, of read, or of an earlier write with this option; your own write can move the occurrences behind it, also by adding you to the header. For a list with changes to one doc.",
    )
    ca.add_argument(
        "--mode",
        choices=("auto", "edit", "suggest"),
        default="auto",
        help=(
            "auto (default): direct edits, except on a doc whose header carries #suggest: there, a change wholly inside one header line "
            "is direct, unless it touches the #edit or #suggest tag, and every other change, a paragraph_kind_set in the header too, is a Suggested Edit. A list with both kinds "
            'takes two writes, suggestions first, and the result has write_mode "MIXED" plus a write_mode on each change. '
            "edit: always direct; on a #suggest doc, only for PAC (NN_glossary). suggest: every text change is a Suggested Edit."
        ),
    )
    ca.add_argument("--tab", help="Optional tab ID or title.")
    ca.add_argument(
        "--dry-run",
        action="store_true",
        help="Read and plan every change, report what would happen, write nothing. Rarely needed: a real run writes only the changes it can place, so fix and resend the refused ones; dry-run when the changes must land all together.",
    )

    # edit-link
    lk = sub.add_parser(
        "edit-link",
        help="Turn an existing text span into a clickable hyperlink.",
        description="Turn an existing text span into a hyperlink. Words of an old link outside it keep theirs. Exit 0 if linked (changed is false if it was already), 1 if doc/tab/text not found, the text occurs more than once, or the doc changed, 2 on error.",
    )
    lk.add_argument("doc", help=DOC_HELP)
    lk.add_argument("--text", required=True, help="Exact text to hyperlink.")
    lk.add_argument("--url", required=True, help="Target URL.")
    lk.add_argument("--occurrence", type=int, help=OCCURRENCE_HELP)
    lk.add_argument("--tab", help="Optional tab ID or title.")
    lk.add_argument(
        "--mode",
        choices=("auto", "edit"),
        default="auto",
        help=EDIT_MODE_HELP,
    )
    lk.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate inputs and preview the hyperlink without modifying the doc.",
    )

    # link_doc_names
    ln = sub.add_parser(
        "link_doc_names",
        help="Make the names of NN docs that are already in one tab's text (default: first tab) links to those docs.",
        description=(
            "Make each name of an NN doc in one tab's text a link to that doc. No words change; existing links, headings, code, paths and pending suggestions "
            "stay as they are. The result's links list says what was linked. "
            "Exit 0 if done (or nothing to link), 1 if doc/tab not found, the doc is a #suggest doc or it changed, 2 on error."
        ),
    )
    ln.add_argument("doc", help=DOC_HELP)
    ln.add_argument("--tab", help="Optional tab ID or title.")
    ln.add_argument("--dry-run", action="store_true", help="List the names that would be linked, without modifying the doc.")
    ln.add_argument(
        "--unattended",
        action="store_true",
        help="For a program that runs this again and again: works on the first tab, also links a name again whose link someone took off, and gives a link_state: "
        "linked, nothing_to_link, or left_alone (exit 1) for a #suggest doc, a website doc or one outside the NN folder.",
    )

    # format-tables
    ft = sub.add_parser(
        "format-tables",
        help="Resize all tables in one tab (default: first tab) to the column widths that need the fewest lines.",
        description=(
            "Resize all tables in one tab to the column widths that need the fewest lines, within --max-width. "
            "Exit 0 if formatted (or unchanged / dry-run), 1 if doc/tab not found, revision conflict or refused, 2 on error."
        ),
    )
    ft.add_argument("doc", help=DOC_HELP)
    ft.add_argument("--tab", help="Optional tab ID or title (defaults to the first tab).")
    ft.add_argument(
        "--mode",
        choices=("auto", "edit"),
        default="auto",
        help="auto (default): a change is refused if the doc's header carries #suggest, else a direct edit. edit: always direct; on a #suggest doc, only for PAC (NN_glossary).",
    )
    ft.add_argument(
        "--max-width",
        type=float,
        default=None,
        help=f"Widest allowed table in points; a table that needs less stays narrower (default: {DEFAULT_MAX_TABLE_WIDTH_PT:g} for Pageless, or up to {WIDE_MAX_TABLE_WIDTH_PT:g} for a table that would otherwise split words; page width minus margins with --no-pageless).",
    )
    ft.add_argument(
        "--min-col",
        type=float,
        default=DEFAULT_MIN_COL_PT,
        help=f"Minimum column width in points (default: {DEFAULT_MIN_COL_PT:g}).",
    )
    ft.add_argument(
        "--expected-revision-id",
        help="Fail cleanly if the document revision changed since this revision ID (e.g. from --dry-run).",
    )
    ft.add_argument(
        "--no-pageless",
        action="store_true",
        help="Keep existing page mode (using printable page width by default) and only update table column widths.",
    )
    ft.add_argument(
        "--dry-run",
        action="store_true",
        help="Plan widths and warnings without modifying the Google Doc.",
    )

    # comment
    cm = sub.add_parser(
        "comment",
        help="Add a native text-anchored inline comment.",
        description="Add a native text-anchored inline comment. Exit 0 if added, 1 if doc/tab/quote not found, the quote occurs more than once, or the doc changed, 2 on error.",
    )
    cm.add_argument("doc", help=DOC_HELP)
    cm.add_argument("--quote", required=True, help="Exact text in doc to highlight and anchor to.")
    cm.add_argument("--text", required=True, help="Comment body.")
    cm.add_argument("--occurrence", type=int, help=OCCURRENCE_HELP)
    cm.add_argument("--tab", help="Optional tab ID or title.")

    # reply
    ry = sub.add_parser(
        "reply",
        help="Reply to (or resolve/reopen) an existing comment or suggestion thread.",
        description="Reply to a comment or suggestion thread. Exit 0 if posted, 1 if the doc or thread is not found or the reply is refused, 2 on error. "
        "In a person's thread, a reply that starts with Suggested must name each suggestion's ID, such as suggest.abc123, and one that starts with "
        "Deferred must link the agent_tasks__list row or GitHub issue that tracks the work.",
    )
    ry.add_argument("doc", help=DOC_HELP)
    thread_group = ry.add_mutually_exclusive_group(required=True)
    thread_group.add_argument("--comment-id", help="Comment thread ID.")
    thread_group.add_argument("--suggestion-id", help="Suggestion thread ID.")
    ry.add_argument("--text", required=True, help="Reply body.")
    ry.add_argument("--resolve", action="store_true", help="Resolve the thread with this reply. Refused unless an agent account started the thread.")
    ry.add_argument("--reopen", action="store_true", help="Reopen the thread with this reply.")

    # docs_text_find
    tf = sub.add_parser(
        "docs_text_find",
        help="Find texts in all NN docs, with what doc_change_list_apply needs to change them.",
        description=(
            "Find texts in every tab of the docs in the NN folder, in any letter case. Writes nothing. Leaves out the scratchpad, docs in a folder named archived, comments, "
            "footnotes, page headers, page footers, tab titles, smart chips and tables of contents. docs has one object for each doc with a match; give its revision_id to doc_change_list_apply as --expected-revision-id, so that nothing is written if the doc has changed since. In its hits, occurrence is the number to give "
            "doc_change_list_apply for that text with the same --mode, or null for text that no change can reach: it is pending deletion, only suggested (in a direct edit), or has a picture in its middle; one with overlaps_pending_suggestion true can be changed only once that suggestion is settled, even if it has a number; beside_suggestion is true also if a suggestion of a link or format is on the hit, which a change would drop, or if one ends right beside it, as in red_car with a deleted _manager; start_in_paragraph "
            "tells a whole name from a part of a longer one; link is the address that all of it leads to, and holds_link is true with link null if only a part of it is a link, or it leads to a heading, bookmark or tab of the same doc. link_hits has the links whose address holds a TEXT; change those with edit-link, whose --occurrence is their occurrence, or null for a link it can't reach, because it is pending deletion or only suggested. write_mode says how a hit's tab is changed; in a #suggest doc, doc_change_list_apply still edits the header directly. A doc whose only "
            "match is in text that is only suggested isn't found, because Drive's exports, which this searches first, leave such text out. "
            "This takes about half a minute. Exit 0 if found, 1 if not found, 2 on error, also when a doc couldn't be read (docs_failed names it)."
        ),
    )
    tf.add_argument("text", nargs="+", metavar="TEXT", help="A text to find; give several to search for all of them at once.")
    tf.add_argument(
        "--mode", choices=("auto", "edit"), default="auto", help="As in doc_change_list_apply: edit counts occurrence for direct edits, also in #suggest docs."
    )

    # docs_text_save
    ts = sub.add_parser(
        "docs_text_save",
        help="Save the text and link addresses of all NN docs in one JSON file, for a program that searches them.",
        description=(
            "Write FILE, a JSON list with one object for each doc that docs_text_find searches: id, name, folder, text (of all its tabs) and hrefs (the addresses of its links). "
            "Text that is only suggested is left out, text that is pending deletion is in it, and comments are left out. Changes no doc. "
            "To find one or a few texts, use docs_text_find. FILE holds the text of all our docs, so put it in your scratch folder, never in a checkout. "
            "An older FILE is replaced, whole or not at all. Takes about 20 seconds. Exit 0 (saved) if every doc is in it, 1 (partly_saved) if some couldn't be read: "
            "docs_failed names them, and in FILE they have error in place of text and hrefs; 2 on error, and then FILE stays as it was."
        ),
    )
    ts.add_argument("file", type=Path, metavar="FILE", help="The JSON file to write. Its folder must be there.")

    # notified_agents_change
    na = sub.add_parser(
        "notified_agents_change",
        help="Change which agents, besides the owner, hear what the user decides in a doc.",
        description="Change the list of agents that, besides the doc's owner, get a message when the user has decided on an agent's suggestion in the doc or "
        "written a comment there. The list is in Drive; an older doc may also have names in its header, after Notified of user edits. nn-gdocs adds the "
        "calling agent by itself after it made a suggestion or asked something, and a program empties the list when nobody waits any more, so you rarely "
        f"need this. Each change is a line in {CHANGES_LOG}. output_state: ok (exit 0; changed is false if nothing had to change), refused (exit 1: a name "
        "in the header can't be removed directly), conflict (exit 1: the doc changed), not_found (exit 1: no such doc) or error (exit 2, such as an unknown "
        "agent). After an error, part of the work may be done; the reason says how to finish it. notified_agents has the names afterwards; it is missing if they aren't known.",
    )
    na.add_argument("doc", help=DOC_HELP)
    na_what = na.add_mutually_exclusive_group(required=True)
    na_what.add_argument("--add", type=_non_empty, metavar="AGENT", help="Add this agent, one of the agents in nn-agents.json.")
    na_what.add_argument("--remove", type=_non_empty, metavar="AGENT", help="Remove this agent.")
    na_what.add_argument("--remove_all", action="store_true", help="Remove all of them.")
    na.add_argument("--if_revision_id", metavar="ID", type=_non_empty, help="Write only if the doc still has this revision_id, from a read.")
    na.add_argument("--dry-run", action="store_true", help="Say what the list would be, and write nothing.")

    # doc_owner_set
    how_values_end = (
        f"Each change is a line in {CHANGES_LOG}. output_state: ok (exit 0; changed is false if nothing had to change), refused (exit 1: the header can't be "
        "changed directly), conflict (exit 1: the doc changed), not_found (exit 1) or error (exit 2). After an error, part of the work may be done; the reason says how to finish it. header_changes lists the changes of the header, also in a dry run."
    )
    old_field = "is changed too if the header still has that field"
    do = sub.add_parser(
        "doc_owner_set",
        help="Set the agent that looks after a doc.",
        description=f"Set a doc's owner in Drive, where read and other programs find it. Owner in the doc's header {old_field}. {how_values_end}",
    )
    do.add_argument("doc", help=DOC_HELP)
    do_what = do.add_mutually_exclusive_group(required=True)
    do_what.add_argument("--owner", type=_non_empty, metavar="AGENT", help="Set this owner on purpose, so that doc_header_sweep leaves it alone.")
    do_what.add_argument(
        "--folder_owner",
        type=_non_empty,
        metavar="AGENT",
        help="For doc_header_sweep: set the owner that the doc's folder gives, unless one was set on purpose.",
    )
    do_what.add_argument("--release", action="store_true", help="The owner is no longer set on purpose: doc_header_sweep may set the folder's owner again.")
    do.add_argument("--dry-run", action="store_true", help="Say what would change, and write nothing.")

    # doc_full_review_record
    earlier = "UTC, such as 2026-12-24T15:36Z or 2026-12-24. A later one that is on record stays."
    dr = sub.add_parser(
        "doc_full_review_record",
        help="Record a doc's full review: its time, and which text was read.",
        description=f"Record in Drive when a doc had its last full review, and of which text. #last_full_review {old_field}. {how_values_end}",
    )
    dr.add_argument("doc", help=DOC_HELP)
    dr.add_argument(
        "--fingerprint", metavar="F", help="The fingerprint that check_cold_read gave for the text that was read. Without it, only the time is recorded."
    )
    dr.add_argument("--time", type=_non_empty, metavar="TIME", help=f"When the review was, if not now: {earlier}")
    dr.add_argument("--dry-run", action="store_true", help="Say what would change, and write nothing.")

    # doc_approval_record
    da = sub.add_parser(
        "doc_approval_record",
        help="Record that the user approved a doc, or that they no longer do.",
        description="Record the user's approval of a doc, only after the user gave it: put #live or #aspirational in the header, in place of #raw or the like, and the time and "
        f"a fingerprint of the text (without pending suggestions) in Drive. #last_user_approval {old_field}. {how_values_end}",
    )
    da.add_argument("doc", help=DOC_HELP)
    da_what = da.add_mutually_exclusive_group(required=True)
    da_what.add_argument("--tag", choices=("live", "aspirational"), help="What the approved doc is, as NN_glossary defines the two tags.")
    da_what.add_argument("--withdraw", action="store_true", help="Take the tag and the approval away, as for a doc that nobody uses any more.")
    da.add_argument(
        "--approved_by_user",
        required=True,
        metavar="WORDS",
        help="The user's exact words, for the log; with --withdraw, those that end the approval, or why it ends. - reads them from stdin.",
    )
    da.add_argument("--said_in", required=True, metavar="PLACE", help="Where those words stand, for the log: the session and time, or the doc and comment.")
    da.add_argument("--time", type=_non_empty, metavar="TIME", help=f"For an approval from before, which then has no fingerprint: {earlier}")
    da.add_argument(
        "--if_revision_id",
        metavar="ID",
        type=_non_empty,
        help="Write only if the doc still has this revision_id, from a read: the version that the user approved.",
    )
    da.add_argument("--dry-run", action="store_true", help="Say what would change, and write nothing.")

    # rename
    rn = sub.add_parser(
        "rename",
        help="Rename a doc, and give the links to it in other NN docs the new title.",
        description=(
            "Rename one Drive file, or with --changes many. Then, in the other NN docs, change the words of each link to it that are exactly the old "
            "title: everywhere in the text of #edit docs (not in footnotes, page headers or page footers), and in the header of #suggest docs. links_changed counts them; links_left lists those that stay, because "
            "they are in the text of a #suggest doc or a pending suggestion touches them; docs_failed names the docs that couldn't be read or written. "
            "Links that are only in a pending suggestion are neither changed nor listed. This takes about half a minute. With --expect-title, refuses "
            "unless the current title is exactly OLD. For a doc already titled NEW, only links that still show OLD are changed, so the same command "
            "with the doc's ID and --expect-title OLD finishes an interrupted run. Refuses a trashed file or one Drive says you cannot rename. Exit 0 if renamed (or would be, with --dry-run), "
            "1 if refused, not found or unfinished (a rename in the list or a doc's links failed), 2 on error."
        ),
    )
    rn.add_argument("doc", nargs="?", help=f"{DOC_HELP} Leave it out with --changes.")
    rn.add_argument("--title", metavar="NEW", help="The new title; required without --changes.")
    rn.add_argument("--expect-title", metavar="OLD", help="The doc's exact current title; refuse if it differs.")
    rn.add_argument(
        "--changes",
        metavar="FILE",
        help='Rename many docs, looking through the NN docs only once: a JSON list of {"doc": ID, "title": NEW, "expect_title": OLD}, expect_title optional; - reads stdin.',
    )
    rn.add_argument("--titles_only", action="store_true", help="Leave the links in other docs as they are, and so write into no doc.")
    rn.add_argument("--dry-run", action="store_true", help="Run every check and report, without changing anything.")

    # trash
    tr = sub.add_parser(
        "trash",
        help="Move a doc you created, and only you have edited, to Drive Trash (restorable for 30 days).",
        description=(
            "Move one doc to Drive Trash. Refuses unless the calling account owns it, created it and is its only "
            "editor in Drive's revision history, and it is in My Drive (not a shared drive). Drive keeps trashed "
            "files restorable for 30 days. Inside the NN folder (refused if none is set), at any depth, it also refuses unless the title starts "
            "with 'NN Test \u2014', 'trial_' or '[EXP COPY]', unless the doc is junk (--junk with --expect-title) or the user approved the trash (--approved-by-user with --expect-title). "
            "A doc of yours already in the trash reports trashed with changed false. "
            "Exit 0 if trashed (or would be, with --dry-run), 1 if refused or not found, 2 on error."
        ),
    )
    tr.add_argument("doc", help=DOC_HELP)
    tr.add_argument("--dry-run", action="store_true", help="Run every check and report, without trashing.")
    why_trash = tr.add_mutually_exclusive_group()
    why_trash.add_argument(
        "--junk",
        metavar="REASON",
        help=(
            "Why nobody needs the doc any more. Needs no approval by the user, and takes about half a minute. First make sure that what is still "
            "useful in the doc is where it belongs. Goes with --expect-title. Skips the throwaway-title and sole-editor rules, but refuses a doc "
            "that is outside the NN folder or published on a website; that other NN docs link to (it lists them); that has a comment no agent "
            "has answered, or a pending suggestion; or that a person edited or commented on in the last 7 days. Links from the scratchpad and from folders "
            "named archived don't count. Drive can credit a person's edit to an agent that edited within the same half minute, so if you know "
            "of such an edit, ask the user. The text of the doc's first tab is saved in ~/.local/state/NN_logs/tools/gdocs_tools/trashed_docs/, unless its title is a throwaway one, and the trash is logged to "
            "~/.local/state/nn-gdocs/trash-junk.jsonl first. If your own session's permission check blocks trashing, stop and say so: "
            "this command is no way around it."
        ),
    )
    why_trash.add_argument(
        "--approved-by-user",
        metavar="QUOTE",
        help=(
            "The user's words approving the trash of this very doc, quoted; for general words about junk, use --junk. "
            "With --expect-title, trashes a doc in the NN folder that the user approved: the doc must still be yours and in My Drive, the title must match exactly, "
            "the throwaway-title and sole-editor rules are skipped, the doc's text is saved as with --junk, and the trash is logged to "
            "~/.local/state/nn-gdocs/trash-approved-by-user.jsonl first."
        ),
    )
    tr.add_argument("--expect-title", metavar="TITLE", help="The doc's exact current title; required with --junk and --approved-by-user.")

    acc = sub.add_parser(
        "accept-suggestion",
        help="Accept agents' pending suggestions via Google Docs API acceptSuggestion.",
        description=(
            "Accept one or more pending suggestions, all or none, pinned to one read. Refused (exit 1) when any suggestion isn't "
            "pending or wasn't made by an agent account, and, on a #suggest doc, when any reaches outside the header or changes the "
            "#edit or #suggest tag, since only the user accepts those. "
            "Agent accounts are the ones human-edits-watch ignores: ~/.config/nedsnodes/human-edits-watch.json "
            "(ignore_display_names, ignore_user_ids, ...) if present, else every locally configured nn-gdocs account."
        ),
    )
    acc.add_argument("doc", help=DOC_HELP)
    acc.add_argument("--suggestion-id", required=True, action="append", dest="suggestion_ids", help="Suggestion ID (e.g. suggest.abc123); repeat for several.")
    acc.add_argument("--dry-run", action="store_true", help="Run every check without accepting.")

    # reject-suggestion / delete-suggestion
    for name, desc in [
        ("reject-suggestion", "Reject an agent's pending suggestion (never the user's) via Google Docs API rejectSuggestion."),
        ("delete-suggestion", "Delete your own pending suggestion via Google Docs API deleteSuggestion."),
    ]:
        sp = sub.add_parser(
            name,
            help=desc,
            description=f"{desc} Exit 0 if applied, 1 if doc/suggestion not found or refused, 2 on error.",
        )
        sp.add_argument("doc", help=DOC_HELP)
        sp.add_argument("--suggestion-id", required=True, help="Suggestion ID (e.g. suggest.abc123).")

    # delete-dead-threads
    ddt = sub.add_parser(
        "delete-dead-threads",
        help="Delete dead threads that your account started, for good.",
        description=(
            "Delete dead threads from one doc: closed comment threads, and open ones whose text_gone is true (see read) and whose last post is an "
            "agent's Done, each with every reply in it, and the records of accepted or rejected suggestions. "
            "The doc's text stays as it is. Google keeps no copy, so save one first. Reads each thread again just before its deletion and "
            "refuses one that isn't dead, that another account started, or whose last message isn't from an agent account or was followed by someone else's edit. "
            "Exit 0 if all were deleted (or would be, with --dry-run), 1 if any was refused or not found, 2 on error."
        ),
    )
    ddt.add_argument("doc", help=DOC_HELP)
    ddt.add_argument("--comment-id", action="append", default=[], dest="comment_ids", metavar="ID", help="A comment thread; repeat for several.")
    ddt.add_argument("--suggestion-id", action="append", default=[], dest="suggestion_ids", metavar="ID", help="A suggestion; repeat for several.")
    ddt.add_argument(
        "--not-newer-than",
        type=_time_with_zone,
        metavar="TIME",
        help="Refuse a thread in which anything was written or edited after TIME (ISO 8601 with a time zone), such as the newest time in your saved copy.",
    )
    ddt.add_argument("--dry-run", action="store_true", help="List what would be deleted or refused, and delete nothing.")

    return parser


def _load_json_list(file: str) -> Any:
    """What --changes FILE holds; - reads stdin."""
    raw_json = sys.stdin.read() if file == "-" else Path(file).read_text(encoding="utf-8")
    try:
        return json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"--changes is not valid JSON ({exc.msg} at line {exc.lineno}); pass a JSON list of change objects.") from exc


def _dispatch(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if args.command == "auth":
        if args.auth_cmd == "login":
            saved = login(args.agent_name, open_browser=not args.no_browser)
            with GoogleDocsClient(account=args.agent_name) as client:
                who = client.whoami()
            _print_json(_with_output_state({"saved_token": str(saved), **who}))
            return 0
        if args.auth_cmd == "list":
            _print_json(
                {
                    "output_state": "ok",
                    "client_secret": str(client_secret_path()),
                    "client_secret_exists": client_secret_path().exists(),
                    "accounts": list_accounts(),
                }
            )
            return 0
        if args.auth_cmd == "whoami":
            with GoogleDocsClient(account=args.account) as client:
                _print_json(_with_output_state(client.whoami()))
            return 0
        if args.auth_cmd == "status":
            if args.account and args.account_to_check:
                parser.error("argument --account/-a: given twice, but it takes one value; run the command once for each value")
            return _run_auth_status(args.account_to_check or args.account)

    if args.command == "watch":
        return _run_watch(args)
    if args.command == "human-edits-watch":
        return _run_human_edits_watch(args)
    if args.command == "entry-post":
        return _run_entry_post(args)

    if args.command == "docs_text_find" and not all(map(is_text_to_find, args.text)):
        parser.error("a TEXT must hold more than spaces, and no line break.")

    if args.command == "read" and args.lines_with:
        if not all(words.strip() for words in args.lines_with):
            parser.error("--lines_with needs WORDS that aren't empty.")
        if args.tail_chars is not None or any((args.outline_only, args.include_closed, args.include_comments, args.include_suggestions, args.include_links)):
            parser.error("--lines_with goes only with --section, --tab, --link_addresses, --pending_suggestions and --format.")
    elif (args.command == "read" and args.format == "text") and any(
        (args.outline_only, args.include_closed, args.include_comments, args.include_suggestions, args.include_links)
    ):
        parser.error("--format text gives only the doc's text, so it doesn't go with --outline-only or an --include option.")

    if args.command == "read" and args.pending_suggestions == "apply" and args.include_suggestions:
        parser.error("--include-suggestions lists the marked suggestions, and --pending_suggestions apply leaves no marks. Use one of them.")

    if args.command != "doc_change_list_apply":  # it finds the docs of its changes itself
        _replace_titles_by_ids(args)
    with GoogleDocsClient(account=args.account) as client:
        if args.command == "list-folder":
            folder = _default_folder(args.folder)
            if not folder:
                parser.error("Pass a folder ID/URL or set NN_GDOCS_DEFAULT_FOLDER.")
            files, paths = client.list_folder_tree(folder, drive_values=args.drive_values, open_to_anyone=args.open_to_anyone)
            _print_json({"output_state": "ok", "folder_id": folder, "files": files, "folders": [{"id": key, "folder": path} for key, path in paths.items()]})
        elif args.command == "check-table-widths":
            folder = _default_folder(args.folder)
            if not folder:
                parser.error("Pass a folder ID/URL or set NN_GDOCS_DEFAULT_FOLDER.")
            report = check_table_widths(client, folder, max_width_pt=args.max_width)
            _print_json({"folder_id": folder, **report})
            return 0 if report["output_state"] == "ok" else 1
        elif args.command == "read":
            short_links = not (args.link_addresses or args.include_links)
            result = client.read_doc(
                args.doc,
                tab_id=args.tab,
                short_links=short_links,
                drive_values=not args.lines_with and args.format != "text",
                pending_suggestions=args.pending_suggestions,
            )
            if args.lines_with:
                found, shown = lines_with_words(result["text"], args.lines_with, section=args.section, code_blocks=result["code_blocks"])
                if not found:
                    in_section = f"section {args.section!r} of " if args.section else ""
                    words = " or ".join(map(repr, args.lines_with))
                    raise TargetNotFoundError(f"No line of {in_section}{result['title']!r} (tab {result['tab_id']}) holds {words}.")
                if args.format == "json":
                    of_doc = {key: result[key] for key in ("document_id", "title", "tab_id")}
                    section = {"section": args.section} if args.section else {}
                    _print_json({"output_state": "ok", **of_doc, **section, "lines": found, "text": "\n".join(shown)})
                else:
                    _say_that_lines_are_plain_text(args)
                    print("\n".join(shown))
                print_writing_guide(args, result)
                return 0
            result = add_threads_awaiting_agent(result)
            if args.format == "text":
                _print_text_of_read(args, result)
                print_writing_guide(args, result)
                return 0
            trim_args = {
                "include_comments": args.include_comments,
                "include_suggestions": args.include_suggestions,
                "include_links": args.include_links,
                "section": args.section,
                "outline_only": args.outline_only,
                "tail_chars": args.tail_chars,
            }
            how = result.pop("how_to_change", None)
            if any(v is not None and v is not False for v in trim_args.values()):
                result = trim_doc_read(result, include_closed=args.include_closed, **trim_args)
            else:
                result = drop_closed_threads(result, include_closed=args.include_closed)
            if how:
                result = {"output_state": "ok", "how_to_change": how, **result}
            _print_json(_with_output_state(result))
            print_writing_guide(args, result)
        elif args.command in ("doc_versions_list", "doc_version_read"):
            _print_json(run_version_command(client, args))
        elif args.command == "check_cold_read":
            checked = client.cold_read_check(args.doc, folder_id_or_url=_default_folder(None), with_text=args.with_text)
            _print_json(checked)
            if checked["output_state"] == "unknown":
                sys.stderr.write(f"nn-gdocs: can't tell whether the doc needs a cold read: {'; '.join(checked['reasons'])}\n")
            return {"current": 0, "exempt": 0, "unknown": 2}.get(checked["output_state"], 1)
        elif args.command == "probe-doc":
            _print_json(
                _with_output_state(
                    client.probe_doc(
                        args.doc,
                        since_modified_time=args.since_modified_time,
                        include_comments=args.include_comments,
                    )
                )
            )
        elif args.command == "export":
            _print_json(
                _with_output_state(
                    client.export_markdown(
                        args.doc,
                        output_path=args.output,
                        tab_id=args.tab,
                        pending_suggestions=args.pending_suggestions,
                    )
                )
            )
        elif args.command == "create":
            md = args.from_md.read_text(encoding="utf-8") if args.from_md else None
            _print_json(
                _with_output_state(
                    client.create_doc(
                        args.title_option if args.title is None else args.title,
                        folder_id_or_url=None if args.beside is not None else _default_folder(args.folder),
                        beside_doc_id_or_url=args.beside,
                        markdown=md,
                        pageless=not args.no_pageless,
                    )
                )
            )
        elif args.command in ("suggest-replace", "edit-replace"):
            mode = "SUGGEST" if args.command == "suggest-replace" else _edit_write_mode(args.mode)
            res = client.replace_text(
                args.doc,
                find=args.find,
                replace=args.replace,
                write_mode=mode,
                occurrence=args.occurrence,
                tab_id=args.tab,
                preserve_link=not args.no_preserve_link,
                dry_run=args.dry_run,
            )
            _print_json(_with_how_to_change(note_calling_agent_after(client, res)))
        elif args.command in ("suggest-insert", "edit-insert"):
            mode = "SUGGEST" if args.command == "suggest-insert" else _edit_write_mode(args.mode)
            res = client.insert_after(
                args.doc,
                after=args.after,
                text=args.text,
                write_mode=mode,
                occurrence=args.occurrence,
                tab_id=args.tab,
                dry_run=args.dry_run,
            )
            _print_json(_with_how_to_change(note_calling_agent_after(client, res)))
        elif args.command == "edit-append":
            res = client.append_text(
                args.doc,
                text=args.text,
                write_mode="SUGGEST" if args.suggest else _edit_write_mode(args.mode),
                tab_id=args.tab,
                dry_run=args.dry_run,
            )
            _print_json(_with_how_to_change(note_calling_agent_after(client, res)))
        elif args.command == "edit-replace-all":
            new_text = args.from_md.read_text(encoding="utf-8") if args.from_md else args.text
            res = client.replace_all(
                args.doc,
                text=new_text,
                expected_revision_id=args.expected_revision_id,
                tab_id=args.tab,
                write_mode=_edit_write_mode(args.mode),
                dry_run=args.dry_run,
            )
            _print_json(_with_how_to_change(res))
        elif args.command == "doc_change_list_apply":
            changes = _load_json_list(args.file if args.changes is None else args.changes)
            out = apply_doc_change_list(
                client, changes, default_doc=args.doc, mode=args.mode, tab_id=args.tab, dry_run=args.dry_run, expected_revision_id=args.expected_revision_id
            )
            _print_json(out)
            return {"applied": 0, "error": 2}.get(out["output_state"], 1)
        elif args.command == "doc_draft_save":
            _print_json(save_draft(client, args.doc, folder=args.dir, tab_id=args.tab, with_text=args.with_text))
        elif args.command == "doc_draft_apply":
            out = apply_draft(client, args.draft, mode=args.mode, dry_run=args.dry_run)
            _print_json(out)
            if out["output_state"] != "applied":
                print(f"{_TOOL_NAME}: {out['output_state']}: {_one_line('; '.join(out['reasons'] or out['warnings']))}", file=sys.stderr)
            return {"applied": 0, "error": 2}.get(out["output_state"], 1)
        elif args.command == "edit-link":
            res = client.link_text(
                args.doc,
                text=args.text,
                url=args.url,
                occurrence=args.occurrence,
                tab_id=args.tab,
                write_mode=_edit_write_mode(args.mode),
                dry_run=args.dry_run,
            )
            _print_json(_with_how_to_change(note_calling_agent_after(client, res)))
        elif args.command == "link_doc_names":
            if args.unattended and args.tab is not None:
                parser.error("--unattended works on the first tab, so it can't go with --tab.")
            linked = link_doc_names(client, args.doc, tab_id=args.tab, dry_run=args.dry_run, unattended=args.unattended)
            _print_json(linked)
            if linked.get("link_state") == "left_alone":
                print(f"{_TOOL_NAME}: {_one_line('; '.join(linked['reasons']))}", file=sys.stderr)
                return 1
        elif args.command == "list-changes":
            _print_json(list_drive_changes(client, args.since))
        elif args.command == "format-tables":
            _print_json(
                _with_output_state(
                    client.format_tables(
                        args.doc,
                        tab_id=args.tab,
                        max_width_pt=args.max_width,
                        min_col_pt=args.min_col,
                        expected_revision_id=args.expected_revision_id,
                        pageless=not args.no_pageless,
                        write_mode=_edit_write_mode(args.mode),
                        dry_run=args.dry_run,
                    )
                )
            )
        elif args.command == "comment":
            res = client.comment(
                args.doc,
                quote=args.quote,
                text=args.text,
                occurrence=args.occurrence,
                tab_id=args.tab,
            )
            _print_json(_with_how_to_change(note_calling_agent_after(client, res, post=args.text)))
        elif args.command == "reply":
            res = client.reply(
                args.doc,
                comment_id=args.comment_id,
                suggestion_id=args.suggestion_id,
                text=args.text,
                resolve=args.resolve,
                reopen=args.reopen,
            )
            _print_json(_with_output_state(note_calling_agent_after(client, res, post=args.text).model_dump()))
        elif args.command == "notified_agents_change":
            named = change_notified_agents(
                client,
                args.doc,
                add=args.add or "",
                remove=args.remove or "",
                remove_all=args.remove_all,
                if_revision_id=args.if_revision_id,
                dry_run=args.dry_run,
            )
            _print_json(named)
            if named["output_state"] != "ok":
                print(f"{_TOOL_NAME}: {_one_line('; '.join(named['reasons']))}", file=sys.stderr)
                return 1
        elif args.command in ("doc_owner_set", "doc_full_review_record", "doc_approval_record"):
            if args.command == "doc_owner_set":
                report = set_doc_owner(
                    client, args.doc, owner=args.owner or "", folder_owner=args.folder_owner or "", release=args.release, dry_run=args.dry_run
                )
            elif args.command == "doc_full_review_record":
                report = record_full_review(client, args.doc, fingerprint=args.fingerprint, time=args.time, dry_run=args.dry_run)
            else:
                if args.withdraw and args.time:
                    parser.error("--time goes only with --tag.")
                report = record_approval(
                    client,
                    args.doc,
                    approved_by_user=sys.stdin.read() if args.approved_by_user == "-" else args.approved_by_user,
                    said_in=args.said_in,
                    tag=args.tag,
                    time=args.time,
                    if_revision_id=args.if_revision_id,
                    dry_run=args.dry_run,
                )
            _print_json(report)
            if report["output_state"] != "ok":
                print(f"{_TOOL_NAME}: {_one_line('; '.join(report['reasons']))}", file=sys.stderr)
                return 1
        elif args.command == "docs_text_find":
            report = find_text_in_docs(client, args.text, mode=args.mode)
            _print_json(report)
            if report["reasons"]:
                print(f"{_TOOL_NAME}: {'; '.join(report['reasons'])}", file=sys.stderr)
            return {"found": 0, "not_found": 1}.get(report["output_state"], 2)
        elif args.command == "docs_text_save":
            report = save_docs_text(client, args.file)
            _print_json(report)
            if report["reasons"]:
                print(f"{_TOOL_NAME}: {'; '.join(report['reasons'])}", file=sys.stderr)
            return 0 if report["output_state"] == "saved" else 1
        elif args.command == "rename":
            if args.changes is not None:
                if args.doc or args.title is not None or args.expect_title is not None:
                    parser.error("--changes can't go with DOC, --title or --expect-title.")
                report = rename_docs(client, _load_json_list(args.changes), titles_only=args.titles_only, dry_run=args.dry_run)
            elif args.doc and args.title is not None:
                report = rename_doc_and_links(
                    client, args.doc, title=args.title, expect_title=args.expect_title, titles_only=args.titles_only, dry_run=args.dry_run
                )
            else:
                parser.error("rename needs DOC and --title NEW, or --changes FILE.")
            _print_json(report)
            if report["reasons"]:
                print(f"{_TOOL_NAME}: {_one_line('; '.join(report['reasons']))}", file=sys.stderr)
            return {"renamed": 0, "would_rename": 0, "error": 2}.get(report["output_state"], 1)
        elif args.command == "trash":
            if (args.approved_by_user is None and args.junk is None) != (args.expect_title is None):
                parser.error("--expect-title goes with --junk or --approved-by-user, and each of them needs it.")
            _print_json(
                client.trash_doc(args.doc, dry_run=args.dry_run, approved_by_user=args.approved_by_user, junk=args.junk, expect_title=args.expect_title)
            )
        elif args.command == "accept-suggestion":
            res = client.accept_suggestions(args.doc, suggestion_ids=args.suggestion_ids, is_agent=agent_account_matcher().matches, dry_run=args.dry_run)
            _print_json(_with_output_state(res.model_dump()))
        elif args.command == "reject-suggestion":
            res = client.reject_suggestion(args.doc, suggestion_id=args.suggestion_id)
            _print_json(_with_output_state(res.model_dump()))
        elif args.command == "delete-suggestion":
            res = client.delete_suggestion(args.doc, suggestion_id=args.suggestion_id)
            _print_json(_with_output_state(res.model_dump()))
        elif args.command == "delete-dead-threads":
            if not (args.comment_ids or args.suggestion_ids):
                parser.error("Name the threads to delete with --comment-id or --suggestion-id.")
            report = delete_dead_threads(
                client,
                args.doc,
                is_agent=agent_account_matcher().matches,
                comment_ids=args.comment_ids,
                suggestion_ids=args.suggestion_ids,
                not_newer_than=args.not_newer_than,
                dry_run=args.dry_run,
            )
            _print_json(report)
            if report["reasons"]:
                print(f"{_TOOL_NAME}: {_one_line('; '.join(report['reasons']))}", file=sys.stderr)
            return {"deleted": 0, "would_delete": 0, "error": 2}.get(report["output_state"], 1)
    return 0


def run_nn_gdocs_cli(argv: list[str] | None = None) -> int:
    parser = build_parser()
    # Let argparse SystemExit (--help -> 0, usage errors -> 2 with empty stdout) pass through.
    args = parser.parse_args(argv)
    compact = args.command in {"entry-post", "human-edits-watch"}
    found_by_title.set({})

    def fail(state: str, exc: Exception, exit_code: int, **more: bool) -> int:
        msg = _one_line(exc)
        if exit_code == 1:
            _say_that_lines_are_plain_text(args)
        print(f"{_TOOL_NAME}: {msg}", file=sys.stderr)
        if not _is_plain_text_read(args):
            _print_json({"output_state": state, **more, "reasons": [msg]}, compact=compact)
        return exit_code

    try:
        return _dispatch(args, parser)
    except (TargetNotFoundError, ApiNotFoundError) as exc:
        return fail("not_found", exc, 1)
    except RevisionConflictError as exc:
        dry_run = {"dry_run": True} if getattr(args, "dry_run", False) else {}
        return fail("conflict", exc, 1, changed=False, **dry_run)
    except (
        AmbiguousTextError,
        SoleEditorRefusedError,
        HeaderLossRefusedError,
        RenameRefusedError,
        SuggestionAcceptRefusedError,
        SuggestTagRefusedError,
        ReplyRefusedError,
        ThreadSettleRefusedError,
        ExportTargetExistsError,
    ) as exc:
        return fail("refused", exc, 1)
    except Exception as exc:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        return fail("error", exc, 2)


if __name__ == "__main__":
    sys.exit(run_nn_gdocs_cli())
