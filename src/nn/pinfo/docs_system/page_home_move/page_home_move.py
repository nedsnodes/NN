"""Move the home of a page from its file to the page server, or back.

    uv run python -m nn.pinfo.docs_system.page_home_move TITLE --to_server SERVER_PAGE [--dry_run]
    uv run python -m nn.pinfo.docs_system.page_home_move TITLE --back [--dry_run]

docs_system__contract, section 16.3, has the rules. At each moment one place is the page's home, and a run that was stopped leaves the page on the list
as moving, so that nobody changes it until the same command has been run again.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, run_and_print_tool_output
from nn.pinfo.docs_system.google_docs_from_files_update.google_docs_from_files_update import run_gdocs_as_claude
from nn.pinfo.docs_system.moved_pages_update.moved_page_copy import (
    PagesFolders,
    TextMayBeLost,
    build_first_line,
    compare_with_server,
    copy_new_versions,
    describe_readers,
)
from nn.pinfo.docs_system.moved_pages_update.moved_pages_list__common import (
    KEPT_UP_TO_DATE,
    MOVED,
    MOVING,
    MovedPage,
    MovedPages,
    find_moved_pages_list,
    read_moved_pages,
    write_moved_page,
)
from nn.pinfo.docs_system.moved_pages_update.page_server__common import HttpPageServer, PageServer, PageServerError
from nn.pinfo.docs_system.page_change.page_change import update_google_docs
from nn.pinfo.docs_system.pages_folder_update.home_files__common import (
    LOCK_WAIT_S,
    PAGES_WITH_FILE_AS_HOME,
    PagesFolderBusy,
    RunGit,
    hold_folder_lock,
    read_pages_with_file_as_home,
)
from nn.pinfo.docs_system.pages_folder_update.page_text import build_home_notice, is_home_file, read_server_version, remove_copy_notice
from nn.pinfo.docs_system.pages_folder_update.pages_folder_update import RunGdocs
from nn.pinfo.docs_system.pages_folder_update.pages_folder_update__cli import run_git, send_to_named_agent

TOOL_NAME = "page_home_move"
TOLD_OF_PROBLEMS = "docs_manager"
EXIT_CODES = {"moved": 0, "blocked": 1}
FIRST_TITLE, GONE_TITLE = "Moved here", "Moved back to its file"

Json = dict[str, Any]
SendMessage = Callable[[str, str, bool], None]  # to, text, whether it can wait; raises RuntimeError


def send_as_this_program(recipient: str, text: str, can_wait: bool) -> None:
    send_to_named_agent(recipient, text, can_wait, TOOL_NAME)


class MoveBlocked(Exception):
    """The page stays where it is."""

    def __init__(self, *reasons: str) -> None:
        super().__init__("; ".join(reasons))
        self.reasons = list(reasons)


def count_utf16_units(text: str) -> int:
    """The server counts places like JavaScript."""
    return len(text.encode("utf-16-le")) // 2


def build_gone_notice(title: str) -> str:
    """What stands on the page server in place of the page once its home is its file again. A later change there then no longer fits, and is refused."""
    return (
        f"(The home of the page {title} is its file again, so don't change it here. "
        "The first line of the file, in ~/NN-pages or ~/NN-closed-pages, says how to change it.)\n"
    )


def replace_words(text: str, old: str, new: str) -> list[Json]:
    """The edit that puts new in the place of old, which is in the text once, or is empty like it."""
    start = count_utf16_units(text[: text.index(old)])
    return [{"start": start, "end": start + count_utf16_units(old), "find": old, "put": new}]


class PageHomeMove:
    def __init__(
        self,
        title: str,
        folders: PagesFolders,
        home_list: Path,
        *,
        moved: MovedPages,
        server: PageServer,
        run_gdocs: RunGdocs,
        update_docs: Callable[[str], str],
        send_message: SendMessage,
        warnings: list[str],
    ) -> None:
        self._title, self._folders, self._moved, self._server = title, folders, moved, server
        self._run_gdocs, self._update_docs, self._send_message = run_gdocs, update_docs, send_message
        self._doc_id = read_pages_with_file_as_home(home_list).get(title)
        self._warnings = warnings

    def _write_list(self, page: MovedPage | None) -> None:
        write_moved_page(self._folders.list_path, self._title, page)

    def _read_body(self) -> str:
        return remove_copy_notice(self._folders.read(self._title))

    def _may_have_arrived(self, page: MovedPage) -> bool:
        """After a failure: whether the server has the page's text, or nobody can say. Off the list, that copy could be changed without anybody noticing."""
        try:
            on_server = self._server.read_page(page.server_page)
            return on_server is not None and on_server["text"] == self._read_body()
        except PageServerError:
            return True

    def _commit_first_line(self, first_line: str, more: str = "") -> None:
        """Raises MoveBlocked, and then the page is still moving."""
        _, folder = self._folders.find(self._title)
        try:
            with hold_folder_lock(folder, self._folders.lock_wait_s):
                self._folders.put_back(self._title)
                self._folders.write_first_line(self._title, first_line, TOOL_NAME, more)
        except (PagesFolderBusy, OSError, subprocess.CalledProcessError) as error:
            raise self._describe_still_moving(error) from error

    def _describe_still_moving(self, error: Exception) -> MoveBlocked:
        return MoveBlocked(f"{self._title} is still moving, and nobody can change it until you run the same command again: {error}")

    # To the server

    def check_way_there(self, server_page: str, *, is_dry_run: bool) -> MovedPage:
        """The page as it goes on the list. Raises MoveBlocked with every cause."""
        if self._doc_id is None:
            raise MoveBlocked(f"the home of {self._title} isn't a file (pages_with_file_as_home.json), and so far only such pages can move")
        known = self._moved.pages.get(self._title)
        if known and (known.state != MOVING or known.server_page != server_page):
            raise MoveBlocked(f"{self._title} is on the list of moved pages already, as {known.server_page}, in state {known.state}")
        causes = []
        if not is_home_file(self._folders.read(self._title)):
            causes.append(f"{self._title} is just moving from its Google Doc to its file; try again in 5 minutes")
        if is_dry_run:
            self._warnings.append("only the move itself looks whether the Google Doc is up to date with the file, because that look can write the doc")
        elif problem := self._update_docs(self._title):
            causes.append(f"its Google Doc isn't up to date with the file: {problem}")
        doc = self._run_gdocs(["read", self._doc_id, "--pending_suggestions", "mark"])
        if doc.get("suggestions"):  # not suggestion_threads: the thread of a withdrawn suggestion can say OPEN forever
            causes.append("its Google Doc has an open suggestion")
        if doc.get("comments"):
            causes.append("its Google Doc has an open comment; it has to be settled first, and nobody should close it only for the move")
        on_server = self._server.read_page(server_page)
        if on_server is not None and on_server["text"] not in (self._read_body(), build_gone_notice(self._title)):
            causes.append(f"the page server has a page {server_page} already, with another text than the file")
        if causes:
            raise MoveBlocked(*causes)
        return MovedPage(self._doc_id, server_page, MOVING, KEPT_UP_TO_DATE)

    def go_there(self, page: MovedPage) -> int:
        """Returns the version. From the first line on, page_change refuses the page."""
        _, folder = self._folders.find(self._title)
        self._write_list(page)
        try:
            with hold_folder_lock(folder, self._folders.lock_wait_s):  # a change that page_change had begun is committed once the lock is free
                self._folders.put_back(self._title)
                body = self._read_body()
            before = self._server.read_page(page.server_page) or {"text": "", "version": 0}
            if before["text"] not in ("", body, build_gone_notice(self._title)):  # once more, because the check was a while ago
                raise TextMayBeLost(f"somebody has written in {page.server_page} on the page server meanwhile")
            if before["text"] != body:
                self._server.change_page(page.server_page, before["version"], replace_words(before["text"], before["text"], body), FIRST_TITLE)
            on_server = self._server.read_page(page.server_page)
            if on_server is None or on_server["text"] != body:
                raise TextMayBeLost("the page server gives back another text than it got")
        except Exception as error:
            if self._may_have_arrived(page):
                raise self._describe_still_moving(error) from error
            self._write_list(None)
            raise MoveBlocked(f"{self._title} hasn't moved, and its home is its file, with the same text as before: {error}") from error
        self._commit_first_line(build_first_line(self._title, on_server["version"], self._moved), f", version {on_server['version']}")
        self._write_list(replace(page, state=MOVED))
        return on_server["version"]

    # Back

    def check_way_back(self) -> MovedPage:
        page = self._moved.pages.get(self._title)
        if page is None:
            raise MoveBlocked(f"{self._title} isn't on the list of moved pages")
        if self._doc_id is None:
            raise MoveBlocked(f"{self._title} isn't in pages_with_file_as_home.json, so nothing would be its home")
        on_server = self._server.read_page(page.server_page)
        if read_server_version(self._folders.read(self._title)) is None:
            if on_server is None or on_server["text"] != build_gone_notice(self._title):
                raise MoveBlocked(
                    f"the way of {self._title} to the page server was stopped. Finish it first, with --to_server {page.server_page}, and then bring the page back"
                )
            return page
        if on_server is None:
            raise MoveBlocked(f"the page server has no page {page.server_page}")
        causes = []
        if on_server["text"] == build_gone_notice(self._title):  # the way back was stopped
            return page
        if on_server.get("suggestions"):
            causes.append("a suggestion waits on the page server")
        if any(comment.get("resolved") is None for comment in on_server.get("comments") or []):
            causes.append("the page has an open comment on the page server")
        if on_server.get("lock"):
            causes.append(f"{on_server['lock']} is editing the page")
        if causes:
            raise MoveBlocked(*causes)
        return page

    def _is_gone(self, page: MovedPage) -> bool:
        on_server = self._server.read_page(page.server_page)
        return on_server is not None and on_server["text"] == build_gone_notice(self._title)

    def _may_be_gone(self, page: MovedPage) -> bool:
        """Whether the notice is on the server, also among other words, or nobody can say. Then moved_pages_update mustn't go on, because it would copy the notice."""
        try:
            on_server = self._server.read_page(page.server_page)
            return on_server is not None and build_gone_notice(self._title) in on_server["text"]
        except PageServerError:
            return True

    def _take_from_server(self, page: MovedPage) -> int:
        """Bring the last changes into the file, and put the notice in the page's place on the server. Returns the version that the file has."""
        self._keep_added_words(page)  # a run can have been stopped before it did this
        if self._is_gone(page):  # a run that was stopped did it
            return compare_with_server(self._title, page, self._folders, self._server)
        version = copy_new_versions(self._title, page, self._moved, self._folders, self._server, [])
        text = self._read_body()
        self._server.change_page(page.server_page, version, replace_words(text, text, build_gone_notice(self._title)), GONE_TITLE)
        self._keep_added_words(page)
        return version

    def _keep_added_words(self, page: MovedPage) -> None:
        """If somebody added words before or behind the page just when the notice took its place, put the page's text, which the file has, back beside them."""
        on_server, notice = self._server.read_page(page.server_page), build_gone_notice(self._title)
        if on_server is not None and on_server["text"] != notice and notice in on_server["text"]:
            self._server.change_page(page.server_page, on_server["version"], replace_words(on_server["text"], notice, self._read_body()), "Put back")
            raise TextMayBeLost("somebody changed it there meanwhile")

    def go_back(self, page: MovedPage) -> int | None:
        """Returns the version that the file has, None if a run that was stopped had done all but take it off the list."""
        moving = replace(page, state=MOVING)
        self._write_list(moving)
        if read_server_version(self._folders.read(self._title)) is None:
            self._write_list(None)
            return None
        try:
            version = self._take_from_server(moving)
        except Exception as error:
            if self._may_be_gone(page):
                raise self._describe_still_moving(error) from error
            self._write_list(replace(page, state=MOVED))
            raise MoveBlocked(f"{self._title} stays on the page server: {error}") from error
        self._commit_first_line(build_home_notice(self._title, describe_readers(self._title)))
        self._write_list(None)
        return version

    def look_once_more(self, page: MovedPage, version: int) -> None:
        """After everything else, because the update of the Google Doc can take a minute."""
        try:
            if self._is_gone(page):
                return
            problem = f"{self._title} has its file as its home again, with version {version}, but {page.server_page} on the page server has changed since. Carry that change into the file with page_change"
        except PageServerError as error:
            problem = f"{self._title} has its file as its home again, with version {version}, but the page server couldn't be asked whether anything came in at the last moment: {error}"
        self._warnings.append(problem)
        try:
            self._send_message(TOLD_OF_PROBLEMS, f"{TOOL_NAME}: {problem}", False)
        except RuntimeError as error:
            self._warnings.append(f"{TOLD_OF_PROBLEMS} couldn't be told: {error}")


