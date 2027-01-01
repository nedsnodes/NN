"""Keep ~/NN-pages, a folder with the text of every NN page as TITLE.md, the same as the Google Docs.

docs_system__contract, section 13, has the rules, and docs_system__HLD, section 4, the reasons. One round asks Drive's change
feed what changed and writes those pages. At the start, every hour, when a doc is new or has a new title, and after a failed
question it compares the whole Drive folder instead, so that nothing missed stays missed. Git keeps every version.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, fields
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn import log_unusual_event
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.json_file__common import append_json_line
from nn.common.nn_gdocs_run__common import NnGdocsError
from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep import normalize_agent_name
from nn.pinfo.docs_system.moved_pages_update.moved_pages_list__common import MovedPagesListError, read_moved_pages
from nn.pinfo.docs_system.pages_folder_update.home_files__common import (
    LOCK_WAIT_S,
    PAGES_WITH_FILE_AS_HOME,
    PagesFolderBusy,
    RunGit,
    describe_put_back,
    hold_folder_lock,
    list_changed_files,
    put_back,
    read_pages_with_file_as_home,
)
from nn.pinfo.docs_system.pages_folder_update.page_text import build_page_text, list_linked_docs, remove_copy_notice
from nn.pinfo.docs_system.pages_folder_update.user_typing import (
    LEFT_OUT_TITLES,
    UserRewrite,
    VersionInDoubt,
    WatchedPage,
    build_review_message,
    build_typing_message,
    count_changed_words,
    is_quiet,
    list_passages,
)
from nn.pinfo.session_end_page_corrections.corrections__common import may_read_test_plans

TOOL_NAME = "pages_folder_update"
MESSAGES_RECIPIENT = "docs_manager"
TIME_BETWEEN_FULL_LOOKS = timedelta(hours=1)
TIME_BETWEEN_LOOKS_FOR_MOVES = timedelta(minutes=5)
TIME_BETWEEN_LOOKS_FOR_NEW_DOCS = timedelta(minutes=1)
RETRY_AFTER = timedelta(minutes=1)
REPORT_COMES_WITHIN = timedelta(minutes=10)  # Google reports a change after up to 3 minutes
TIME_BETWEEN_WATCHES = timedelta(seconds=10)  # each read counts for the quota of 60 a minute that all agents of the account share
MARK_IS_LATE_S = 2.0
CLOCKS_DIFFER_S = 2.0  # how much later than our own clock Google's can be
BEHIND_FOR = timedelta(minutes=15)
TIME_BETWEEN_MESSAGES = timedelta(hours=24)
RETRY_MESSAGE_AFTER = timedelta(hours=1)
WATCH_AFTER_TYPING = timedelta(minutes=30)  # so long after the user's last change, their page is read every 10 seconds, because Google reports late
EXPORTS_AT_ONCE = 2  # more would use up the quota that all agents of the account share
_GOOGLE_DOC_MIME_TYPE = "application/vnd.google-apps.document"
_TEST_DOC_PREFIXES = ("NN Test —", "trial_")
_LEFT_OUT_FOLDERS = ("archived", "temp")

RunGdocs = Callable[[list[str]], dict[str, Any]]  # raises NnGdocsError


@dataclass(frozen=True)
class ClosedKind:
    """Pages that some agents may not read, so a search in the folder of all pages must not show them."""

    title_ending: str
    subfolder: str
    readers: str


CLOSED_KINDS = (
    ClosedKind("__test_plan", "test_plans", "Only for test_managers and test_coders: the subsystem's manager and coder never read it."),
    ClosedKind("_risky_cases__list", "risky_cases", "A test_manager reads it only after working out its own cases."),
)


@dataclass
class Page:
    title: str
    changed_at: str  # Drive's time of the newest change that is known
    written_version: str = ""  # changed_at of the version in the file; empty until the first one is written
    written_title: str = ""  # the title of that file
    needs_rewrite: bool = False  # whether the file is out of date for another reason than a change of the doc's text: its title, owner, sharing or a link
    written_mark: int = 0  # the time of nn-gdocs' newest mark on this doc before the version in the file was read
    is_changed_by_user: bool = False  # whether the user made the newest change that is known
    owner: str | None = None
    last_review: str = ""  # when the whole page was last reviewed, as Drive has it
    linked_docs: list[str] = field(default_factory=list)  # IDs of the docs that the version in the file links to
    open_to_anyone: bool = True  # then its pending suggestions stay out, because someone outside NN could have made them


@dataclass
class UpdateState:
    page_token: str = ""
    full_look_at: str = ""  # empty: look at the whole folder in the next round
    pages: dict[str, Page] = field(default_factory=dict)  # by doc ID
    left_out: list[str] = field(default_factory=list)  # a reason for each doc whose file name another doc has
    watched_pages: dict[str, WatchedPage] = field(default_factory=dict)  # by doc ID
    versions_in_doubt: dict[str, list[VersionInDoubt]] = field(default_factory=dict)  # by doc ID, oldest first, until Google must have reported them
    user_rewrites: dict[str, UserRewrite] = field(default_factory=dict)  # by doc ID, until a review or the message that asks for one
    waiting_for_author: list[str] = field(default_factory=list)  # IDs of the docs whose change stays out until Google names who made it
    may_have_moved: bool = False  # whether Google named a doc without a new text since the last look
    newest_mark: int = 0  # the newest that a look at the whole folder has covered
    not_before: dict[str, str] = field(default_factory=dict)  # by doc ID, after a failed export
    export_errors: dict[str, str] = field(default_factory=dict)  # by doc ID, for those in not_before
    is_writing: bool = False  # true from a round's first write to its commit, so that what a stop leaves isn't taken for someone else's change
    behind_since: str = ""  # since when each round had a failure
    told_behind_at: str = ""


@dataclass
class Round:
    written: list[str] = field(default_factory=list)  # titles
    removed: list[str] = field(default_factory=list)
    restored: list[str] = field(default_factory=list)  # paths that someone else had changed
    reasons: list[str] = field(default_factory=list)
    new_failures: bool = False  # whether a question to Google or Git failed in this round
    knows_changes: bool = False  # whether Google said what changed


def load_update_state(path: Path) -> UpdateState:
    """An empty state, which makes the next round a full look, if there is no usable file: every page can be exported again."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        pages = {doc_id: Page(**page) for doc_id, page in saved["pages"].items()}
        watched = {doc_id: WatchedPage(**page) for doc_id, page in saved.get("watched_pages", {}).items()}
        in_doubt = {doc_id: [VersionInDoubt(**version) for version in versions] for doc_id, versions in saved.get("versions_in_doubt", {}).items()}
        rewrites = {doc_id: UserRewrite(**rewrite) for doc_id, rewrite in saved.get("user_rewrites", {}).items()}
        known = {one.name for one in fields(UpdateState)}  # a file of an earlier version of this program can have others
        known_fields = {k: v for k, v in saved.items() if k in known}
        return UpdateState(**{**known_fields, "pages": pages, "watched_pages": watched, "versions_in_doubt": in_doubt, "user_rewrites": rewrites})
    except FileNotFoundError:
        return UpdateState()
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        log_unusual_event("cdd0cfe345d3af9cc5f6e1063461cc22", "file_unusable", "The state file can't be used, so all pages are exported again", error)
        print(f"{TOOL_NAME}: {path} can't be used ({type(error).__name__}: {error}), so all pages are exported again.", file=sys.stderr, flush=True)
        return UpdateState()


