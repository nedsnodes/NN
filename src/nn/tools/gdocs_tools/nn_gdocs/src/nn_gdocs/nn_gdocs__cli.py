"""Command-line interface for nn-gdocs (conforms to NN How to Write a Tool §3)."""

from __future__ import annotations

import argparse
import shlex
import sys
from pathlib import Path
from typing import Any

from nn_gdocs.build_cli_parser import build_parser
from nn_gdocs.doc_change_list_apply import apply_doc_change_list
from nn_gdocs.doc_old_versions import run_version_command
from nn_gdocs.doc_read_trim import drop_closed_threads, lines_with_words, trim_doc_read
from nn_gdocs.drive_changes import list_drive_changes
from nn_gdocs.google_docs_client import (
    GoogleDocsClient,
    add_threads_awaiting_agent,
    agent_account_matcher,
    found_by_title,
    note_found_by_title,
    read_doc_by_ID_or_title,
)
from nn_gdocs.nn_agents_config import nn_folder
from nn_gdocs.nn_gdocs_errors import (
    TargetNotFoundError,
    refusal_state,
)
from nn_gdocs.notified_agents import note_calling_agent_after
from nn_gdocs.pages_kept_elsewhere import kept_elsewhere_warnings
from nn_gdocs.pages_with_file_as_home import why_home_is_file_if_listed
from nn_gdocs.print_cli_result__common import (
    _TOOL_NAME,
    NO_FOLDER,
    _is_plain_text_read,
    _load_json_list,
    _one_line,
    _print_json,
    _replace_titles_by_ids,
    _say_found_by_title,
    _with_how_to_change,
    _with_output_state,
)
from nn_gdocs.writing_guide_print import print_writing_guide


def _say_that_lines_are_plain_text(args: argparse.Namespace) -> None:
    """Say on stderr that read --lines_with gives no JSON, for an agent whose JSON parser is about to fail on stdout."""
    if args.command == "read" and args.lines_with and not args.format:
        print(f"{_TOOL_NAME}: --lines_with prints plain text on stdout; --format json gives JSON.", file=sys.stderr)


def _print_notes_on_text(read: dict[str, Any]) -> None:
    """Say on stderr what a reader of only the text must know: what became of the pending suggestions, and the warnings."""
    for note in (read.get("pending_suggestions_note"), *read.get("warnings", ())):
        if note:
            print(f"{_TOOL_NAME}: {note}", file=sys.stderr)


def _print_text_of_read(args: argparse.Namespace, read: dict[str, Any]) -> None:
    """Print only the text of a read, and on stderr what an agent must not miss from the rest."""
    trimmed = trim_doc_read(read, section=args.section, outline_only=args.outline_only, tail_chars=args.tail_chars)
    if not args.outline_only:
        print(trimmed["text"], flush=True)
    elif trimmed["outline"]:
        print("\n".join(trimmed["outline"]), flush=True)
    _print_notes_on_text(trimmed)
    if warning := trimmed.get("threads_awaiting_agent_warning"):
        print(f"{_TOOL_NAME}: {warning}", file=sys.stderr)
    kind = why_home_is_file_if_listed(read["document_id"]) or f"{read['how_to_change'].split()[0]} doc"
    waiting = len(trimmed["threads_awaiting_agent"])
    print(f"{_TOOL_NAME}: {_one_line(kind)}" + (f"; threads_awaiting_agent: {waiting} (read without --format gives them)" if waiting else ""), file=sys.stderr)


def _edit_write_mode(mode: str) -> str:
    """Map an edit command's --mode to the client's write mode: auto follows the doc's tag, edit forces EDIT."""
    return "AUTO" if mode == "auto" else "EDIT"


def _default_folder(explicit: str | None) -> str | None:
    return explicit or nn_folder()


