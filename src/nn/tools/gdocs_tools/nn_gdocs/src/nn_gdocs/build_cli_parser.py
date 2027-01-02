"""List all commands of nn-gdocs, and define those whose work has no file of its own.

A command whose work has one is defined and run there, by an add_..._command that build_parser calls: see CommandList in print_cli_result__common.
Not so: doc_change_list_apply, list-changes and check_cold_read are defined here, and doc_versions_list and doc_version_read in doc_old_versions;
all five run in nn_gdocs__cli.
"""

from __future__ import annotations

import argparse
import difflib
import functools
import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from nn_gdocs.check_table_widths import add_table_widths_command
from nn_gdocs.cold_read_check import MAX_WORDS_CHANGED, MAX_WORDS_UNREAD, RECORDS_FOLDER
from nn_gdocs.dead_threads_delete import add_dead_threads_command
from nn_gdocs.doc_draft import add_draft_commands
from nn_gdocs.doc_drive_values_change import add_drive_values_commands
from nn_gdocs.doc_old_versions import add_version_commands
from nn_gdocs.docs_text_find import add_docs_text_find_command
from nn_gdocs.docs_text_save import add_docs_text_save_command
from nn_gdocs.link_doc_names import add_link_doc_names_command
from nn_gdocs.plan_doc_changes__common import CHANGE_OPS
from nn_gdocs.plan_table_column_widths__common import DEFAULT_MAX_TABLE_WIDTH_PT, WIDE_MAX_TABLE_WIDTH_PT
from nn_gdocs.print_cli_result__common import _TOOL_NAME, DOC_HELP
from nn_gdocs.rename_docs import add_rename_command
from nn_gdocs.rewrite_guessed_arguments import rewrite_guessed_arguments
from nn_gdocs.run_auth_status import add_auth_commands
from nn_gdocs.run_human_edits_watch import add_human_edits_watch_command

OCCURRENCE_HELP = "Which match to use, counted from 1. Without it, text that occurs more than once is refused."
EDIT_MODE_HELP = (
    "auto (default): a direct edit, except on a doc whose header carries #suggest: there, only a change wholly inside one header line is "
    "direct, unless it touches the #edit or #suggest tag, and any other is a Suggested Edit. edit: always direct; on a #suggest doc, "
    "only for PAC (NN_glossary)."
)

_CHANGE_LIST_COMMAND = "doc_change_list_apply"
_OPS_WITHOUT_COMMAND = ("table_row_insert", "table_row_delete", "table_cell_set", "insert_before", "paragraph_kind_set", "note_answer")
_IN_ALL_DOCS = "read DOC --lines_with WORDS (one doc) or docs_text_find TEXT (all docs)"
_READ_COMMENTS = "read DOC --include-comments"
_FIXED_ANSWERS = {"list_comments": _READ_COMMENTS, "comments": _READ_COMMENTS, "find": _IN_ALL_DOCS, "search": _IN_ALL_DOCS}
_LEAST_NEARNESS = 0.6
_SAME_WORDS = {"add": "insert", "remove": "delete"}


def _read_format(value: str) -> str:
    """Agents guess markdown for the doc's text, which is Markdown."""
    return "text" if value == "markdown" else value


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

    def _get_values(self, action: argparse.Action, arg_strings: list[str]) -> Any:
        """argparse calls this for the words of each argument. A command's name may have - for _, _ for - and other capitals, and its arguments a guessed form."""
        if isinstance(action, argparse._SubParsersAction) and arg_strings:
            name = next((name for name in action.choices if _plain(name) == _plain(arg_strings[0])), arg_strings[0])
            parser = action.choices.get(name)
            arg_strings = [name, *(rewrite_guessed_arguments(name, arg_strings[1:], parser) if parser else arg_strings[1:])]
        return super()._get_values(action, arg_strings)

    def _check_value(self, action: argparse.Action, value: Any) -> None:
        """argparse calls this for each value that has to be one of a few. For an unknown command, say above the usage what to run instead."""
        if isinstance(action, argparse._SubParsersAction) and value not in action.choices and (answer := _what_to_run(value, action)):
            print(f"{_TOOL_NAME}: {value!r} is {answer}", file=sys.stderr)
        super()._check_value(action, value)


