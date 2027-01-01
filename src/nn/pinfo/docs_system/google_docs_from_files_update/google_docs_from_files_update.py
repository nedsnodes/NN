"""Bring the Google Docs of the pages whose home is a file up to date with their files in ~/NN-pages and ~/NN-closed-pages.

docs_system__contract, section 15, has the rules, and docs_system__HLD, section 4b, the reasons. A timer runs it every 2 minutes on ned-box.
It asks Google only about a page whose file or doc has changed since the last time, and never overwrites what somebody typed in the doc.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, run_and_print_tool_output
from nn.common.file_lock__common import hold_lock
from nn.common.json_file__common import read_JSON_file, write_state_file
from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep import normalize_agent_name
from nn.pinfo.docs_system.docs_export.docs_export import write_owner_line
from nn.pinfo.docs_system.google_docs_from_files_update.draft_text import (
    LinesDiffer,
    bring_changes_into_draft,
    build_digest,
    check_that_lines_match,
    is_same_but_for_title_brackets,
    is_same_text,
    leave_out_line,
    list_deleted_rows,
    list_plain_lines,
)
from nn.pinfo.docs_system.moved_pages_update.moved_pages_list__common import FROZEN, MovedPages, find_moved_pages_list, read_moved_pages
from nn.pinfo.docs_system.page_change.page_change import save
from nn.pinfo.docs_system.pages_folder_update.home_files__common import (
    LOCK_WAIT_S,
    PAGES_WITH_FILE_AS_HOME,
    RunGit,
    hold_folder_lock,
    list_changed_files,
    read_pages_with_file_as_home,
)
from nn.pinfo.docs_system.pages_folder_update.page_text import build_home_notice, build_page_text, is_home_file, list_linked_docs, remove_copy_notice
from nn.pinfo.docs_system.pages_folder_update.pages_folder_update import RunGdocs, find_closed_kind, find_page_path
from nn.pinfo.docs_system.pages_folder_update.pages_folder_update__cli import find_live_recipient, run_git, send_to_named_agent
from nn.pinfo.docs_system.pages_folder_update.user_typing import list_passages
from nn.pinfo.session_end_page_corrections.corrections__common import may_read_test_plans

TOOL_NAME = "google_docs_from_files_update"
TOLD_OF_PROBLEMS = "docs_manager"
EXIT_CODES = {"up_to_date": 0, "incomplete": 1}
MAX_SHOWN_CHARACTERS = 6000
FAILING_FOR = timedelta(hours=1)  # Google's quota comes back within minutes
WHAT_TO_DO_WITH_A_NEW_PAGE = (
    "So the page can't move to its file. Take it out of pages_with_file_as_home.json, because nobody can change it until then. If you can put this right in the doc, "
    "do that, and put the page back into the list"
)
# Out of the list, the other doc's text would be written over the file.
WHAT_TO_DO_WITH_ANOTHER_DOC = "But this page's home has been its file since it moved, so the file is right: keep the page in the list, make a new Google Doc from the file without its first line, and put its ID there"
STATE_LOCK_WAIT_S = 600.0  # page_change starts this program too, and while Google is slow, the run before can take minutes
QUIET_TIME = timedelta(minutes=10)  # so long without a change in the doc, and whoever typed there has finished

SendMessage = Callable[[str, str, bool], None]  # to, text, whether it can wait; raises RuntimeError


def send_as_this_program(recipient: str, text: str, can_wait: bool) -> None:
    send_to_named_agent(recipient, text, can_wait, TOOL_NAME)


def run_gdocs_as_claude(arguments: list[str]) -> dict[str, Any]:
    return run_nn_gdocs(arguments, account="claude")


class NotUpToDate(Exception):
    """The page's doc stays as it is; the message says why."""

    def __init__(self, reason: str, *, recipient: str = TOLD_OF_PROBLEMS, message: str = "", can_be_told: bool = True) -> None:
        super().__init__(reason)
        self.can_be_told = can_be_told
        self.recipient = recipient
        self.message = message or reason