def _dispatch(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if run_without_client := getattr(args, "run_without_client", None):
        return run_without_client(args, parser)
    if check := getattr(args, "check", None):
        check(args, parser)

    if args.command == "read" and args.lines_with:
        if not all(words.strip() for words in args.lines_with):
            parser.error("--lines_with needs WORDS that aren't empty.")
        if args.tail_chars is not None or any((args.outline_only, args.include_closed, args.include_comments, args.include_suggestions, args.include_links)):
            parser.error("--lines_with goes only with --section, --tab, --link_addresses, --pending_suggestions and --format.")
    elif (args.command == "read" and args.format == "text") and any((args.include_closed, args.include_comments, args.include_suggestions, args.include_links)):
        parser.error("--format text gives only the doc's text, so it doesn't go with an --include option.")

    if args.command == "read" and args.pending_suggestions in ("apply", "exclude") and args.include_suggestions:
        parser.error(
            f"--include-suggestions lists the marked suggestions, and --pending_suggestions {args.pending_suggestions} leaves no marks. Use one of them."
        )

    if args.command not in ("doc_change_list_apply", "read"):  # they find their docs themselves
        _replace_titles_by_ids(args)
    with GoogleDocsClient(account=args.account) as client:
        if run := getattr(args, "run", None):
            return run(client, args, parser)
        if args.command == "list-folder":
            folder = _default_folder(args.folder)
            if not folder:
                parser.error(NO_FOLDER)
            files, paths = client.list_folder_tree(folder, drive_values=args.drive_values, open_to_anyone=args.open_to_anyone)
            folders = [{"id": key, "folder": path} for key, path in paths.items()]
            _print_json({"output_state": "ok", "folder_id": folder, "files": files, "folders": folders, "warnings": kept_elsewhere_warnings()})
        elif args.command == "read":
            short_links = not (args.link_addresses or args.include_links)
            result = read_doc_by_ID_or_title(
                client,
                args.doc,
                note_found=_say_found_by_title if _is_plain_text_read(args) else note_found_by_title,
                tab_id=args.tab,
                short_links=short_links,
                drive_values=not args.lines_with,
                pending_suggestions=args.pending_suggestions or ("mark" if args.include_suggestions else None),
            )
            if args.lines_with:
                found, shown = lines_with_words(result["text"], args.lines_with, section=args.section, code_blocks=result["code_blocks"])
                if not found:
                    in_section = f"section {args.section!r} of " if args.section else ""
                    words = " or ".join(map(repr, args.lines_with))
                    raise TargetNotFoundError(
                        f"No line of {in_section}{result['title']!r} (tab {result['tab_id']}) holds {words}. {' '.join(filter(None, [result.get('pending_suggestions_note'), *result.get('warnings', ())]))}".rstrip()
                    )
                _say_that_lines_are_plain_text(args)
                _print_notes_on_text(result)
                if args.format == "json":
                    of_doc = {key: result[key] for key in ("document_id", "title", "tab_id", "text_from", "warnings") if key in result}
                    section = {"section": args.section} if args.section else {}
                    _print_json({"output_state": "ok", **of_doc, **section, "lines": found, "text": "\n".join(shown)})
                else:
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
            checked = client.cold_read_check(args.doc, folder_id_or_url=_default_folder(None), with_text=args.with_text, with_activity=args.with_activity)
            _print_json(checked)
            if checked["output_state"] == "unknown":
                sys.stderr.write(f"nn-gdocs: can't tell whether the doc needs a cold read: {'; '.join(checked['reasons'])}\n")
            return {"current": 0, "exempt": 0, "unknown": 2}.get(checked["output_state"], 1)
        elif args.command == "probe-doc":
            _print_json(_with_output_state(client.probe_doc(args.doc, include_comments=args.include_comments)))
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
            file = args.file if args.changes is None else args.changes
            if not args.doc and file != "-" and not Path(file).exists():
                raise FileNotFoundError(
                    f"There is no file {file!r}. If that is the doc, give the changes too: {_TOOL_NAME} doc_change_list_apply {shlex.quote(file)} FILE"
                )
            changes = _load_json_list(file)
            out = apply_doc_change_list(
                client,
                changes,
                default_doc=args.doc,
                mode=args.mode,
                tab_id=args.tab,
                dry_run=args.dry_run,
                expected_revision_id=args.expected_revision_id,
                from_home_file=args.from_home_file,
            )
            _print_json(out)
            if out["output_state"] in ("refused", "conflict", "not_found", "error"):
                print(f"{_TOOL_NAME}: {_one_line('; '.join(out['reasons']))}", file=sys.stderr)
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
        elif args.command == "list-changes":
            _print_json(list_drive_changes(client, args.since))
        elif args.command == "format-tables":
            _print_json(
                _with_output_state(
                    client.format_tables(
                        args.doc,
                        tab_id=args.tab,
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
            _print_json(_with_output_state(note_calling_agent_after(client, res, post=args.text).to_dict()))
        elif args.command == "trash":
            if (args.approved_by_user is None and args.junk is None) != (args.expect_title is None):
                parser.error("--expect-title goes with --junk or --approved-by-user, and each of them needs it.")
            _print_json(
                client.trash_doc(args.doc, dry_run=args.dry_run, approved_by_user=args.approved_by_user, junk=args.junk, expect_title=args.expect_title)
            )
        elif args.command == "accept-suggestion":
            res = client.accept_suggestions(args.doc, suggestion_ids=args.suggestion_ids, is_agent=agent_account_matcher().matches, dry_run=args.dry_run)
            _print_json(_with_output_state(res.to_dict()))
        elif args.command == "reject-suggestion":
            res = client.reject_suggestion(args.doc, suggestion_id=args.suggestion_id)
            _print_json(_with_output_state(res.to_dict()))
        elif args.command == "delete-suggestion":
            res = client.delete_suggestion(args.doc, suggestion_id=args.suggestion_id)
            _print_json(_with_output_state(res.to_dict()))
    return 0


def run_nn_gdocs_cli(argv: list[str] | None = None) -> int:
    parser = build_parser()
    # Let argparse SystemExit (--help -> 0, usage errors -> 2 with empty stdout) pass through.
    args = parser.parse_args(argv)
    compact = args.command == "human-edits-watch"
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
    except Exception as exc:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        state = refusal_state(exc)
        if state is None:
            return fail("error", exc, 2)
        if state != "conflict":
            return fail(state, exc, 1)
        dry_run = {"dry_run": True} if getattr(args, "dry_run", False) else {}
        return fail(state, exc, 1, changed=False, **dry_run)


if __name__ == "__main__":
    sys.exit(run_nn_gdocs_cli())