def _plain(name: str) -> str:
    return name.lower().replace("-", "_")


def _command_names(commands: argparse._SubParsersAction[Any]) -> Iterator[str]:
    for parser in commands.choices.values():
        below = next((action for action in parser._actions if isinstance(action, argparse._SubParsersAction)), None)
        yield from _command_names(below) if below else [parser.prog.removeprefix(f"{_TOOL_NAME} ")]


def _nearness(typed: str, name: str) -> float:
    return difflib.SequenceMatcher(None, _plain(typed), _plain(name)).ratio()


def _nearest_commands(typed: str, commands: argparse._SubParsersAction[Any]) -> list[tuple[float, str]]:
    """The one or two commands whose names are nearest to what was typed, best first. Of a name of two words, the second alone counts too."""
    all_of_them = [(max(_nearness(typed, name), _nearness(typed, name.split()[-1])), name) for name in _command_names(commands)]
    near = sorted((found for found in all_of_them if found[0] >= _LEAST_NEARNESS), key=lambda found: found[0], reverse=True)[:2]
    return near[:1] if near and near[0][0] == 1 else near


def _nearest_op(typed: str) -> tuple[float, str]:
    """The op of a doc_change_list whose name is nearest to what was typed, in whatever order its words are."""

    def in_order(name: str) -> str:
        return "_".join(sorted(_SAME_WORDS.get(word, word) for word in _plain(name).split("_")))

    return max((_nearness(in_order(typed), in_order(op)), op) for op in CHANGE_OPS)


def _what_to_run(typed: str, commands: argparse._SubParsersAction[Any]) -> str:
    """What the unknown command is, and what to run instead; "" if nothing is near."""
    if answer := _FIXED_ANSWERS.get(_plain(typed)):
        return f"no command. Run {answer}."
    near = _nearest_commands(typed, commands)
    nearness, op = _nearest_op(typed)
    if _CHANGE_LIST_COMMAND in commands.choices and nearness >= _LEAST_NEARNESS and nearness > (near[0][0] if near else 0):
        if op in _OPS_WITHOUT_COMMAND:
            change = json.dumps([_example_change(op, commands.choices[_CHANGE_LIST_COMMAND].description or "")])
            return f"no command, but {op} is an op of {_CHANGE_LIST_COMMAND}. Run: echo '{change}' | {_TOOL_NAME} {_CHANGE_LIST_COMMAND} DOC -"
        near = _nearest_commands(op.partition("_")[0], commands)  # insert_after is edit-insert as a command
    return f"no command. Nearest: {' or '.join(name for _, name in near)}." if near else ""


def _example_change(op: str, help_text: str) -> dict[str, Any]:
    """A change with this op and each field that it needs, read off the op's form in the help of doc_change_list_apply. A form marks an optional value with ?."""
    form = re.search(rf'\{{"op": "{op}", (.*?)\}}', help_text)
    fields = re.findall(r'"(\w+)": (.*?)(?=, "\w+":|$)', form[1] if form else "")
    return {"op": op} | {
        field: (["CELL", "CELL"] if field == "cells" else ["ID"]) if value.startswith("[") else field.upper()
        for field, value in fields
        if not value.endswith("?")
    }


