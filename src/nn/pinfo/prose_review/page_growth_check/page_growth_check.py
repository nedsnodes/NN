"""Count how many words the fixes of a cold read add to each page, so that the agent that wrote them can shorten them once if they add too many.

Usage:
    uv run python -m nn.pinfo.prose_review.page_growth_check CHANGES.json [--doc DOC | --file PATH] [--account ACCOUNT]

CHANGES.json is a doc_change_list, as nn-gdocs doc_change_list_apply takes it. A replace adds the words of its new text minus those that
it finds; insert_after, insert_before and append add the words of their text; the other changes aren't counted. A page may get 3% of the words
that it has now, rounded down. The command calls no model and changes nothing. prose_review__contract, section 7, says the rest.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.pinfo.prose_review.suggestions_accept__common import accept_suggestions

TOOL_NAME = "page_growth_check"
COMMAND = f"uv run python -m nn.pinfo.prose_review.{TOOL_NAME}"
NN_GDOCS = Path(".local/share/nn-gdocs-venv/bin/nn-gdocs")  # in the home folder
LIMIT_PERCENT = 3
INSERT_OPS = ("insert_after", "insert_before")
COUNTED_OPS = ("replace", *INSERT_OPS, "append")
TABLE_OPS_WITH_WORDS = ("table_row_insert", "table_cell_set")
# The same as CHANGE_OPS in nn_gdocs, a package that nn can't import.
KNOWN_OPS = (*COUNTED_OPS, *TABLE_OPS_WITH_WORDS, "table_row_delete", "paragraph_kind_set", "comment", "reply")
EXIT_CODES = {"within_limit": 0, "over_limit": 1}

Runner = Callable[..., subprocess.CompletedProcess]


class InputError(Exception):
    """The list or a page can't be used; each reason says why and what to do."""

    def __init__(self, reasons: Sequence[str]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons = list(reasons)


@dataclass
class Page:
    name: str  # as the first change that counts names it, or DOC or PATH
    words_now: int
    changes: list[dict[str, Any]] = field(default_factory=list)

    def show(self) -> dict[str, Any]:
        words_added = sum(change["words_added"] for change in self.changes)
        words_limit = self.words_now * LIMIT_PERCENT // 100
        return {
            "page": self.name,
            "words_now": self.words_now,
            "words_added": words_added,
            "words_limit": words_limit,
            "over_limit": words_added > words_limit,
            "changes": sorted(self.changes, key=lambda change: (-change["words_added"], change["index"])),
        }


def count_words(text: str) -> int:
    return len(text.split())


# --- The list ---


def read_text(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise InputError([f"can't read {path}: {error}. Give the path of a text file in UTF-8."]) from error


def read_changes(path: str, *, has_default_page: bool) -> list[dict[str, Any]]:
    try:
        changes = json.loads(read_text(path))
    except json.JSONDecodeError as error:
        raise InputError([f"{path} isn't JSON: {error}. Give a doc_change_list, which is a JSON list of changes."]) from error
    if not isinstance(changes, list):
        raise InputError([f"{path} holds no JSON list. Give a doc_change_list, which is a JSON list of changes."])
    problems = [(index, find_problem(change, has_default_page)) for index, change in enumerate(changes)]
    if reasons := [f"{path}, change {index} (the first is 0): {problem}" for index, problem in problems if problem]:
        raise InputError(reasons)
    return changes


def find_problem(change: Any, has_default_page: bool) -> str | None:
    """What keeps the change from being counted, and what to do, or None."""
    if not isinstance(change, dict):
        return 'it isn\'t a JSON object. Write each change as an object, such as {"op": "replace", "find": "OLD", "text": "NEW"}.'
    op = change.get("op")
    if op not in KNOWN_OPS:
        return f"its op is {json.dumps(op)}, which nn-gdocs doc_change_list_apply doesn't know. Use one of: {', '.join(KNOWN_OPS)}."
    if op not in COUNTED_OPS:
        return None
    for name in ("text",) if op == "append" else ("find", "text"):
        may_be_empty = op == "replace" and name == "text"  # which deletes what it finds
        if not isinstance(change.get(name), str) or not (change[name] or may_be_empty):
            return f"{op} needs {name}, a {'text' if may_be_empty else 'text that is not empty'}. Add it."
    if not change.get("doc") and not has_default_page:
        return "it names no page. Give it a doc, or give --doc DOC or --file PATH for all changes without one."
    return None


def count_words_added(change: dict[str, Any]) -> int:
    return count_words(change["text"]) - (count_words(change["find"]) if change["op"] == "replace" else 0)


# --- The pages ---


def read_doc(doc: str, account: str, nn_gdocs: Path, runner: Runner) -> tuple[str, str]:
    """The doc's ID, and its text as if every pending suggestion were accepted, as cold readers get it."""
    # The addresses add no word. They show nn-gdocs that a program reads, so that it doesn't count the read in the trial of the writing guides.
    answer = run_nn_gdocs(["read", doc, "--link_addresses", "--pending_suggestions", "mark"], account=account, nn_gdocs=nn_gdocs, run=runner)
    document_id, text = answer.get("document_id"), answer.get("text")
    if not isinstance(document_id, str) or not isinstance(text, str):
        raise NnGdocsError(f"nn-gdocs read {doc} gave no document_id or no text")
    suggestions = answer.get("suggestions")  # with these, a marker that the doc only quotes stays as it is
    return document_id, accept_suggestions(text, None if suggestions is None else [suggestion["text"] for suggestion in suggestions])


def count_changes(args: argparse.Namespace, home: Path, runner: Runner) -> dict[str, Any]:
    changes = read_changes(args.changes, has_default_page=bool(args.doc or args.file))
    file_page = Page(args.file, count_words(read_text(args.file))) if args.file else None
    pages: list[Page] = []  # in the order of the list
    docs_by_name: dict[str, Page] = {}
    docs_by_id: dict[str, Page] = {}
    unread: dict[str, str] = {}  # why, by the doc's name
    for index, change in enumerate(changes):
        if change["op"] not in COUNTED_OPS:
            continue
        name = str(change.get("doc") or args.doc or "")
        if name in unread:
            continue
        if name and name not in docs_by_name:
            try:
                document_id, text = read_doc(name, args.account, home / NN_GDOCS, runner)
            except NnGdocsError as error:
                unread[name] = (
                    f"can't read the doc {name}: {str(error).rstrip('.')}. Check its name or ID and the account ({args.account}), and run this again."
                )
                continue
            docs_by_name[name] = docs_by_id.setdefault(document_id, Page(name, count_words(text)))
        page = docs_by_name[name] if name else file_page
        assert page is not None  # find_problem saw to it
        if page not in pages:
            pages.append(page)
        page.changes.append({"index": index, "words_added": count_words_added(change), "find": None if change["op"] == "append" else change["find"]})
    if unread:
        raise InputError(list(unread.values()))
    shown = [page.show() for page in pages]
    return {
        "output_state": "over_limit" if any(page["over_limit"] for page in shown) else "within_limit",
        "table_changes_with_text_not_counted": sum(change["op"] in TABLE_OPS_WITH_WORDS for change in changes),
        "pages": shown,
    }


# --- The command ---


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=f"Exit 0 if no page gets more than {LIMIT_PERCENT}% more words, 1 if at least one does, 2 if it can't tell.\n\n" + (__doc__ or ""),
    )
    parser.add_argument("changes", metavar="CHANGES.json", help="a UTF-8 file with the doc_change_list")
    page = parser.add_mutually_exclusive_group()
    page.add_argument("--doc", help="the Google Doc of the changes that name none: an ID, a URL or an exact title")
    page.add_argument("--file", metavar="PATH", help="the local file, in UTF-8, of the changes that name no doc")
    parser.add_argument("--account", default="claude", help="the account for nn-gdocs (default: claude)")
    return parser


def main(argv: Sequence[str] | None = None, *, home: Path | None = None, runner: Runner = subprocess.run) -> int:
    args = build_parser().parse_args(argv)
    try:
        output = count_changes(args, home or Path.home(), runner)
    except InputError as error:
        output = {"output_state": "error", "reasons": error.reasons}
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output = {"output_state": "error", "reasons": [f"unexpected {type(error).__name__}: {error}"]}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: run it as: {COMMAND}", file=sys.stderr)
    sys.exit(2)