def build_parser() -> argparse.ArgumentParser:
    home = Path.home()
    parser = ToolArgumentParser(
        prog=TOOL_NAME,
        tool_name=TOOL_NAME,
        description="Move the home of a page from its file in ~/NN-pages or ~/NN-closed-pages to the page server, or back. Exit 0 if the page has moved, 1 if it stays where it was, "
        "2 if the command couldn't do its work. If it was stopped, nobody can change the page until you run the same command again.",
    )
    parser.add_argument("title", help="The page's exact title.")
    way = parser.add_mutually_exclusive_group(required=True)
    way.add_argument("--to_server", metavar="SERVER_PAGE", help="Make the page server its home. SERVER_PAGE is the page's name there, with its folders.")
    way.add_argument("--back", action="store_true", help="Make its file its home again.")
    parser.add_argument("--dry_run", action="store_true", help="Make the checks, and write nothing.")
    parser.add_argument("--moved_pages_list", type=Path, default=find_moved_pages_list(), help="The list of moved pages (default: %(default)s).")
    parser.add_argument("--pages_with_file_as_home", type=Path, default=PAGES_WITH_FILE_AS_HOME, help="Default: %(default)s.")
    parser.add_argument("--pages_folder", type=Path, default=home / "NN-pages", help="Default: %(default)s.")
    parser.add_argument("--closed_folder", type=Path, default=home / "NN-closed-pages", help="Default: %(default)s.")
    return parser