@dataclass
class KnownPage:
    """What the program remembers of a page."""

    doc_id: str = ""  # of the Google Doc that the rest is about: a page can get another one
    commit: str = ""  # the file's commit that the doc had at the last update
    doc_changed_at: str = ""  # Drive's time of the doc's newest change, when the doc was last found to be up to date
    linked_docs: list[str] = field(default_factory=list)  # IDs of the docs that the doc linked to at that time
    linked_titles: str = ""  # digest of their titles then: a new title of one changes this page's text too
    our_texts: list[str] = field(default_factory=list)  # digests of the doc's texts that this program wrote, the last one and any that a stop can have left
    unlike_file: str = ""  # digest of a text of the doc that still differed from the file right after a write; docs_manager looks at it
    is_write_open: bool = False  # whether a write was begun whose end the program doesn't know, because it was stopped or got no answer
    typed_text: str = ""  # digest of the text that somebody typed and that waits for the owner
    typed_text_seen_at: str = ""  # when the program first saw it
    told: str = ""  # digest of the last message, so that a problem is told once
    failing_since: str = ""  # since when nn-gdocs has failed for the page, without a success in between

    def remember_texts(self, *digests: str) -> None:
        self.our_texts = list(dict.fromkeys([*self.our_texts, *digests]))


@dataclass(frozen=True)
class SavedDoc:
    """A Google Doc as it was read: a draft, which can be written back, and its text in the form of the files."""

    draft_path: Path
    draft: str
    text: str
    open_suggestions: int
    version: str


