"""Change a Google Doc by editing a draft: save its text as a Markdown file, then find what was changed in the file and make those changes.

``save_draft`` writes the text without pending suggestions, and beside it a copy to compare with. ``apply_draft`` compares the edited file
with that copy, merges in what others have changed in the doc since, and turns the rest into a doc_change_list (``doc_change_list_apply``).
A draft is written whole or not at all: if a part of it can't be made, or others changed the same line, nothing is written and the result says why.
"""

from __future__ import annotations

import argparse
import functools
import json
import re
import shlex
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from nn_gdocs.cold_read_check import cold_read_line
from nn_gdocs.compare_draft_lines__common import (
    _TYPED_NUMBER_RE,
    _ComparedLine,
    _is_row,
    _numbers_as_marks,
    _row_cells,
    _without_added_blank_lines,
    merge_lines,
)
from nn_gdocs.doc_and_folder_ids__common import doc_url
from nn_gdocs.doc_body_elements__common import select_tab
from nn_gdocs.doc_change_list_apply import AFTER_REFUSALS, apply_doc_change_list
from nn_gdocs.doc_header_lines__common import ChangeMode, resolve_write_mode
from nn_gdocs.doc_paragraph_place__common import _keeps_marks_as_typed
from nn_gdocs.doc_text_index import short_links_as_words
from nn_gdocs.find_draft_changes import _ChangeFinder
from nn_gdocs.google_docs_client import GoogleDocsClient, doc_name_linker
from nn_gdocs.nn_gdocs_errors import ExportTargetExistsError, RevisionConflictError, WriteUnconfirmedError
from nn_gdocs.page_words__common import words_changed_between
from nn_gdocs.pages_kept_elsewhere import read_pages_kept_elsewhere
from nn_gdocs.pages_with_file_as_home import page_list_warnings, refuse_if_home_is_file, why_home_is_file_if_listed
from nn_gdocs.print_cli_result__common import _TOOL_NAME, DOC_HELP, CommandList, _one_line, _print_json
from nn_gdocs.read_draft_lines__common import _NO_MARK, _NUMBER, DraftLine, draft_lines
from nn_gdocs.write_mode__common import how_to_change

_ATTEMPTS = 3


def _paths(draft: Path) -> tuple[Path, Path, Path]:
    return draft.with_suffix(".base.json"), draft.with_suffix(".threads.json"), draft.with_suffix(".comments.json")


def save_draft(
    client: GoogleDocsClient, doc_id_or_url: str, *, folder: Path, file_name: str | None = None, tab_id: str | None = None, with_text: bool = False
) -> dict[str, Any]:
    """Write a doc's text to TITLE.md in folder, or to file_name there, for editing, with a copy to compare it with and the open threads in files beside it."""
    doc_id, tab, tab_id_only = client._resolve_doc_and_tab(doc_id_or_url, tab_id)
    read_pages_kept_elsewhere()  # a list that can't be used is an error
    raw = client.get_raw_doc(doc_id, include_comments=True)
    title = str(raw.get("title") or doc_id)
    _, tab = select_tab(raw, tab_id=tab, id_only=tab_id_only)  # its ID, so that the draft goes back to it when tabs are moved or renamed
    tab_id_only = tab is not None
    draft = folder / (file_name or re.sub(r"[^\w.-]+", "_", title).strip("_.") + ".md")
    base_file, threads_file, comments_file = _paths(draft)
    if taken := [p for p in (draft, base_file, threads_file, comments_file) if p.exists()]:
        raise ExportTargetExistsError(
            f"Already there: {', '.join(map(str, taken))}. They may hold edits that aren't in the doc yet. Give another --dir or file, or delete them first."
        )
    names = doc_name_linker(client, doc_id=doc_id, doc_title="")
    lines = draft_lines(raw, tab_id=tab, tab_id_only=tab_id_only, is_short_link=names.is_short_link)
    text = "\n".join(line.shown for line in lines) + "\n"
    threads = {kind: [t for t in raw.get(kind) or [] if isinstance(t, dict) and t.get("status") == "OPEN"] for kind in ("comments", "suggestions")}
    draft.parent.mkdir(parents=True, exist_ok=True)
    draft.write_text(text, encoding="utf-8", newline="")
    base = {"document_id": doc_id, "title": title, "tab_id": tab, "tab_id_only": tab_id_only, "text": text}
    base["numbered"] = [n for n, line in enumerate(lines) if line.number]
    base_file.write_text(json.dumps(base), encoding="utf-8")
    threads_file.write_text(json.dumps(threads, ensure_ascii=False, indent=1), encoding="utf-8")
    return {
        "output_state": "ok",
        "document_id": doc_id,
        "url": doc_url(doc_id),
        "title": title,
        "draft": str(draft),
        "threads": str(threads_file),
        "open_comments": len(threads["comments"]),
        "open_suggestions": len(threads["suggestions"]),
        "cold_read": cold_read_line(raw),
        "next": why_home_is_file_if_listed(doc_id)
        or (
            f"Edit {draft}, then run nn-gdocs --account {client.account} doc_draft_apply {shlex.quote(str(draft))}. The draft leaves pending suggestions out. To comment or "
            f"reply too, first write {comments_file}: a JSON list of the comment and reply changes that doc_change_list_apply --help describes."
        ),
        "warnings": [*names.warnings, *page_list_warnings()],
        **({"text": text} if with_text else {}),
    }


