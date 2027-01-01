"""What the commands of nn-gdocs share: print a result, put a doc's ID in place of its title, and read a list of changes."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from nn_gdocs.google_docs_client import FOUND_BESIDE_FIELDS, FOUND_DOC_FIELDS, GoogleDocsClient, WriteResult, find_doc_id_of_title, found_by_title

_TOOL_NAME = "nn-gdocs"
DOC_HELP = "Document ID or URL, or the doc's exact title in the NN folder, such as NN_glossary."
NO_FOLDER = "Pass a folder ID/URL or set NN_GDOCS_DEFAULT_FOLDER."

# A module adds its commands to this list. set_defaults gives each one run(client, args, parser), which returns the exit code, or run_without_client(args, parser)
# if it opens its own client. check(args, parser) is for arguments to refuse before a client is opened.
CommandList = argparse._SubParsersAction


def _one_line(exc: BaseException | str) -> str:
    return " ".join(str(exc).split()) or type(exc).__name__


def _print_json(data: dict[str, Any], *, compact: bool = False) -> None:
    if found := found_by_title.get({}):
        data = {"output_state": data["output_state"], **found, **data} if "output_state" in data else {**found, **data}
    if compact:
        print(json.dumps(data, ensure_ascii=False))
    else:
        print(json.dumps(data, indent=2, ensure_ascii=False))


def _print_reasons(report: dict[str, Any]) -> None:
    """Say on stderr why a command didn't do all that it was asked."""
    print(f"{_TOOL_NAME}: {_one_line('; '.join(report['reasons']))}", file=sys.stderr)


def _with_output_state(data: dict[str, Any], state: str = "ok") -> dict[str, Any]:
    if "output_state" in data:
        return data
    return {"output_state": state, **data}


def _with_how_to_change(result: WriteResult) -> dict[str, Any]:
    """Return a write's result as the command prints it, with the rules for changing the doc near the top, as in a read."""
    return {"output_state": result.output_state, "how_to_change": result.how_to_change, **result.to_dict()}


def _load_json_list(file: str) -> Any:
    """What --changes FILE holds; - reads stdin."""
    raw_json = sys.stdin.read() if file == "-" else Path(file).read_text(encoding="utf-8")
    try:
        return json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"--changes is not valid JSON ({exc.msg} at line {exc.lineno}); pass a JSON list of change objects.") from exc


def _is_plain_text_read(args: argparse.Namespace) -> bool:
    """Whether the command is a read whose stdout holds only text of the doc, so nothing else, such as an error, may be printed there."""
    return args.command == "read" and (args.format or ("text" if args.lines_with else "json")) == "text"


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
    if found and args.command == "human-edits-watch":  # its stdout has a form of its own
        _say_found_by_title(found["resolved_from_title"], found["document_id"])
        found_by_title.set({})


def _say_found_by_title(title: str, doc_id: str) -> None:
    """Say on stderr which doc has the title, for a command whose stdout has no place for it."""
    print(f"{_TOOL_NAME}: {title!r} is the doc {doc_id}", file=sys.stderr)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