@functools.cache  # tests run hundreds of commands in one process, and building it takes longer than most commands
def build_parser() -> argparse.ArgumentParser:
    parser = NnGdocsParser(
        prog="nn-gdocs",
        description=(
            "Shared Google Docs CLI with native Suggested Edits and anchored comments. "
            "Exit 0 if the command succeeded, 1 if the target was not found / check failed / "
            "write was refused, 2 on usage, config, auth, API, or unexpected error "
            "(human-edits-watch streams events and may exit 130 on Ctrl-C)."
        ),
        epilog=(
            "Read a doc before you change it, and follow how_to_change, which says what the doc's #edit or #suggest tag allows. read gives it, and so does the result of each command that "
            "places a change or a comment in a doc's text, except link_doc_names, for a doc that you haven't read. Before your first change in a "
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

    add_auth_commands(sub)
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

    add_table_widths_command(sub)
    add_version_commands(sub, doc_help=DOC_HELP)

    # check_cold_read
    crc = sub.add_parser(
        "check_cold_read",
        help="Say whether a doc has changed since its last cold read.",
        description=(
            f"Compare a doc with the record of its last cold read, kept on ned-box in {RECORDS_FOLDER}. Prints output_state: "
            f"changed (more than {MAX_WORDS_CHANGED} words since the last read of the whole doc: read all of it again), changed_a_little (more than "
            f"{MAX_WORDS_UNREAD} words that no read has covered, not even one of the changed paragraphs alone: give those a read with changed_paragraphs_cold_read), current, never (no read is on record), exempt (a kind of doc that "
            "needs no cold read, one whose header has the line cold_read_frequency: never, or one outside the NN folder) or unknown (reasons says why, such as a machine with no records folder). An exempt kind is "
            "decided first, before the record is read, and the NN folder is looked up only for changed, changed_a_little or never. Pending suggestions count as accepted, and the header doesn't count. "
            "fingerprint stands for the text that this compares; pass it to doc_full_review_record after a full review of that text. "
            f"words_changed (which stops counting at {MAX_WORDS_CHANGED + 1}), words_unread (at {MAX_WORDS_UNREAD + 1}) and read_at, the time of the last read of the whole doc, are set when there is a record, and line is the reminder reads and edits show, or null. For changed and changed_a_little, line is null if the title ends in __contract, because jobs read changed contracts; but before you ask the user to read one, make the read that is due (prose_review__AA, step 2). "
            "Exit 0 if current or exempt, 1 if changed, changed_a_little or never (or the doc isn't found), 2 if unknown or on error."
        ),
    )
    crc.add_argument("doc", help=DOC_HELP)
    crc.add_argument("--with_text", action="store_true", help="Add text: what a cold read covers, with suggestions applied and the header left out.")
    crc.add_argument(
        "--with_activity",
        action="store_true",
        help="Add activity: text_changed_at, user_changed_at and user_commented_at, the times in UTC when the doc last changed, when someone other than our "
        "agent accounts last changed it, and when such a person last wrote a comment, a reply or a suggestion. null if never, or if Google doesn't say; reasons then says why it doesn't.",
    )

    # read
    rd = sub.add_parser(
        "read",
        help="Read doc text (pending suggestions applied), links, and open threads.",
        description="Read a Google Doc, by default with its pending suggestions applied, as if they were accepted; pending_suggestions_note then says how many there are. If the result has text_from, the text comes from the page's file: it can hold changes on which the user hasn't decided, and no note counts them. Suggestions still open in the Google Doc aren't in it: suggestion_threads has them. threads_awaiting_agent, above the text, lists every open comment or suggestion thread "
        "whose last message is from a person. closed_threads_left_out counts the resolved comments and the accepted or rejected "
        "suggestions that the output leaves out. owner is the agent that looks after the doc. last_full_review and user_approval have time, and text_changed: whether "
        "the text below the header has changed since, or null if that isn't known. If Drive doesn't give these, drive_values_error says why. how_to_change says what the doc's #edit or #suggest tag allows. [[TITLE]] in the text is a link "
        "to the NN doc with that title, also in text that you write. <chip: WORDS> is a smart chip (a date, person, file or dropdown), which can't be found or changed as text. With --lines_with, stdout is plain text unless --format json is given. Plain text is empty if nothing is found or on an error. "
        "Exit 0 if read, 1 if the doc, the tab or a line with WORDS isn't found, or the doc kept changing during a read with --pending_suggestions apply or exclude (conflict), 2 on error.",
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
        type=_read_format,
        choices=["json", "text"],
        help="'json' gives JSON with --lines_with too: lines (the lines found) and text (what is otherwise printed). 'text' prints only the doc's text, "
        "or the part that --section, --tail-chars or --outline-only asks for. Default: text with --lines_with, else json.",
    )
    rd.add_argument(
        "--pending_suggestions",
        choices=["mark", "apply", "exclude"],
        help="'apply' gives the text, header and links as if all pending suggestions were accepted, without marks, and lists their IDs in applied_suggestion_ids. "
        "'exclude' gives them as if all were rejected. 'mark' shows them in the text as [+SUGGESTED_INS:...] and [-SUGGESTED_DEL:...]: use it before you change the page. "
        "Default: apply, because agents follow a page with its pending suggestions in it, but exclude for a doc that anyone with its link can open, or if Drive doesn't say who can. "
        "Without this option, a doc that keeps changing during the read is given as with mark, and warnings says so. "
        "apply and exclude don't go with --include-suggestions, which alone means mark.",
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
    trim.add_argument(
        "--include-suggestions", action="store_true", help="Add the open suggestion threads and the suggestions in the text, which then has their marks."
    )
    trim.add_argument("--include-links", action="store_true", help="Add the links with their addresses, and show every address in the text too.")

    # probe-doc
    pd = sub.add_parser(
        "probe-doc",
        help="Lightweight Drive probe returning version, modified_time, last_modifying_user, and optional comments.",
        description="Probe a Google Doc's Drive metadata without fetching the full doc body. Exit 0 if probed, 1 if not found, 2 on error.",
    )
    pd.add_argument("doc", help=DOC_HELP)
    pd.add_argument("--include-comments", action="store_true", help="Include all comments.")

    # list-changes
    lc = sub.add_parser(
        "list-changes",
        help="List the files in the account's Drive that changed since an earlier call.",
        description=(
            "List the files that changed after TOKEN, with their modified_time and last_modifying_user, and give the token for the next call as next_token. "
            "A rename or a move is listed too, and one change can be listed twice: compare modified_time. Exit 0 if listed, 2 on error."
        ),
    )
    lc.add_argument("--since", metavar="TOKEN", help="The next_token of an earlier call. Without it, no change is listed, and next_token stands for now.")

    add_human_edits_watch_command(sub)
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
    cr.add_argument(
        "--from-md",
        type=Path,
        help="Optional Markdown file to import with formatting & links. Text such as <name> stays as typed; only <ADDRESS>, <EMAIL> and <br> keep their Markdown meaning.",
    )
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
            description=f"{mode_desc} Exit 0 if applied, 1 if doc/tab/text not found, the text occurs more than once or holds words of a pending suggestion, or the doc changed, 2 on error.",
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

    add_draft_commands(sub)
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
            '{"op": "table_row_delete", "row_key": FIRST_CELL} or, with the texts of the whole row as read shows them, so that a row that someone has changed stays, '
            '{"op": "table_row_delete", "cells": [CELL, ...]} (refused for a table\'s first row and for a row with a person\'s open comment or suggestion; the result has its cells), '
            '{"op": "table_cell_set", "row_key": FIRST_CELL, "column": HEADER, "text": NEW, "expect": OLD?} (with expect, refused unless the cell reads OLD). '
            'In NEW, a line that starts with "- " becomes a bullet, and one that starts with one to six # and a space a heading. Lines that start with 1. , 2. and so on, right below '
            "each other, become a numbered list, or items of the one right above or below them; warnings names those that stay as typed, and why. In table cells and code blocks all of them "
            "stay as typed, and so do # and new numbered lists in a doc whose title ends in __prompt, __instructions or __messages. Exception there: where T names a heading by its # marks, the line in its place is a heading, of the level that its own # give. For a paragraph that is there already, use paragraph_kind_set. "
            "Each change made as a suggestion returns its suggestion_ids. If a suggestion of yours answers a person's comment, don't reply there, but name the comment, so that it no longer counts as unanswered: "
            'give the change two more fields, "answers_comment": COMMENT_ID, "last_message_time": TIME. For suggestions that exist already, such as those of doc_draft_apply, send '
            '{"op": "note_answer", "comment_id": ID, "last_message_time": TIME, "suggestion_ids": [ID, ...]} (it changes nothing in the doc). TIME is the time of the last message in the thread that you have read, '
            "as threads_awaiting_agent in a read gives it; if the person has written since, the change is invalid, and the reason gives the new message. "
            "In a person's thread, a reply that starts with Suggested or holds a suggestion's ID is refused, and one that starts with Deferred must link where the work is tracked."
        ),
    )
    ca.add_argument("doc", nargs="?", help='Document ID, URL or exact title for every change that has no "doc" field of its own.')
    ca_file = ca.add_mutually_exclusive_group(required=True)
    ca_file.add_argument(
        "file",
        nargs="?",
        metavar="FILE",
        help="Path to a JSON file holding the list of changes, or - to read it from stdin. A single argument without --changes is FILE: then each change names its doc.",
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
        "--from_home_file",
        action="store_true",
        help="Only for docs_manager's program that writes a Google Doc from the file that is its page's home: changes such a doc, and refuses any other.",
    )
    ca.add_argument(
        "--dry-run",
        action="store_true",
        help="Read and plan every change, report what would happen, write nothing. Rarely needed: a real run writes only the changes it can place, so do with each refused one what its reason says; dry-run when the changes must land all together.",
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

    add_link_doc_names_command(sub)
    # format-tables
    ft = sub.add_parser(
        "format-tables",
        help="Resize all tables in one tab (default: first tab) to the column widths that need the fewest lines.",
        description=(
            "Resize all tables in one tab to the column widths that need the fewest lines: at most "
            f"{DEFAULT_MAX_TABLE_WIDTH_PT:g} points in all in a Pageless tab, or {WIDE_MAX_TABLE_WIDTH_PT:g} for a table that would otherwise split words, and the page width minus margins with --no-pageless. "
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
        "--expected-revision-id",
        help="Fail cleanly if the document revision changed since this revision ID (e.g. from --dry-run).",
    )
    ft.add_argument(
        "--no-pageless",
        action="store_true",
        help="Keep existing page mode (and the printable page width as the limit) and only update table column widths.",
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
        "In a person's thread, a reply that starts with Suggested or holds a suggestion's ID, such as suggest.abc123, is refused, because the user sees the suggestion in the text: "
        "if yours answers the thread, don't reply. A reply that starts with Deferred must link the agent_tasks__list row or GitHub issue that tracks the work.",
    )
    ry.add_argument("doc", help=DOC_HELP)
    thread_group = ry.add_mutually_exclusive_group(required=True)
    thread_group.add_argument("--comment-id", help="Comment thread ID.")
    thread_group.add_argument("--suggestion-id", help="Suggestion thread ID.")
    ry.add_argument("--text", required=True, help="Reply body.")
    ry.add_argument("--resolve", action="store_true", help="Resolve the thread with this reply. Refused unless an agent account started the thread.")
    ry.add_argument("--reopen", action="store_true", help="Reopen the thread with this reply.")

    add_docs_text_find_command(sub)
    add_docs_text_save_command(sub)
    add_drive_values_commands(sub)
    add_rename_command(sub)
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
            "has answered, or a pending suggestion; or that a person edited or commented on in the last 7 days. Links from folders "
            "named archived don't count. Drive can credit a person's edit to an agent that edited within the same half minute, so if you know "
            "of such an edit, wait until it is 7 days old, unless the user has already said that this very doc may go (--approved-by-user). The text of the doc's first tab is saved in ~/.local/state/NN_logs/tools/gdocs_tools/trashed_docs/, unless its title is a throwaway one, and the trash is logged to "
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

    add_dead_threads_command(sub)
    return parser


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