def _load_comments(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        changes = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} isn't valid JSON: {exc}. Correct it, and run the same command again.") from None
    if not isinstance(changes, list) or not all(isinstance(c, dict) and c.get("op") in ("comment", "reply") for c in changes):
        raise ValueError(f'{path} must hold a JSON list of objects whose "op" is "comment" or "reply". Edit the text in the draft itself.')
    if any("doc" in c for c in changes):
        raise ValueError(f'{path}: a comment or reply beside a draft goes to the draft\'s own doc, so leave "doc" out.')
    return changes


_THREAD_KINDS = (("comments", "commentId", "comment_id"), ("suggestions", "suggestionId", "suggestion_id"))


def _comments_that_cannot_be_posted(
    comments: list[dict[str, Any]], raw: dict[str, Any], lines: Sequence[DraftLine], finder: _ChangeFinder, *, is_changed: bool, is_renumbered: bool
) -> list[tuple[str, str]]:
    """Each such comment or reply, with the reason: what a dry run of the changes can't tell."""
    threads = {key: {thread.get(field) for thread in raw.get(kind) or []} for kind, field, key in _THREAD_KINDS}
    shown = [
        (char, at) for line in lines for part in (line.cells or (line,)) if part.at for char, at in [*zip(part.text, part.at, strict=True), ("\n", _NO_MARK)]
    ]
    shown = [(char, at) for char, at in shown if at not in finder.chips and (at != _NO_MARK or char == "\n")]
    draft_text = "".join(char for char, _ in shown)
    found = []
    for comment in comments:
        words = str(comment.get("find"))
        wrong = [f"The doc has no {key.removesuffix('_id')} {comment[key]}" for key in threads if comment.get(key) and comment[key] not in threads[key]]
        if comment["op"] == "reply" and wrong:
            found.append((str(comment.get("text")), f"{wrong[0]}. The .threads.json file beside the draft has the IDs."))
        elif is_changed and "occurrence" in comment:
            why = "Someone has changed the doc since the draft was saved, so its occurrence may be another one now. Give words that stand there only once."
            found.append((words, why))
        elif is_renumbered and re.search(r"^\d+\. ", words, re.MULTILINE):
            why = (
                "Someone has changed the numbered items since the draft was saved, so this number may be another item's now. Give the words without the number."
            )
            found.append((words, why))
        elif "occurrence" in comment:
            forms = (words, short_links_as_words(words))
            starts = next((at for form in forms if (at := [shown[m.start()][1] for m in re.finditer(re.escape(form), draft_text)])), [])
            if starts != finder.places_of(words):
                why = "A pending suggestion or a list item's mark changes how often these words count. Give words that stand there only once."
                found.append((words, why))
    return found


