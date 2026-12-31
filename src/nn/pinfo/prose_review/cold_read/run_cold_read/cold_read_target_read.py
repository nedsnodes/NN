"""Read the text for a cold read, a local file or a Google Doc, and what a cold_read_snapshot of that doc will hold."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.pinfo.prose_review.cold_read.run_cold_read.contract_of_doc import has_unchecked_promises
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import ColdReadTarget
from nn.pinfo.prose_review.cold_read.run_cold_read.message_sections__common import (
    find_message_headings,
    is_file_of_messages,
    split_google_doc,
    split_into_sections,
)
from nn.pinfo.prose_review.cold_read.run_cold_read.visible_text__common import accepted_visible_text
from nn.pinfo.prose_review.glossary_read__common import find_text_owner
from nn.pinfo.prose_review.suggestions_accept__common import accept_suggestions

Runner = Callable[..., subprocess.CompletedProcess]


class RunColdReadError(ValueError):
    """An input (doc, file, reader, setup) is unusable; the message says which and what to do."""


def _run_nn_gdocs(command: list[str], needs: str, args: argparse.Namespace, *, runner: Runner, nn_gdocs_bin: Path) -> dict:
    """The JSON object an nn-gdocs command printed; an error naming the command if its `needs` field isn't text."""
    failure = ""
    try:
        data = run_nn_gdocs(command, account=args.account, nn_gdocs=nn_gdocs_bin, run=runner)
    except NnGdocsError as error:
        if error.exit_code is None:
            raise RunColdReadError(f"{error}; check {nn_gdocs_bin} and try once more") from error
        # check_cold_read exits 1 or 2 when a doc is due or has no cold_read_snapshot yet, so only the output tells whether it worked.
        data, failure = error.output or {}, str(error)
    if not isinstance(data.get(needs), str):
        cause = failure or f"nn-gdocs {' '.join(command)} gave no {needs}"
        raise RunColdReadError(f"{cause}; check the doc ID and that `nn-gdocs --account {args.account} auth status` is ok")
    return data


def read_cold_read_snapshot(args: argparse.Namespace, target: ColdReadTarget, *, runner: Runner, nn_gdocs_bin: Path) -> tuple[dict | None, bool]:
    """The cold_read_snapshot's fields about the doc, taken from the revision the readers get, or None if the doc is exempt; and has_unchecked_promises."""
    read_at = datetime.now(UTC).isoformat(timespec="seconds")
    data = _run_nn_gdocs(["check_cold_read", target.doc_id or args.doc, "--with_text"], "output_state", args, runner=runner, nn_gdocs_bin=nn_gdocs_bin)
    if data["output_state"] == "exempt":
        return None, False
    if not all(isinstance(data.get(key), str) for key in ("doc_id", "text")):
        raise RunColdReadError(
            f"nn-gdocs check_cold_read {args.doc} --with_text gave no doc_id or text ({data['output_state']}: {'; '.join(data.get('reasons') or [])}); check that `nn-gdocs --account {args.account} auth status` is ok, then run the tool again once; if it fails the same way, report it to tools_manager"
        )
    # Someone may have edited the doc between the two calls: then the fingerprint isn't that of the text the readers get.
    fingerprint = data.get("fingerprint") if data.get("revision_id") == target.revision_id else None
    fields = {
        "doc_id": data["doc_id"],
        "title": target.title,
        "read_at": read_at,
        "revision_id": target.revision_id,
        "text": data["text"],
        "fingerprint": fingerprint,
    }
    return fields, has_unchecked_promises(target.title, data)


def read_cold_read_target(args: argparse.Namespace, *, runner: Runner, nn_gdocs_bin: Path) -> ColdReadTarget:
    if args.file:
        text, title = args.file.read_text(encoding="utf-8"), args.title or args.file.name.removesuffix(".md")
        sections = split_into_sections(text, find_message_headings(text)) if is_file_of_messages(title) else ()
        return ColdReadTarget(text=text, doc=None, title=title, revision_id=None, owner=find_text_owner(text, os.environ), sections=sections)
    data = _run_nn_gdocs(["read", args.doc, "--link_addresses", "--pending_suggestions", "mark"], "text", args, runner=runner, nn_gdocs_bin=nn_gdocs_bin)
    title, suggestions = str(data.get("title") or args.doc), data.get("suggestions")
    if is_file_of_messages(title):
        text, suggested, sections = split_google_doc(data["text"], suggestions, data.get("code_blocks") or [])
    else:
        (text, suggested), sections = accepted_visible_text(data["text"], suggestions), ()
    return ColdReadTarget(
        text=text,
        doc=args.doc,
        title=title,
        revision_id=data.get("revision_id"),
        doc_id=data.get("document_id"),
        tab_id=data.get("tab_id"),
        before_rule=data.get("header_before_first_hr") or None,
        text_with_links=accept_suggestions(data["text"], None if suggestions is None else [suggestion["text"] for suggestion in suggestions]),
        suggested=suggested,
        owner=str(data.get("owner") or "") or None,
        owner_problem=str(data.get("drive_values_error") or "") or None,
        sections=sections,
    )


if __name__ == "__main__":
    print("cold_read_target_read: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