class GoogleDocsFromFiles:
    def __init__(
        self,
        pages_folder: Path,
        closed_folder: Path,
        *,
        run_gdocs: RunGdocs,
        run_git: RunGit,
        find_recipient: Callable[[str], str],
        titles: Mapping[str, str],
        now: Callable[[], datetime],
        lock_wait_s: float,
        moved_pages_list: Path | None = None,
    ) -> None:
        self._moved_pages_list = moved_pages_list
        self._pages_folder, self._closed_folder = pages_folder, closed_folder
        self._run_gdocs, self._run_git, self._find_recipient, self._now, self._lock_wait_s = run_gdocs, run_git, find_recipient, now, lock_wait_s
        self._titles = titles
        self._linked_docs: list[str] = []  # of the doc whose text was read last
        self.has_replaced_typed_text = False

    def update(self, title: str, doc_id: str, known: KnownPage, drive_page: dict[str, Any], keep: Callable[[], None], replaced_text: str) -> bool:
        """Returns whether the doc or the file was changed. Raises NotUpToDate. keep: write the state file.

        drive_page: what pages_folder_update knows of the doc. replaced_text: the digest of a text whose changes the owner has carried into the file."""
        path = find_page_path(title, self._pages_folder, self._closed_folder)
        folder = self._pages_folder if path.is_relative_to(self._pages_folder) else self._closed_folder
        name = str(path.relative_to(folder))
        doc_changed_at = drive_page.get("changed_at") or ""
        moved_text = ""
        if not known.commit:
            old_commit = self._read_last_commit(folder, name)
            try:
                moved_text = self._read_text_to_move(title, doc_id, self._read_page(folder, name, old_commit))
            except NotUpToDate as problem:
                has_moved_before = is_home_file(self._read_committed(folder, name))
                raise NotUpToDate(f"{problem}. {WHAT_TO_DO_WITH_ANOTHER_DOC if has_moved_before else WHAT_TO_DO_WITH_A_NEW_PAGE}") from problem
        has_new_header, commit, page = self._write_header(path, folder, name, title, drive_page.get("owner") or "")
        if moved_text:
            known.our_texts = [build_digest(moved_text)]
            if is_same_text(moved_text, page):
                known.commit, known.doc_changed_at = commit, doc_changed_at
                self._remember_links(known)
                return True
            known.commit = old_commit  # page_change was faster, as it can be when the page only gets another doc, so go on as with any change
        links_are_same = known.linked_titles == self._build_titles_digest(known.linked_docs)
        if not replaced_text and links_are_same and (known.commit, known.doc_changed_at) == (commit, doc_changed_at):
            return has_new_header
        with tempfile.TemporaryDirectory(prefix=TOOL_NAME) as drafts:  # only this user can read it, as a test plan needs
            doc = self._read_doc(title, doc_id, Path(drafts) / "before")
            digest, text, was_written = build_digest(doc.text), doc.text, False
            is_replaced_text = digest == replaced_text
            if not is_same_text(doc.text, page):
                old_page = self._read_page(folder, name, known.commit)
                if digest not in [*known.our_texts, replaced_text] and not is_same_but_for_title_brackets(doc.text, old_page):
                    if digest == known.unlike_file or known.is_write_open:
                        known.is_write_open, known.unlike_file = False, digest
                        raise self._describe_unlike(title, doc_id, digest)
                    is_quiet = self._is_typing_over(known, digest, doc_changed_at)
                    raise self._describe_typing(title, doc_id, drive_page.get("owner") or "", old_page, doc.text, is_quiet=is_quiet)
                if (
                    commit != known.commit or is_replaced_text
                ):  # else the doc only has a line in another form than the file, and somebody commented, for example
                    written, was_written = self._write_doc(title, doc_id, doc, page, known, keep), True
                    text = self._read_text(title, doc_id)
                    if not is_same_text(text, page) and self._read_version(doc_id) != written:
                        # Somebody changed the doc during the write. Only a look can tell whether that was typing, so nothing more is written.
                        known.our_texts, known.unlike_file, known.is_write_open = [], build_digest(text), False
                        raise self._describe_unlike(title, doc_id, known.unlike_file)
        self.has_replaced_typed_text |= is_replaced_text
        known.commit, known.doc_changed_at, known.our_texts, known.unlike_file = commit, doc_changed_at, [build_digest(text)], ""
        known.is_write_open, known.typed_text = False, ""
        self._remember_links(known)
        return has_new_header or was_written

    def _remember_links(self, known: KnownPage) -> None:
        known.linked_docs = self._linked_docs
        known.linked_titles = self._build_titles_digest(known.linked_docs)

    def _build_titles_digest(self, linked_docs: list[str]) -> str:
        return hashlib.sha256(json.dumps([self._titles.get(doc_id) for doc_id in linked_docs]).encode()).hexdigest()

    def _is_typing_over(self, known: KnownPage, digest: str, doc_changed_at: str) -> bool:
        """Whether the doc's text has been the same for 10 minutes, by Google's report or by what the program saw itself: Google reports a change up to
        3 minutes late, and none if only a linked page got a new title."""
        if known.typed_text != digest:
            known.typed_text, known.typed_text_seen_at = digest, self._now().isoformat()
        since = [known.typed_text_seen_at, *([doc_changed_at] if doc_changed_at and doc_changed_at != known.doc_changed_at else [])]
        return any(self._now() - datetime.fromisoformat(time) >= QUIET_TIME for time in since)

    def _read_last_commit(self, folder: Path, name: str) -> str:
        return self._run_git(["log", "-1", "--format=%H", "--", name], folder).strip()

    def _read_page(self, folder: Path, name: str, commit: str) -> str:
        return remove_copy_notice(self._run_git(["show", f"{commit}:{name}"], folder))

    def _read_committed(self, folder: Path, name: str) -> str:
        return self._run_git(["show", f"HEAD:{name}"], folder)

    def _read_text_to_move(self, title: str, doc_id: str, page: str) -> str:
        """The doc's text, which must be the file's."""
        with tempfile.TemporaryDirectory(prefix=TOOL_NAME) as drafts:
            doc = self._read_doc(title, doc_id, Path(drafts))
        if doc.open_suggestions:  # the file has them as if accepted, and the doc's text as if rejected
            raise NotUpToDate(f"the Google Doc {doc_id} has {doc.open_suggestions} open suggestions, which the file has as if they were accepted")
        if not is_same_text(doc.text, page):
            raise NotUpToDate(f"{title} hasn't moved, because its Google Doc {doc_id} and its file differ, bold, code marks and empty lines aside")
        try:
            check_that_lines_match(doc.draft, doc.text)
        except LinesDiffer as error:
            raise NotUpToDate(
                f"{title} can't move, because its Google Doc {doc_id} could never be brought up to date: {error}, as with a picture or a soft line break"
            ) from error
        return doc.text

    def _write_header(self, path: Path, folder: Path, name: str, title: str, owner: str) -> tuple[bool, str, str]:
        """The first line, which says how the page is changed, and the owner, whom Drive holds. Whether they changed, the page's last commit, and its text then."""
        kind = find_closed_kind(title)
        with hold_folder_lock(folder, self._lock_wait_s):  # until the commit is known, else page_change could make another in between
            old = self._read_committed(folder, name)
            body = remove_copy_notice(old)
            if title in self._read_moved_pages().pages:  # only moved_pages_update and page_home_move write this file
                return False, self._read_last_commit(folder, name), body
            new = f"{build_home_notice(title, kind.readers if kind else '')}\n\n{write_owner_line(body, owner) if owner else body}"
            if new == old:
                return False, self._read_last_commit(folder, name), body
            if list_changed_files(folder, self._run_git, name):
                raise NotUpToDate(f"{title}: its file differs from its last commit; pages_folder_update puts it back within seconds")
            return True, save(path, folder, title, new, TOOL_NAME, self._run_git), remove_copy_notice(new)

    def _read_moved_pages(self) -> MovedPages:
        return read_moved_pages(self._moved_pages_list) if self._moved_pages_list else MovedPages()

    def _read_doc(self, title: str, doc_id: str, folder: Path) -> SavedDoc:
        """The version comes first: if a write is based on it, nobody changed the doc in between, so the draft and the text are of this version too."""
        version = self._read_version(doc_id)
        saved = self._run_gdocs(["doc_draft_save", doc_id, "--dir", str(folder)])
        text = self._read_text(title, doc_id)
        path = Path(saved["draft"])
        return SavedDoc(path, path.read_text(encoding="utf-8"), text, saved["open_suggestions"], version)

    def _read_text(self, title: str, doc_id: str) -> str:
        exported = self._run_gdocs(["export", doc_id, "--pending-suggestions", "exclude"])
        if exported.get("skipped_tabs"):
            raise NotUpToDate(f"the Google Doc {doc_id} of {title} has more than one tab, and this program writes only the first")
        self._linked_docs = list_linked_docs(exported["markdown"])
        return remove_copy_notice(build_page_text(exported["markdown"], title, None, self._titles))

    def _read_version(self, doc_id: str) -> str:
        """Google's name for the doc's present version. Any change gives another one, also a comment."""
        return self._run_gdocs(["read", doc_id, "--outline-only"])["revision_id"]

    def _write_doc(self, title: str, doc_id: str, doc: SavedDoc, page: str, known: KnownPage, keep: Callable[[], None]) -> str | None:
        """What _apply_draft returns."""
        known.remember_texts(build_digest(doc.text), build_digest(page))
        try:
            return self._apply_draft(doc, page, known, keep)
        except NnGdocsError as error:
            if not (error.output or {}).get("not_made"):  # Google failed, or somebody changed the doc in just that moment: the next run tries again
                raise
            rows = list_deleted_rows(doc.draft, doc.text, page)
            if not rows:
                raise self._describe_not_made(title, doc_id, error) from error
            self._delete_rows(doc_id, doc, rows, known, keep)
            new_doc = self._read_doc(title, doc_id, doc.draft_path.parent / "without_rows")
            if build_digest(new_doc.text) not in known.our_texts:  # somebody typed meanwhile, and the new draft would overwrite that
                known.unlike_file = build_digest(new_doc.text)
                raise self._describe_unlike(title, doc_id, known.unlike_file) from error
            try:
                return self._apply_draft(new_doc, page, known, keep)
            except NnGdocsError as error_without_rows:
                if not (error_without_rows.output or {}).get("not_made"):
                    raise
                raise self._describe_not_made(title, doc_id, error_without_rows) from error_without_rows

    def _apply_draft(self, doc: SavedDoc, page: str, known: KnownPage, keep: Callable[[], None]) -> str | None:
        """The version that it wrote, or None if somebody changed the doc since it was read: nn-gdocs keeps such a change and writes the rest."""
        try:
            new_draft = bring_changes_into_draft(doc.draft, doc.text, page)
        except LinesDiffer as error:
            raise NotUpToDate(f"the Google Doc behind {doc.draft_path.name} couldn't be brought up to date from its file: {error}") from error
        doc.draft_path.write_text(new_draft, encoding="utf-8")
        known.is_write_open = True
        keep()  # before the write, else after a stop the doc's new text would count as typed by somebody
        try:
            applied = self._run_gdocs(["doc_draft_apply", str(doc.draft_path), "--from_home_file"])
        except NnGdocsError as error:
            # With exit 1 and changed false, nn-gdocs refused, and wrote nothing. With changed true, the write landed, but reading it back failed.
            known.is_write_open = error.exit_code != 1 or (error.output or {}).get("changed") is not False
            raise
        if not applied["changed"]:  # then it names no version
            return doc.version
        return applied["revision_id"] if applied["read_revision_id"] == doc.version else None

    def _delete_rows(self, doc_id: str, doc: SavedDoc, rows: list[tuple[int, list[str]]], known: KnownPage, keep: Callable[[], None]) -> None:
        """A draft can't delete the row of a table. One by one, so that after a stop the state file knows the doc's text, and the last first, so that the
        numbers of the others stay."""
        changes, text = doc.draft_path.with_name("row.json"), doc.text
        for left, (number, cells) in zip(range(len(rows) - 1, -1, -1), reversed(rows), strict=True):
            without_row = leave_out_line(text, number)
            known.remember_texts(build_digest(without_row))
            keep()
            changes.write_text(json.dumps([{"op": "table_row_delete", "cells": cells}]), encoding="utf-8")
            try:
                self._run_gdocs(["doc_change_list_apply", doc_id, "--changes", str(changes), "--from_home_file"])
            except NnGdocsError as error:
                is_unverified = any(change.get("status") == "unverified" for change in (error.output or {}).get("changes") or [])
                if error.exit_code != 1 or (is_unverified and left):  # the next run looks whether the row went
                    raise
                continue  # it is typed text, which the draft can delete, or it can't be deleted, and then the draft says so
            text = without_row

    def _describe_not_made(self, title: str, doc_id: str, error: NnGdocsError) -> NotUpToDate:
        why = json.dumps((error.output or {}).get("not_made"), ensure_ascii=False)
        if find_closed_kind(title):  # nn-gdocs quotes the page, and docs_manager may not read this one
            why = "nn-gdocs refused some lines, which this message may not show. Ask the test_manager who owns the page"
        return NotUpToDate(f"the Google Doc {doc_id} of {title} couldn't be brought up to date from its file: {why}")

    def _describe_unlike(self, title: str, doc_id: str, digest: str) -> NotUpToDate:
        moved = self._read_moved_pages()
        place = (
            f"to the page's home, the page server, with {moved.describe_change(title)}, wait until the file has it,"
            if title in moved.pages
            else "into the file,"
        )
        return NotUpToDate(
            f"the text of the Google Doc {doc_id} of {title} isn't the file's, and the program can't tell whose it is: somebody changed the doc in the seconds in which it was "
            f"brought up to date, perhaps only with a comment, or the program was stopped or got no answer while it wrote. Compare the two, carry what somebody typed {place} and then run this on ned-box: "
            f"uv run --project ~/NN python -m nn.pinfo.docs_system.{TOOL_NAME} --replace_typed_text {digest}"
        )

    def _describe_typing(self, title: str, doc_id: str, owner: str, old_page: str, doc_text: str, *, is_quiet: bool) -> NotUpToDate:
        recipient = self._find_recipient(normalize_agent_name(owner))
        moved = self._read_moved_pages()
        home, how, answer = "its file", "page_change", "answer in the doc, in a comment"
        if title in moved.pages:  # nn-gdocs refuses a new comment in its doc
            home, how, answer = "the page server", moved.describe_change(title), "have nn-leader tell them what you did"
        digest = build_digest(doc_text)
        reason = (
            f"somebody typed in the Google Doc of {title}, whose home is {home}, so the doc isn't updated until {recipient} has carried that there. "
            f"{recipient} gets a message about it once nobody has typed there for 10 minutes, so there is nothing for anybody else to do"
        )
        if title.endswith("__test_plan") and not may_read_test_plans(recipient):
            what_changed = "You may not read this page, so ask test_systems_manager to do it."
        else:
            passages = list_passages("\n".join(list_plain_lines(old_page)), "\n".join(list_plain_lines(doc_text)))
            what_changed = "\n\n".join(passages)
            if len(what_changed) > MAX_SHOWN_CHARACTERS:
                what_changed = f"{what_changed[:MAX_SHOWN_CHARACTERS]}\n(Cut here: compare the doc with the file for the rest.)"
        message = (
            f"Somebody typed in the Google Doc [{title}](https://docs.google.com/document/d/{doc_id}/edit), but the home of this page is {home}. Please make the same changes there, "
            f"with {how}, and do what they ask for. It can also be that a page which this one links has a new title: then only that link has changed. If it was the user, {answer}. Until then the doc gets no changes from there.\n\n{what_changed}\n\n"
            f"When the file has them, run this on ned-box, which writes the file's text over what was typed:\n"
            f"uv run --project ~/NN python -m nn.pinfo.docs_system.{TOOL_NAME} --replace_typed_text {digest}"
        )
        return NotUpToDate(reason, recipient=recipient, message=message, can_be_told=is_quiet)