def _write_alike(lines: Iterable[str]) -> list[str]:
    """The lines with what is only typed or stored in another way made alike, so that it doesn't count as words: the space beside the | of a table's row, and
    the number of a list item, which Google counts itself."""
    return [" | ".join(("", *_row_cells(line), "")) if _is_row(line) else _TYPED_NUMBER_RE.sub("1. ", line.replace(_NUMBER, "1. ")) for line in lines]


def apply_draft(client: GoogleDocsClient, draft: Path, *, mode: ChangeMode = "auto", dry_run: bool = False, from_home_file: bool = False) -> dict[str, Any]:
    """Make the changes that were made in a draft, all of them or none, and keep what others have changed in the doc since it was saved.

    The changes are found against one read of the doc, and the write is tied to it. If the doc changes in between, all of it is done again.
    """
    base_file, _, comments_file = _paths(draft)
    if not base_file.exists():
        raise FileNotFoundError(f"{base_file} isn't there, so the draft can't be compared with the doc. Save a new one with doc_draft_save.")
    base = json.loads(base_file.read_text(encoding="utf-8"))
    refuse_if_home_is_file(base["document_id"], from_home_file=from_home_file)
    comments = _load_comments(comments_file)
    this_doc = base["document_id"] + (f" --tab {base['tab_id']}" if base["tab_id"] else "")
    save_again = f"nn-gdocs --account {client.account} doc_draft_save {this_doc} --dir NEW-FOLDER"
    if base.get("applied"):
        raise ValueError(
            f"{draft} was sent already. If that run ended without a clear answer, its changes may or may not be in the doc: nn-gdocs --account {client.account} "
            f"read {this_doc} --pending_suggestions mark shows them, also as suggestions, which a draft leaves out. For more changes, or those that are missing, save a new draft: {save_again}"
        )
    before = base["text"].removesuffix("\n").split("\n")
    after = draft.read_bytes().decode("utf-8").replace("\r\n", "\n").removesuffix("\n").split("\n")
    if not _keeps_marks_as_typed(base):  # there, an empty line is a part of the file's text
        after = _without_added_blank_lines(before, after)
    items = [before[n] for n in base.get("numbered", ())]
    before, after = _numbers_as_marks(before, frozenset(base.get("numbered", ())), after)
    doc_id, tab, tab_id_only = base["document_id"], base["tab_id"], base["tab_id_only"]
    busy = RevisionConflictError(
        f"Someone changed doc {doc_id} during each of the {_ATTEMPTS} tries, so nothing was written. Run the same command again in a few minutes."
    )
    for attempt in range(1, _ATTEMPTS + 1):
        raw = client.get_raw_doc(doc_id, include_comments=True)
        apply = functools.partial(
            apply_doc_change_list,
            client,
            default_doc=doc_id,
            mode=mode,
            tab_id=tab,
            expected_revision_id=str(raw.get("revisionId") or ""),
            from_home_file=from_home_file,
        )
        names = doc_name_linker(client, doc_id=doc_id, doc_title=str(raw.get("title") or ""))
        nothing = {"changed": False, "dry_run": dry_run, "document_id": doc_id, "url": doc_url(doc_id), "changes": [], "not_made": [], "conflicts": []}
        nothing |= {"how_to_change": how_to_change(raw, tab, tab_id_only), "cold_read": cold_read_line(raw)}
        lines = draft_lines(raw, tab_id=tab, tab_id_only=tab_id_only, is_short_link=names.is_short_link)
        merged, to, clashes = merge_lines(before, [_ComparedLine(line.text, line.shown) for line in lines], after)
        if clashes:
            conflicts = [dict(zip(("was", "is_now", "yours"), (line.replace(_NUMBER, "") for line in versions), strict=True)) for versions in clashes]
            reasons = [
                f"conflict: someone changed {c['was']!r} to {c['is_now']!r} after the draft was saved, and you to {c['yours']!r}"
                if c["is_now"] != c["yours"]
                else f"conflict: someone made your change to {c['was']!r} too, after the draft was saved, and its words may now stand elsewhere in the doc"
                for c in conflicts
            ]
            reasons.append(
                f"Nothing was written. Save a new draft ({save_again}), and make your changes again in it. This draft stays as it is, so copy from it."
            )
            return {**nothing, "output_state": "refused", "conflicts": conflicts, "reasons": reasons, "warnings": names.warnings}
        is_edit = resolve_write_mode(raw, mode, tab, tab_id_only)[0] == "EDIT"
        finder = _ChangeFinder(raw, lines, names=names, is_edit=is_edit, edits_header=mode == "auto", tab_id=tab, tab_id_only=tab_id_only)
        found = finder.find(merged, to)
        is_changed = before != [line.text for line in lines]
        is_renumbered = items != [line.shown for line in lines if line.number]
        for line, reason in _comments_that_cannot_be_posted(comments, raw, lines, finder, is_changed=is_changed, is_renumbered=is_renumbered):
            found.refuse(line, reason)
        warnings = [
            *names.warnings,
            *(
                f"{line if len(line) <= 200 else line[:200] + '…'!r} gets its number as typed text, not as a numbered list: a draft can't make a line that the doc already has a numbered item."
                + (
                    ""
                    if _keeps_marks_as_typed(base)
                    else " For a real one it takes two drafts: delete the line in the first and, once the doc no longer has it (a suggested deletion must be accepted first), "
                    "add it in a new draft, as 1. or right above or below an item of a numbered list. Its comments go with the old line."
                )
                for line in found.typed_numbers
            ),
            *(
                f"The open comment on {quote!r} isn't attached to any words after this, because the draft changes them all."
                for quote in finder.comments_without_words()
            ),
        ]
        changes = [*found.changes, *comments]
        words = words_changed_between(*(_write_alike(version) for version in ([line.text for line in lines], merged)))
        if changes and not raw.get("revisionId"):
            options = (f" --mode {mode}" if mode != "auto" else "") + (" --dry-run" if dry_run else "")
            again = f"nn-gdocs --account NAME doc_draft_apply {shlex.quote(str(draft))}{options}"
            raise ValueError(
                f"Google gives the account {client.account} no revision ID of doc {doc_id}, as for an account that may not edit the doc, so nothing was written. "
                f"Run it again with an account that may edit it in place of NAME: {again}. That must be your own agent account (agy, claude or codex), never the user's. "
                "If your own account may not edit the doc, tell whoever gave you the task."
            )
        if changes:
            try:
                planned = apply(changes, dry_run=True, word_change=words)
            except RevisionConflictError:
                if attempt == _ATTEMPTS:
                    raise busy from None
                continue
            for change in planned["changes"]:
                if "reason" in change:
                    sent = changes[change["index"]]
                    if sent["op"] == "comment" and "overlaps change" in change["reason"]:
                        change["reason"] = "The draft changes these words too. Comment on words that it leaves as they are."
                    found.refuse(str(" | ".join(sent["cells"]) if "cells" in sent else sent.get("text") or sent.get("find")).strip("\n"), change["reason"])
        if found.not_made:
            reasons = [f"can't be made: {item['line']!r}: {item['reason']}" for item in found.not_made]
            reasons.append(
                f"Nothing was written. Correct these in {draft} (or in {comments_file.name}, for a comment or reply), and run the same command again."
            )
            return {**nothing, "output_state": "refused", "not_made": found.not_made, "reasons": reasons, "warnings": names.warnings}
        if not changes:
            return {**nothing, "output_state": "applied", "reasons": [], "warnings": names.warnings}
        if dry_run:
            return {**planned, "not_made": [], "conflicts": [], "warnings": list(dict.fromkeys([*planned["warnings"], *warnings]))}
        try:
            result = apply(changes, dry_run=False, word_change=words)
            break
        except RevisionConflictError:
            if attempt == _ATTEMPTS:
                raise busy from None
        except WriteUnconfirmedError:
            base_file.write_text(json.dumps({**base, "applied": True}), encoding="utf-8")
            raise
    if result["changed"]:
        base_file.write_text(json.dumps({**base, "applied": True}), encoding="utf-8")
    reasons = [r for r in result["reasons"] if r != AFTER_REFUSALS]
    if reasons:  # the header edits of a #suggest doc have a write of their own, which can fail after the first
        reasons.append(f"The rest is done. For what is left, save a new draft: {save_again}")
    return {**result, "not_made": [], "conflicts": [], "reasons": reasons, "warnings": list(dict.fromkeys([*result["warnings"], *warnings]))}