def main(
    arguments: Sequence[str],
    server: PageServer | None = None,
    run_git: RunGit = run_git,
    run_gdocs: RunGdocs = run_gdocs_as_claude,
    update_docs: Callable[[str], str] = update_google_docs,
    send_message: SendMessage = send_as_this_program,
    lock_wait_s: float = LOCK_WAIT_S,
) -> int:
    """server: None asks the one that the list names."""
    args = build_parser().parse_args(arguments)
    title = args.title
    output: Json = {
        "output_state": "error",
        "changed": False,
        "title": title,
        "home": None,
        "version": None,
        "reasons": [],
        "warnings": [],
        "dry_run": args.dry_run,
    }

    def move() -> Json:
        if not args.moved_pages_list.is_file():
            raise FileNotFoundError(
                f"{args.moved_pages_list} isn't there. It must name the server and the command that changes a page before the first page can move"
            )
        moved = read_moved_pages(args.moved_pages_list)

        def tell_put_back(text: str) -> None:
            output["warnings"].append(text)
            try:
                send_message(TOLD_OF_PROBLEMS, f"{TOOL_NAME}: {text}", True)
            except RuntimeError as error:
                output["warnings"].append(f"{TOLD_OF_PROBLEMS} couldn't be told of that: {error}")

        folders = PagesFolders(args.pages_folder, args.closed_folder, args.moved_pages_list, run_git, lock_wait_s, tell_put_back)
        mover = PageHomeMove(
            title,
            folders,
            args.pages_with_file_as_home,
            moved=moved,
            server=server or HttpPageServer(moved.server),
            run_gdocs=run_gdocs,
            update_docs=update_docs,
            send_message=send_message,
            warnings=output["warnings"],
        )

        def find_home() -> str | None:
            """What the list says now."""
            known = read_moved_pages(args.moved_pages_list).pages.get(title)
            return ("server" if known.state == MOVED else None) if known else "file"

        output["home"] = find_home()
        try:
            page = mover.check_way_back() if args.back else mover.check_way_there(args.to_server, is_dry_run=args.dry_run)
            target = "file" if args.back else "server"
            if args.dry_run:
                return {**output, "output_state": "moved", "changed": True, "planned_actions": [f"make the {target} the home of {title}"]}
            output["version"] = mover.go_back(page) if args.back else mover.go_there(page)
        except MoveBlocked as blocked:
            return {**output, "output_state": "blocked", "home": find_home(), "reasons": blocked.reasons}
        except PageServerError as error:
            return {**output, "output_state": "blocked", "reasons": [str(error)]}
        if args.back and (problem := update_docs(title)):
            output["warnings"].append(f"the page has moved, but its Google Doc may not be up to date yet; a timer goes on trying: {problem}")
        if args.back and output["version"] is not None:
            mover.look_once_more(page, output["version"])
        return {**output, "output_state": "moved", "changed": True, "home": target}

    return run_and_print_tool_output(TOOL_NAME, move, EXIT_CODES, error_fields=output)


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run python -m nn.pinfo.docs_system.{TOOL_NAME} --help\n")
    sys.exit(2)