def describe_failure(title: str, error: NnGdocsError | subprocess.CalledProcessError) -> str:
    if isinstance(error, subprocess.CalledProcessError):
        return f"its file is missing, or Git failed: {error.stderr or error}"
    if find_closed_kind(title) and error.output:  # its reasons can quote the page, and this goes into the system's journal, which every agent can read
        return f"nn-gdocs failed with exit {error.exit_code}; its reasons can quote the page, so they aren't shown"
    return str(error)


def tell_once(problem: NotUpToDate, known: KnownPage, send_message: SendMessage) -> list[str]:
    """Why nobody could be told, if so: then the next run tries again."""
    told = hashlib.sha256(problem.message.encode()).hexdigest()  # not the text, which can be from a test plan
    if not problem.can_be_told or known.told == told:
        return []
    try:
        send_message(problem.recipient, f"{TOOL_NAME}: {problem.message}", False)
    except RuntimeError as error:
        return [f"{problem.recipient} couldn't be told: {error}"]
    known.told = told
    return []


def build_parser() -> argparse.ArgumentParser:
    home = Path.home()
    parser = ToolArgumentParser(
        prog=TOOL_NAME,
        tool_name=TOOL_NAME,
        description="Bring the Google Docs of the pages whose home is a file up to date with their files. Exit 0 if all are, 1 if a doc couldn't be, and its owner or docs_manager was told, "
        "2 if the command couldn't do its work.",
    )
    parser.add_argument(
        "--replace_typed_text",
        metavar="ID",
        default="",
        help="Write the file's text over what somebody typed in the doc, once it is in the file. The message on the typed text gives the ID.",
    )
    parser.add_argument("--pages_folder", type=Path, default=home / "NN-pages", help="Default: %(default)s.")
    parser.add_argument("--closed_folder", type=Path, default=home / "NN-closed-pages", help="Default: %(default)s.")
    parser.add_argument("--pages_with_file_as_home", type=Path, default=PAGES_WITH_FILE_AS_HOME, help="The list of these pages (default: %(default)s).")
    parser.add_argument(
        "--moved_pages_list",
        type=Path,
        default=find_moved_pages_list(),
        help="The list of the pages whose home is the page server by now (default: %(default)s).",
    )
    parser.add_argument(
        "--pages_state",
        type=Path,
        default=home / ".local/state/nn-agents/pages_folder_update/state.json",
        help="What pages_folder_update knows of the docs; it is only read (default: %(default)s).",
    )
    parser.add_argument(
        "--state", type=Path, default=home / f".local/state/nn-agents/{TOOL_NAME}/state.json", help="What this program remembers (default: %(default)s)."
    )
    return parser