def _draft_file(value: str) -> Path:
    if not value.endswith(".md"):
        raise argparse.ArgumentTypeError(f"{value!r} doesn't end in .md, so it can't be the draft's file; for the folder of the files, give --dir")
    return Path(value)


def add_draft_commands(sub: CommandList) -> None:
    ds = sub.add_parser(
        "doc_draft_save",
        help="Save a doc's text as a Markdown file to edit; doc_draft_apply then makes your changes in the doc.",
        description=(
            "Write a doc's text to TITLE.md in DIR, for you to edit with any file tool, and its open comments and suggestions to TITLE.threads.json. "
            "The text leaves pending suggestions out. Then run doc_draft_apply. Exit 0 if saved, 1 if the doc isn't found or the file is already there, 2 on error."
        ),
    )
    ds.add_argument("doc", help=DOC_HELP)
    ds_place = ds.add_mutually_exclusive_group(required=True)
    ds_place.add_argument("--dir", type=Path, help="Folder for the files, outside any Git checkout; made if it isn't there.")
    ds_place.add_argument(
        "--file",
        type=_draft_file,
        metavar="PATH.md",
        help="The draft's file, in place of --dir and TITLE.md; its folder is made too. The other files are then PATH.threads.json and so on.",
    )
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
            "Empty lines that you add are left out, except in a typed ``` code block, in a doc that has at least one for every three lines with text, and in a doc whose title ends in __prompt, __instructions or __messages. "
            "If a file of the draft's name with .comments.json for .md (TITLE.comments.json) is beside the draft, its comments and replies are posted too. Exit 0 if everything was done, 1 if nothing was or the doc kept changing, 2 on error. "
            "On a #suggest doc, changes to the header are written after the suggestions; if only those fail, the state is partly_applied (exit 1) or error (exit 2), and reasons says what to do."
        ),
    )
    da.add_argument("draft", type=Path, help="The TITLE.md or PATH.md that doc_draft_save wrote.")
    da.add_argument("--mode", choices=("auto", "edit", "suggest"), default="auto", help="As in doc_change_list_apply.")
    da.add_argument("--dry-run", action="store_true", help="Say what would be done, and write nothing.")
    da.add_argument(
        "--from_home_file",
        action="store_true",
        help="Only for docs_manager's program that writes a Google Doc from the file that is its page's home: changes such a doc, and refuses any other.",
    )
    ds.set_defaults(run=_run_draft_save)
    da.set_defaults(run=_run_draft_apply)


def _run_draft_save(client: GoogleDocsClient, args: argparse.Namespace, _parser: argparse.ArgumentParser) -> int:
    folder, file_name = (args.file.parent, args.file.name) if args.file else (args.dir, None)
    _print_json(save_draft(client, args.doc, folder=folder, file_name=file_name, tab_id=args.tab, with_text=args.with_text))
    return 0


def _run_draft_apply(client: GoogleDocsClient, args: argparse.Namespace, _parser: argparse.ArgumentParser) -> int:
    out = apply_draft(client, args.draft, mode=args.mode, dry_run=args.dry_run, from_home_file=args.from_home_file)
    _print_json(out)
    if out["output_state"] != "applied":
        print(f"{_TOOL_NAME}: {out['output_state']}: {_one_line('; '.join(out['reasons'] or out['warnings']))}", file=sys.stderr)
    return {"applied": 0, "error": 2}.get(out["output_state"], 1)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