def format_time(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def is_page(file: Mapping[str, Any]) -> bool:
    """Whether a file in the listed Drive folder gets a file here."""
    folder = (file.get("folder") or "").split("/")[0]
    return file["mimeType"] == _GOOGLE_DOC_MIME_TYPE and folder not in _LEFT_OUT_FOLDERS and not file["name"].startswith(_TEST_DOC_PREFIXES)


class PagesFolderUpdate:
    def __init__(
        self,
        pages_folder: Path,
        closed_folder: Path,
        state_path: Path,
        log_path: Path,
        *,
        run_gdocs: RunGdocs,
        run_git: RunGit,
        now: Callable[[], datetime],
        send_message: Callable[[str, str, bool], None],
        marks_folder: Path | None = None,
        user_permission_ids: frozenset[str] = frozenset(),
        find_recipient: Callable[[str], str] = lambda owner: owner,
        pause: Callable[[float], None] = lambda seconds: None,
        pages_with_file_as_home: Path = PAGES_WITH_FILE_AS_HOME,
        moved_pages_list: Path | None = None,
        lock_wait_s: float = LOCK_WAIT_S,
    ) -> None:
        self._lock_wait_s = lock_wait_s
        self._home_list, self._moved_pages_list = pages_with_file_as_home, moved_pages_list
        self._home_pages: dict[str, str] = {}  # by title, the ID of the Google Doc: pages whose home is their file, which only page_change changes
        self._pages_folder = pages_folder
        self._closed_folder = closed_folder
        self._state_path = state_path
        self._log_path = log_path
        self._run_gdocs = run_gdocs
        self._run_git = run_git
        self._now = now
        self._send_message = send_message
        self._marks_folder = marks_folder
        self._pause = pause
        self._read_at: dict[str, datetime] = {}  # by doc ID: the last export
        self._marks: dict[str, int] = {}  # by doc ID: when nn-gdocs last wrote to it on this machine
        self._user_permission_ids = user_permission_ids
        self._find_recipient = find_recipient
        self._state = load_update_state(state_path)
        self._saved_text = ""
        self._has_looked_at_whole_folder = False

    def save(self) -> None:
        text = json.dumps(asdict(self._state), indent=1, ensure_ascii=False) + "\n"
        if text != self._saved_text:
            write_file_atomically(self._state_path, text, 0o600)
            self._saved_text = text

    def run_round(self, *, asks_google: bool = True) -> Round:
        """Raises OSError if the folders can't be written; a failure of Google or Git is in the round's reasons."""
        done = Round()
        try:
            self._home_pages = self._read_home_pages()
            for folder in (self._pages_folder, self._closed_folder):
                self._prepare_folder(folder, done)
            self._state.is_writing = False  # what an unfinished round left is committed
            self._marks = self._read_marks()
            if asks_google or self._has_new_doc():
                self._note_changes()
            done.knows_changes = True
            due, old_files = self._find_due_pages(), self._find_old_files()
            if due or old_files:
                self._state.is_writing = True
                self.save()
                self._write_pages(due, done)
                # A page whose new title couldn't be exported yet keeps its old file.
                pages = self._state.pages.values()
                kept = {self.path_of(page.written_title) for page in pages if page.written_title and not self.path_of(page.title).is_file()}
                for path in old_files:  # Git keeps their text
                    if path not in kept:
                        path.unlink()
                        done.removed.append(path.stem)
                self._commit(done)
                self._state.is_writing = False
            done.reasons += [
                f"{self._state.pages[doc_id].title}: Google didn't say who changed it, so its file stays as it is until it does"
                for doc_id in self._state.waiting_for_author
                if doc_id in self._state.pages
            ]
            done.reasons += [
                f"{self._state.pages[doc_id].title}: {self._state.export_errors.get(doc_id, 'its last export failed')} (next try after {time})"
                for doc_id, time in self._state.not_before.items()
                if doc_id not in due
            ]
        except NnGdocsError as error:
            self._state.page_token = self._state.full_look_at = ""  # the token may be what is wrong, and a full look needs none
            done.reasons.append(str(error))
            done.new_failures = True
        except subprocess.CalledProcessError as error:  # such as a lock that another Git command holds for a moment
            done.reasons.append(f"{' '.join(error.cmd[-3:])} failed in Git: {' '.join((error.stderr or '').split())}")
            done.new_failures = True
        except (PagesFolderBusy, MovedPagesListError) as error:
            done.reasons.append(str(error))
            done.new_failures = True
        if done.knows_changes and self._state.page_token:  # empty after a question to Google that failed, also in rounds that ask nothing
            self._tell_typing()
            self._tell_finished_rewrites()
        if asks_google:
            self._note_if_behind(done)
        done.reasons += [
            f"{title}: its home, {self.path_of(title)}, is missing. docs_manager__runbook says how to bring it back"
            for title in self._home_pages
            if not self.path_of(title).is_file()
        ]
        done.reasons += self._state.left_out  # after it, because these wait for a new title and not for Google
        self.save()
        return done

    def _read_home_pages(self) -> dict[str, str]:
        """The pages whose file never gets text from Google: their home is the file or the page server. Raises MovedPagesListError."""
        moved = read_moved_pages(self._moved_pages_list).pages if self._moved_pages_list else {}
        return read_pages_with_file_as_home(self._home_list) | {title: page.doc_id for title, page in moved.items()}

    def path_of(self, title: str) -> Path:
        return find_page_path(title, self._pages_folder, self._closed_folder)

    def _list_home_paths(self) -> set[Path]:
        return {self.path_of(title) for title in self._home_pages}

    def _prepare_folder(self, folder: Path, done: Round) -> None:
        if not (folder / ".git").is_dir():
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            self._run_git(["init", "--quiet"], folder)
            self._run_git(["commit", "--quiet", "--allow-empty", "--message", "Start"], folder)
            (folder / ".git" / "info" / "exclude").write_text(".*\n", encoding="utf-8")  # such as the .DS_Store of a Mac that has the folder open
        with hold_folder_lock(folder, self._lock_wait_s):
            if self._state.is_writing:
                undone = self._commit_folder(folder, done)
            else:
                undone = self._put_back(folder, list_changed_files(folder, self._run_git), done)
        self._tell_put_back(folder, undone)

    def _put_back(self, folder: Path, names: list[str], done: Round) -> tuple[list[str], str]:
        """Only this program and page_change may write here. The caller holds the lock."""
        if not names:
            return [], ""
        commit = put_back(folder, names, self._run_git)
        done.restored += [str(folder / name) for name in names]
        return names, commit

    def _tell_put_back(self, folder: Path, undone: tuple[list[str], str]) -> None:
        names, commit = undone
        if names:
            self._send(can_wait=True, text=describe_put_back(folder, names, commit))

    def _read_marks(self) -> dict[str, int]:
        """nn-gdocs touches a file named for the doc after each write, about 160 seconds before Google reports the change."""
        if not self._marks_folder or not self._marks_folder.is_dir():
            return {}
        return {mark.name: mark.stat().st_mtime_ns for mark in self._marks_folder.iterdir()}

    def _check_report(self, doc_id: str, page: Page) -> None:
        """Use what Google now says of who made the newest change, which can be in a version that was read before."""
        state = self._state
        changed_at = datetime.fromisoformat(page.changed_at).timestamp()
        watched = state.watched_pages.get(doc_id)
        in_doubt = state.versions_in_doubt.get(doc_id, [])
        if not page.is_changed_by_user:
            if watched and changed_at > watched.known_at:
                watched.may_hold_agents_words = True
            state.versions_in_doubt[doc_id] = kept = [version for version in in_doubt if changed_at <= version.read_at + CLOCKS_DIFFER_S]
            for version in kept:
                version.is_agents |= version.previous_read_at < changed_at
        elif hiding := next((one for one in in_doubt if one.previous_read_at < changed_at <= one.read_at + CLOCKS_DIFFER_S), None):
            # Else no version hid the change: it comes with the next export, or it was only a comment, which moves Google's time too.
            later = next((one for one in in_doubt if one.read_at > hiding.read_at), None)
            text = later.text_before if later else remove_copy_notice(self.path_of(page.written_title or page.title).read_text(encoding="utf-8"))
            self._note_users_change(doc_id, hiding, text).may_hold_agents_words = True

    def _note_users_change(self, doc_id: str, changed: VersionInDoubt, text: str) -> WatchedPage:
        """changed has the user's change, and text is what the page had then. An earlier version that Google hasn't named an agent for can have one too."""
        now = format_time(self._now())  # not Google's time, which can be 3 minutes ago while the user is still typing
        in_doubt = self._state.versions_in_doubt[doc_id]
        first = next(version for version in in_doubt if version is changed or not version.is_agents)
        watched = self._state.watched_pages.setdefault(
            doc_id, WatchedPage(first.text_before, first.previous_read_at, now, now, may_hold_agents_words=first is not changed)
        )
        watched.note_users_change(now)
        watched.words += count_changed_words(changed.text_before, text)  # and not what agents wrote before and after it
        self._state.versions_in_doubt[doc_id] = [version for version in in_doubt if version.read_at > changed.read_at]  # can hide a later change
        return watched

    def _is_watched(self, doc_id: str) -> bool:
        watched = self._state.watched_pages.get(doc_id)
        return watched is not None and self._now() - datetime.fromisoformat(watched.changed_at) < WATCH_AFTER_TYPING

    def _is_left_out(self, page: Page) -> bool:
        return page.title in LEFT_OUT_TITLES or page.open_to_anyone or not self._user_permission_ids

    def _has_new_doc(self) -> bool:
        """Whether nn-gdocs wrote to a doc that isn't known here. Tests make many docs outside the folder, so this counts at most once a minute.
        After a failed question it doesn't count: the next one comes at its usual time."""
        if not self._state.page_token:
            return False
        is_look_old = not self._state.full_look_at or self._now() - datetime.fromisoformat(self._state.full_look_at) >= TIME_BETWEEN_LOOKS_FOR_NEW_DOCS
        return is_look_old and any(mark > self._state.newest_mark for doc_id, mark in self._marks.items() if doc_id not in self._state.pages)

    def _note_changes(self) -> None:
        """Ask Google what changed, and note it in the state."""
        state = self._state
        changes = self._run_gdocs(["list-changes", *(["--since", state.page_token] if state.page_token else [])])
        needs_full_look = (
            not self._has_looked_at_whole_folder
            or not state.full_look_at
            or self._has_new_doc()
            or self._now() - datetime.fromisoformat(state.full_look_at) >= TIME_BETWEEN_FULL_LOOKS
            # Before the owner is told, because the page can have another owner, title or sharing by now.
            or any(page.has_news and is_quiet(page, self._now()) and state.full_look_at < page.changed_at for page in state.watched_pages.values())
            or any(self._is_review_due(doc_id) and not self._has_looked_since_due(doc_id) for doc_id in state.user_rewrites)
        )
        by_user: dict[tuple[str, str], bool] = {}  # by doc ID and modified time
        for change in changes["changes"]:
            if not change.get("removed"):
                editor = (change.get("last_modifying_user") or {}).get("permission_id")
                by_user[change["doc_id"], change["modified_time"]] = editor in self._user_permission_ids
            page = state.pages.get(change["doc_id"])
            if page is None:
                is_doc = not (change.get("removed") or change["trashed"]) and change["mime_type"] == _GOOGLE_DOC_MIME_TYPE
                needs_full_look |= is_doc and not change["title"].startswith(_TEST_DOC_PREFIXES)
            elif change.get("removed") or change["trashed"] or change["title"] != page.title:
                needs_full_look = True
            elif change["modified_time"] == page.changed_at:
                # It was moved or shared, or Google only repeats the entry, as it does 2 to 4 minutes after many edits.
                state.may_have_moved = True
            else:
                page.changed_at = change["modified_time"]
                page.is_changed_by_user = by_user[change["doc_id"], change["modified_time"]]
                if change["doc_id"] in state.waiting_for_author:
                    state.waiting_for_author.remove(change["doc_id"])
                self._check_report(change["doc_id"], page)
        since_look = self._now() - datetime.fromisoformat(state.full_look_at) if state.full_look_at else TIME_BETWEEN_FULL_LOOKS
        needs_full_look |= state.may_have_moved and since_look >= TIME_BETWEEN_LOOKS_FOR_MOVES
        if needs_full_look:  # after the token was asked for, so that a change during the look comes with the next round
            state.may_have_moved = False
            self._look_at_whole_folder(by_user)
            state.full_look_at = format_time(self._now())
            self._has_looked_at_whole_folder = True
            state.newest_mark = max(self._marks.values(), default=0)
        state.page_token = changes["next_token"]

    def _look_at_whole_folder(self, by_user: Mapping[tuple[str, str], bool]) -> None:
        """by_user: what list-changes has just said of who made which change."""
        files = [file for file in self._run_gdocs(["list-folder", "--drive_values", "--open_to_anyone"])["files"] if is_page(file)]
        pages: dict[str, Page] = {}
        file_names: set[str] = set()
        home_docs = {self.path_of(title).name.casefold(): doc_id for title, doc_id in self._home_pages.items()}
        waiting: set[str] = set()
        self._state.left_out = []
        titles = {doc_id: page.title for doc_id, page in self._state.pages.items()}
        for file in sorted(files, key=lambda file: titles.get(file["id"]) != file["name"]):  # of two docs with one title, the one that has the file keeps it
            file_name = self.path_of(file["name"]).name.casefold()
            if home_docs.get(file_name, file["id"]) != file["id"]:
                self._state.left_out.append(
                    f"the doc {file['id']} gets no file, because the home of {file['name']!r} is its file, and that page's Google Doc is {home_docs[file_name]}: give "
                    "the doc another title or, if it replaces the other one, put its ID into pages_with_file_as_home.json"
                )
                continue
            if file_name in file_names:
                self._state.left_out.append(
                    f"the doc {file['id']} gets no file, because another doc has its title, {file['name']!r}: give one of them a new title"
                )
                continue
            file_names.add(file_name)
            old = self._state.pages.get(file["id"])
            page = Page(
                title=file["name"],
                changed_at=file["modifiedTime"],
                owner=(file.get("drive_values") or {}).get("owner"),
                last_review=((file.get("drive_values") or {}).get("last_full_review") or {}).get("time") or "",
                open_to_anyone=file.get("open_to_anyone") is not False,  # null: Drive doesn't say
            )
            if old:
                page.written_version, page.linked_docs, page.written_mark = old.written_version, old.linked_docs, old.written_mark
                page.written_title = old.written_title or old.title
                page.needs_rewrite = old.needs_rewrite or (old.title, old.owner, old.open_to_anyone) != (page.title, page.owner, page.open_to_anyone)
                is_same = old.changed_at == page.changed_at
                is_users = old.is_changed_by_user if is_same else by_user.get((file["id"], file["modifiedTime"]))
                if is_users is None:
                    is_users = self._was_changed_by_user(file["id"])
                if is_users is None:  # all that changed waits for list-changes, which names who made it, or for the next look, in 5 minutes
                    pages[file["id"]] = old
                    waiting.add(file["id"])
                    self._state.may_have_moved = True
                    continue
                if not is_same:
                    page.is_changed_by_user = is_users
                    self._check_report(file["id"], page)
                page.is_changed_by_user = is_users
            pages[file["id"]] = page
        old_titles, new_titles = ({doc_id: page.title for doc_id, page in some.items()} for some in (self._state.pages, pages))
        retitled = {doc_id for doc_id, _ in old_titles.items() ^ new_titles.items()}
        for doc_id, page in pages.items():
            if doc_id not in waiting and not retitled.isdisjoint(page.linked_docs):
                page.needs_rewrite = True  # a [[TITLE]] in it is no longer right
        self._state.pages = pages
        self._state.waiting_for_author = sorted(waiting)

    def _was_changed_by_user(self, doc_id: str) -> bool | None:
        """For a change that the listing of the folder shows before list-changes names who made it. None: Google didn't say."""
        if not self._user_permission_ids:
            return False
        try:
            user = self._run_gdocs(["probe-doc", doc_id]).get("last_modifying_user") or {}
        except NnGdocsError as error:
            log_unusual_event(
                "cd8a978d370d07de957a54b21e5bf01f", "outside_service_failed", "Google didn't say who changed a page, so its file stays as it is for now", error
            )
            return None
        return user.get("permission_id") in self._user_permission_ids

    def _find_due_pages(self) -> list[str]:
        """The IDs of the docs whose file is missing or old."""
        now = self._now()
        state = self._state
        state.watched_pages = {doc_id: page for doc_id, page in state.watched_pages.items() if page.has_news or self._is_watched(doc_id)}
        oldest = (now - REPORT_COMES_WITHIN).timestamp()
        kept = {doc_id: [version for version in versions if version.read_at > oldest] for doc_id, versions in state.versions_in_doubt.items()}
        state.versions_in_doubt = {doc_id: versions for doc_id, versions in kept.items() if versions}
        state.not_before = {doc_id: time for doc_id, time in state.not_before.items() if doc_id in state.pages and datetime.fromisoformat(time) > now}
        home_docs, home_paths = set(self._home_pages.values()), self._list_home_paths()
        return [
            doc_id
            for doc_id, page in state.pages.items()
            if doc_id not in state.not_before
            and doc_id not in home_docs
            and self.path_of(page.title) not in home_paths  # the ID in the list may have changed since the last look at the folder
            and (
                page.changed_at != page.written_version
                or page.needs_rewrite
                or self._marks.get(doc_id, 0) > page.written_mark
                or (self._is_watched(doc_id) and now - self._read_at.get(doc_id, now - TIME_BETWEEN_WATCHES) >= TIME_BETWEEN_WATCHES)
                or not self.path_of(page.title).is_file()
            )
        ]

    def _write_pages(self, due: list[str], done: Round) -> None:
        state = self._state
        # A page whose home is its file keeps that file's name, also if its Google Doc gets another title.
        titles = {doc_id: page.title for doc_id, page in state.pages.items()} | {doc_id: title for title, doc_id in self._home_pages.items()}
        written_paths: set[Path] = set()
        with ThreadPoolExecutor(EXPORTS_AT_ONCE) as threads:
            for doc_id, exported in zip(due, threads.map(self._export, due), strict=True):
                page = state.pages[doc_id]
                if isinstance(exported, str):
                    done.reasons.append(f"{page.title}: {exported}")
                    done.new_failures = True
                    state.export_errors[doc_id] = exported
                    state.not_before[doc_id] = format_time(self._now() + RETRY_AFTER)  # an export can take minutes when Google's quota runs out
                    continue
                previous_read_at, self._read_at[doc_id] = self._read_at.get(doc_id), self._now()
                kind = find_closed_kind(page.title)
                text = build_page_text(exported["markdown"], page.title, page.owner, titles, kind.readers if kind else "")
                path = self.path_of(page.title)
                is_new_text = not path.is_file() or path.read_text(encoding="utf-8") != text
                if is_new_text:
                    if self.path_of(page.written_title or page.title) not in written_paths:  # else that file now has another doc's text
                        self._note_typing(
                            doc_id,
                            page,
                            exported,
                            text,
                            previous_read_at.timestamp() if previous_read_at else 0.0,
                            lambda doc_id=doc_id: threads.submit(self._export, doc_id).result(),
                        )
                    # While Google was asked, the list can have changed, and page_change the file. No lock, because the other thread asks Google.
                    self._home_pages = self._read_home_pages()
                    if doc_id in self._home_pages.values() or path in self._list_home_paths():
                        continue
                    write_file_atomically(path, text, 0o444)
                    written_paths.add(path)
                    done.written.append(page.title)
                    mark = self._marks.get(doc_id, 0)
                    changed_at = format_time(datetime.fromtimestamp(mark / 1e9, UTC)) if mark > page.written_mark else page.changed_at
                    append_json_line(self._log_path, {"at": format_time(self._now()), "title": page.title, "changed_at": changed_at})
                page.written_version, page.written_title, page.needs_rewrite = page.changed_at, page.title, False
                page.written_mark = max(self._marks.get(doc_id, 0), page.written_mark)  # read before the export
                page.linked_docs = list_linked_docs(exported["markdown"])
                if is_new_text and (doc_id in state.watched_pages or doc_id in state.versions_in_doubt):
                    self.save()  # else a stop before the round's end would lose what the user typed, because the file has it already

    def _note_typing(
        self, doc_id: str, page: Page, exported: dict[str, Any], text: str, previous_read_at: float, export_again: Callable[[], dict[str, Any] | str]
    ) -> None:
        """Google's name for the last editor comes late, and an agent's edit can hide the user's. So a new text without a mark, in a page that the user
        has just been in, is theirs too."""
        path = self.path_of(page.written_title or page.title)
        state = self._state
        if not page.written_version or not path.is_file() or self._is_left_out(page):
            return  # it is new here, or nobody is told about it
        is_marked = self._marks.get(doc_id, 0) > page.written_mark
        is_reported = page.changed_at != page.written_version
        is_only_rewritten = page.needs_rewrite and not is_reported and not is_marked
        if not is_marked and not is_only_rewritten and self._is_watched(doc_id):  # an agent's text can be there a moment before its mark
            self._pause(MARK_IS_LATE_S)
            mark = self._read_marks().get(doc_id, 0)
            # If the doc reads as before, the mark is of this text. Else the agent wrote after it, and the next round takes that in.
            again = export_again() if mark > page.written_mark else None
            if again and (isinstance(again, str) or again["markdown"] == exported["markdown"]):
                self._marks[doc_id], is_marked = mark, True
        # A late report can be on a change of the user's that an earlier version held already.
        is_in_this_version = datetime.fromisoformat(page.changed_at).timestamp() > previous_read_at
        is_users_report = is_reported and page.is_changed_by_user and (not is_marked or is_in_this_version)
        is_agents_report = is_reported and not page.is_changed_by_user and is_in_this_version
        is_users = is_users_report or not (is_marked or is_only_rewritten or is_agents_report) and self._is_watched(doc_id)
        before = remove_copy_notice(path.read_text(encoding="utf-8"))
        version = VersionInDoubt(before, previous_read_at, self._read_at[doc_id].timestamp(), is_agents=is_agents_report)
        state.versions_in_doubt.setdefault(doc_id, []).append(version)
        if is_users:
            self._note_users_change(doc_id, version, remove_copy_notice(text)).may_hold_agents_words |= is_marked
        elif doc_id in state.watched_pages:
            state.watched_pages[doc_id].may_hold_agents_words = True

    def _tell_typing(self) -> None:
        """Tell the owner of each page in which the user has been quiet for a while. If the message fails, the next round tries again after an hour."""
        if not self._user_permission_ids:
            return  # what is noted waits until the list of the user's accounts is there again
        now = self._now()
        for doc_id, watched in list(self._state.watched_pages.items()):
            if not watched.has_news:
                continue
            page = self._state.pages.get(doc_id)
            if page and self._is_left_out(page):
                page = None
            is_out_of_date = page and self._is_out_of_date(doc_id, page)
            has_old_owner = self._state.full_look_at < watched.changed_at  # the next question to Google looks at the whole folder
            if page and (is_out_of_date or has_old_owner or not is_quiet(watched, now) or watched.not_before > format_time(now)):
                continue
            text = remove_copy_notice(self.path_of(page.title).read_text(encoding="utf-8")) if page else ""
            passages = list_passages(watched.known_text, text) if page else []
            owner = normalize_agent_name((page.owner if page else None) or "")
            recipient = self._find_recipient(owner) if passages else ""
            may_read = bool(recipient) and (not page.title.endswith("__test_plan") or may_read_test_plans(recipient))
            if page and may_read:
                if not self._send(
                    build_typing_message(
                        page.title, doc_id, passages, watched, owner=owner, recipient=recipient, show_versions=self._build_versions_command(page, watched)
                    ),
                    recipient=recipient,
                ):
                    watched.not_before = format_time(now + RETRY_MESSAGE_AFTER)
                    self.save()
                    continue
                told = {
                    "at": format_time(self._now()),
                    "title": page.title,
                    "doc_id": doc_id,
                    "typed_from": watched.started_at,
                    "typed_until": watched.changed_at,
                }
                append_json_line(self._log_path.with_name("user_typing_told.jsonl"), {**told, "told": recipient, "passages": len(passages)})
                rewrite = self._state.user_rewrites.setdefault(doc_id, UserRewrite())
                # The page is read every 10 seconds while the user types, so the versions one by one count half-typed words and what was changed twice.
                words = watched.words if watched.may_hold_agents_words else count_changed_words(watched.known_text, text)
                rewrite.changes.append([watched.changed_at, words])
                # A message that was late can make a review due at once, so an older look at the folder isn't enough.
                rewrite.not_before = max(rewrite.not_before, format_time(self._now()))
            elif doc_id in self._state.user_rewrites:  # the user put everything back, so they are still at work there, and the 10 minutes start again
                self._state.user_rewrites[doc_id].changes.append([watched.changed_at, 0])
            if page:
                known_at = self._read_at.get(doc_id, now).timestamp()
                self._state.watched_pages[doc_id] = WatchedPage(text, known_at, watched.started_at, watched.changed_at, has_news=False)
            else:
                del self._state.watched_pages[doc_id]
            self._state.versions_in_doubt.pop(doc_id, None)  # the message had them
            self.save()  # after each message, because the next can take long, and a stop would send this one again

    def _is_out_of_date(self, doc_id: str, page: Page) -> bool:
        """Whether the page can have a text, an owner or a title that the program hasn't seen yet."""
        is_unread = page.changed_at != page.written_version or page.needs_rewrite or doc_id in self._state.not_before
        return is_unread or doc_id in self._state.waiting_for_author or not self.path_of(page.title).is_file()

    def _is_review_due(self, doc_id: str) -> bool:
        """Whether the user changed much in the page, and then nothing for 10 minutes."""
        due, watched = self._state.user_rewrites[doc_id].find_due_time(), self._state.watched_pages.get(doc_id)
        return due is not None and self._now() >= due and not (watched and watched.has_news)

    def _has_looked_since_due(self, doc_id: str) -> bool:
        """Whether a look at the whole folder would have shown a review that the owner has made meanwhile, and a new owner."""
        due = self._state.user_rewrites[doc_id].find_due_time()
        return due is not None and bool(self._state.full_look_at) and datetime.fromisoformat(self._state.full_look_at) >= due

    def _tell_finished_rewrites(self) -> None:
        """Ask the owner of each page that the user has rewritten for a review, unless it has made one since."""
        if not self._user_permission_ids:
            return
        for doc_id, rewrite in list(self._state.user_rewrites.items()):
            page = self._state.pages.get(doc_id)
            if page and not self._is_left_out(page):
                rewrite.leave_out_reviewed(page.last_review)
            if not page or self._is_left_out(page) or not rewrite.changes:
                del self._state.user_rewrites[doc_id]
                continue
            if not self._is_review_due(doc_id) or not self._has_looked_since_due(doc_id) or self._is_out_of_date(doc_id, page):
                continue
            owner = normalize_agent_name(page.owner or "")
            recipient, words = self._find_recipient(owner), rewrite.count_words()
            if recipient and (not page.title.endswith("__test_plan") or may_read_test_plans(recipient)):
                if not self._send(build_review_message(page.title, doc_id, words, owner=owner, recipient=recipient), recipient=recipient):
                    rewrite.not_before = format_time(self._now() + RETRY_MESSAGE_AFTER)
                    continue
                told = {"at": format_time(self._now()), "title": page.title, "doc_id": doc_id, "told": recipient, "words": words}
                append_json_line(self._log_path.with_name("user_rewrite_told.jsonl"), told)
            del self._state.user_rewrites[doc_id]
            self.save()  # because the next message can take long, and a stop would send this one again

    def _build_versions_command(self, page: Page, watched: WatchedPage) -> str:
        """Each round's versions are a commit of their own."""
        known_at = datetime.fromtimestamp(watched.known_at, UTC) if watched.known_at else datetime.fromisoformat(watched.started_at) - REPORT_COMES_WITHIN
        path = self.path_of(page.title)
        return shlex.join(
            ["git", "-C", str(path.parent), "log", f"--since={format_time(known_at)}", "--reverse", "--patch", "--unified=0", "--word-diff", "--", path.name]
        )

    def _export(self, doc_id: str) -> dict[str, Any] | str:
        """What nn-gdocs gave, with the text of every tab in markdown, or why it failed."""
        command = ["export", doc_id, "--pending-suggestions", "exclude" if self._state.pages[doc_id].open_to_anyone else "apply"]
        try:
            exported = self._run_gdocs(command)
            other_tabs = [self._run_gdocs([*command, "--tab", tab["tab_id"]])["markdown"] for tab in exported.get("skipped_tabs") or []]
            return {**exported, "markdown": "\n\n".join([exported["markdown"], *other_tabs])}
        except NnGdocsError as error:
            return str(error)

    def _find_old_files(self) -> list[Path]:
        """The files whose doc is gone or has another title."""
        current = {self.path_of(title) for title in [*(page.title for page in self._state.pages.values()), *self._home_pages]}
        subfolders = [self._pages_folder, *(self._closed_folder / kind.subfolder for kind in CLOSED_KINDS)]
        return sorted(path for folder in subfolders for path in folder.glob("*.md") if path not in current)

    def _commit(self, done: Round) -> None:
        for folder in (self._pages_folder, self._closed_folder):
            if (folder / ".git").is_dir():
                with hold_folder_lock(folder, self._lock_wait_s):
                    undone = self._commit_folder(folder, done)
                self._tell_put_back(folder, undone)

    def _commit_folder(self, folder: Path, done: Round) -> tuple[list[str], str]:
        """Commit what this program wrote. It writes no page whose home is its file, so a change there is somebody else's. The caller holds the lock."""
        self._home_pages = self._read_home_pages()  # it can have changed since the write
        home_paths = self._list_home_paths()
        changed = list_changed_files(folder, self._run_git)
        undone = self._put_back(folder, [name for name in changed if folder / name in home_paths], done)
        if names := [name for name in changed if folder / name not in home_paths]:
            self._run_git(["add", "--all"], folder)
            stems = [Path(name).stem for name in names]
            self._run_git(["commit", "--quiet", "--message", f"From Google: {', '.join(stems[:5])}{' and others' if len(stems) > 5 else ''}"], folder)
        return undone

    def _note_if_behind(self, done: Round) -> None:
        if not done.reasons:
            self._state.behind_since = ""
            return
        self._state.behind_since = self._state.behind_since or format_time(self._now())
        told_at = self._state.told_behind_at
        is_told = told_at and self._now() - datetime.fromisoformat(told_at) < TIME_BETWEEN_MESSAGES
        if self._now() - datetime.fromisoformat(self._state.behind_since) >= BEHIND_FOR and not is_told:
            was_sent = self._send(
                f"since {self._state.behind_since}, at least one page in {self._pages_folder} or {self._closed_folder} can be older than its Google Doc. It goes on trying, and "
                f"catches up by itself. The last errors: {'; '.join(done.reasons[:3])}. If they name the sign-in, run nn-gdocs auth status on ned-box and do what it says.",
            )
            # A message that failed is tried again after an hour, not each round, because each try can start a program and cost money.
            self._state.told_behind_at = format_time(self._now() - (timedelta(0) if was_sent else TIME_BETWEEN_MESSAGES - RETRY_MESSAGE_AFTER))

    def _send(self, text: str, *, can_wait: bool = False, recipient: str = MESSAGES_RECIPIENT) -> bool:
        try:
            self._send_message(recipient, f"{TOOL_NAME}: {text}", can_wait)
        except RuntimeError as error:
            log_unusual_event("3e1a6803f11078f6863c3e3f72f8fab9", "program_failed", "A message to an agent wasn't delivered", error)
            print(f"{TOOL_NAME}: couldn't tell {recipient}: {error}", file=sys.stderr, flush=True)
            return False
        return True


def find_page_path(title: str, pages_folder: Path, closed_folder: Path) -> Path:
    name = f"{title.replace('/', '_')}.md"
    kind = find_closed_kind(title)
    return closed_folder / kind.subfolder / name if kind else pages_folder / name


def find_closed_kind(title: str) -> ClosedKind | None:
    return next((kind for kind in CLOSED_KINDS if title.endswith(kind.title_ending)), None)


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run python -m nn.pinfo.docs_system.pages_folder_update\n")
    sys.exit(2)