def main(
    arguments: Sequence[str],
    run_gdocs: RunGdocs = run_gdocs_as_claude,
    run_git: RunGit = run_git,
    send_message: SendMessage = send_as_this_program,
    find_owner_recipient: Callable[[str], str] = find_live_recipient,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    lock_wait_s: float = LOCK_WAIT_S,
    state_lock_wait_s: float = STATE_LOCK_WAIT_S,
) -> int:
    args = build_parser().parse_args(arguments)

    def work() -> dict[str, Any]:
        output: dict[str, Any] = {"output_state": "up_to_date", "changed": False, "updated": [], "not_up_to_date": [], "reasons": []}
        with hold_lock(args.state.with_suffix(".lock"), state_lock_wait_s) as held:
            if not held:
                raise RuntimeError(f"another {TOOL_NAME} is running; wait until it has ended")
            homes = read_pages_with_file_as_home(args.pages_with_file_as_home)  # after the wait, in which the list can change
            if not homes:
                return output
            what_to_do = "tell docs_manager"
            state = read_JSON_file(args.state, dict, what_to_do) if args.state.exists() else {}
            pages = {title: KnownPage(**state.get(title, {})) for title in homes}
            drive_pages = read_JSON_file(args.pages_state, dict, "pages_folder_update writes it")["pages"]

            def keep() -> None:
                write_state_file(args.state, {title: asdict(page) for title, page in pages.items()})

            docs = GoogleDocsFromFiles(
                args.pages_folder,
                args.closed_folder,
                run_gdocs=run_gdocs,
                run_git=run_git,
                find_recipient=find_owner_recipient,
                titles={doc_id: page["title"] for doc_id, page in drive_pages.items()} | {doc_id: title for title, doc_id in homes.items()},
                now=now,
                lock_wait_s=lock_wait_s,
                moved_pages_list=args.moved_pages_list,
            )
            moved_pages = read_moved_pages(args.moved_pages_list).pages
            for title, doc_id in homes.items():
                known = pages[title]
                if title in moved_pages and moved_pages[title].google_doc == FROZEN:
                    continue
                if known.doc_id != doc_id:  # another doc is a move of its own: nothing that is known of the old one holds for it
                    known = pages[title] = KnownPage(doc_id=doc_id)
                try:
                    if title in moved_pages and moved_pages[title].doc_id != doc_id:
                        raise NotUpToDate(
                            f"{title} has the Google Doc {doc_id} in pages_with_file_as_home.json, but {moved_pages[title].doc_id} in {args.moved_pages_list}, so neither is written. Put the right ID into both"
                        )
                    if docs.update(title, doc_id, known, drive_pages.get(doc_id) or {}, keep, args.replace_typed_text):
                        output["updated"].append(title)
                    known.told = known.failing_since = ""
                except NotUpToDate as problem:
                    output["not_up_to_date"].append(title)
                    known.failing_since = ""
                    output["reasons"] += [str(problem), *tell_once(problem, known, send_message)]
                except (NnGdocsError, subprocess.CalledProcessError) as error:  # the next run tries again
                    output["not_up_to_date"].append(title)
                    output["reasons"].append(f"{title}: {describe_failure(title, error)}")
                    known.failing_since = known.failing_since or now().isoformat()
                    if now() - datetime.fromisoformat(known.failing_since) >= FAILING_FOR:
                        long_failure = NotUpToDate(
                            f"nn-gdocs or Git has failed for {title} since {known.failing_since}, so its Google Doc {doc_id} can be out of date. The timer goes on trying"
                        )
                        output["reasons"] += tell_once(long_failure, known, send_message)
                keep()
            if args.replace_typed_text and not docs.has_replaced_typed_text:
                output["reasons"].append(
                    f"it isn't certain that the typed text {args.replace_typed_text} was written over. If a reason above says that something failed, run the same command again in a few "
                    "minutes: nothing is written twice. If it says that the doc couldn't be brought up to date from its file, put that right first. Otherwise no Google Doc of these pages has that text any more"
                )
        if output["reasons"]:
            output["output_state"] = "incomplete"
        output["changed"] = bool(output["updated"])
        return output

    return run_and_print_tool_output(TOOL_NAME, work, EXIT_CODES, error_fields={"changed": False})


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run python -m nn.pinfo.docs_system.{TOOL_NAME}\n")
    sys.exit(2)
