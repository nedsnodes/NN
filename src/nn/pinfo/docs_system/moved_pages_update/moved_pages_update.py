"""Copy each change of the pages whose home is the page server into their files in ~/NN-pages and ~/NN-closed-pages.

Runs until it is stopped, as nn-moved-pages-update.service on ned-box, or for one round with --once. docs_system__contract, section 16.2, has the rules.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn import log_unusual_event
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.daemon_loop__common import LoadedCode, replace_this_program, tell_systemd_alive, with_sign_of_life
from nn.common.file_lock__common import hold_lock
from nn.common.json_file__common import read_JSON_file, write_state_file
from nn.pinfo.docs_system.moved_pages_update.moved_page_copy import PageIsMoving, PagesFolders, TextMayBeLost, copy_new_versions
from nn.pinfo.docs_system.moved_pages_update.moved_pages_list__common import (
    KEPT_UP_TO_DATE,
    MOVED,
    MovedPage,
    MovedPages,
    MovedPagesListError,
    find_moved_pages_list,
    read_moved_pages,
)
from nn.pinfo.docs_system.moved_pages_update.page_server__common import HttpPageServer, PageServer, PageServerError
from nn.pinfo.docs_system.page_change.page_change import update_google_docs
from nn.pinfo.docs_system.pages_folder_update.home_files__common import LOCK_WAIT_S, PagesFolderBusy, RunGit
from nn.pinfo.docs_system.pages_folder_update.pages_folder_update__cli import run_git, send_to_named_agent

TOOL_NAME = "moved_pages_update"
TOLD_OF_PROBLEMS = "docs_manager"
EXIT_CODES = {"up_to_date": 0, "incomplete": 1}
LOOK_INTERVAL_S = 2.0
COMPARE_EVERY = timedelta(hours=1)
SERVER_MAY_BE_DOWN_FOR = timedelta(hours=1)
RETRY_MESSAGE_AFTER = timedelta(hours=1)  # not each round, because each try can start an agent and cost money

SendMessage = Callable[[str, str, bool], None]  # to, text, whether it can wait; raises RuntimeError


def send_as_this_program(recipient: str, text: str, can_wait: bool) -> None:
    send_to_named_agent(recipient, text, can_wait, TOOL_NAME)


def start_google_docs_update(title: str) -> str:
    """Start the program that writes the page's Google Doc, and don't wait for it."""
    return update_google_docs(title, wait_s=0)


@dataclass
class Round:
    copied: list[dict[str, Any]] = field(default_factory=list)
    not_copied: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


class MovedPagesUpdate:
    def __init__(
        self,
        folders: PagesFolders,
        state_path: Path,
        *,
        server: PageServer | None,
        send_message: SendMessage,
        update_docs: Callable[[str], str],
        now: Callable[[], datetime],
    ) -> None:
        self._folders, self._state_path = folders, state_path
        self._server, self._send_message, self._update_docs, self._now = server, send_message, update_docs, now
        state = self._load()
        self._told: dict[str, str] = state.get("told", {})  # by title, or "" for the server: the digest of the last message, so that it is sent once
        self._down_since: str = state.get("down_since", "")
        # Both by title, and empty after a start, so that every page is compared then.
        self._copied_versions: dict[str, int] = {}
        self._compared_at: dict[str, datetime] = {}
        self._failed_at: dict[str, datetime] = {}  # like _told: when the last message couldn't be delivered

    def _load(self) -> dict[str, Any]:
        """Empty without a usable file: then problems that were told are told once more."""
        try:
            return read_JSON_file(self._state_path, dict, "it is written anew")
        except FileNotFoundError:
            return {}
        except (ValueError, TypeError) as error:
            log_unusual_event(
                "5c1c0c86b1f24c0c9f0a7c6a3f2ce7d1", "file_unusable", "The state file can't be used, so problems that were told are told once more", error
            )
            return {}

    def _save(self) -> None:
        write_state_file(self._state_path, {"told": self._told, "down_since": self._down_since})

    def _tell_once(self, about: str, text: str) -> None:
        digest = hashlib.sha256(text.encode()).hexdigest()
        if self._told.get(about) == digest or self._now() - self._failed_at.get(about, datetime.min.replace(tzinfo=UTC)) < RETRY_MESSAGE_AFTER:
            return
        try:
            self._send_message(TOLD_OF_PROBLEMS, f"{TOOL_NAME}: {text}", False)
        except RuntimeError as error:
            self._failed_at[about] = self._now()
            print(f"{TOOL_NAME}: {TOLD_OF_PROBLEMS} couldn't be told: {error}", file=sys.stderr, flush=True)
            return
        self._told[about] = digest
        self._save()

    def _forget_told(self, about: str) -> None:
        if self._told.pop(about, None) is not None:
            self._save()

    def run_round(self) -> Round:
        done = Round()
        try:
            moved = read_moved_pages(self._folders.list_path)
        except MovedPagesListError as error:
            done.reasons.append(str(error))
            return done
        pages = {title: page for title, page in moved.pages.items() if page.state == MOVED}
        if not pages:
            return done
        server = self._server or HttpPageServer(moved.server)
        try:
            versions = server.list_versions()
        except PageServerError as error:
            self._note_server_down(str(error))
            done.reasons.append(str(error))
            done.not_copied += pages
            return done
        self._note_server_up()
        for title, page in pages.items():
            try:
                is_new = versions.get(page.server_page) != self._copied_versions.get(title)
                if is_new or title not in self._compared_at or self._now() - self._compared_at[title] >= COMPARE_EVERY:
                    self._copy_page(title, page, moved, server, done)
                self._forget_told(title)
            except PageIsMoving:
                continue  # the next round goes by the new list
            except TextMayBeLost as problem:
                done.not_copied.append(title)
                done.reasons.append(str(problem))
                self._tell_once(title, str(problem))
            except (PageServerError, PagesFolderBusy, OSError) as error:  # the next round tries again
                done.not_copied.append(title)
                done.reasons.append(f"{title}: {error}")
            except subprocess.CalledProcessError as error:
                done.not_copied.append(title)
                done.reasons.append(f"{title}: git failed: {' '.join((error.stderr or str(error)).split())}")
        return done

    def _copy_page(self, title: str, page: MovedPage, moved: MovedPages, server: PageServer, done: Round) -> None:
        self._copied_versions.pop(title, None)
        copied: list[int] = []
        try:
            version = copy_new_versions(title, page, moved, self._folders, server, copied)
        finally:  # also those before a failure
            done.copied += [{"title": title, "version": number} for number in copied]
            if copied and page.google_doc == KEPT_UP_TO_DATE:
                self._update_docs(title)
        self._copied_versions[title], self._compared_at[title] = version, self._now()

    def _note_server_up(self) -> None:
        self._forget_told("")
        if self._down_since:
            self._down_since = ""
            self._save()

    def _note_server_down(self, reason: str) -> None:
        if not self._down_since:
            self._down_since = self._now().isoformat()
            self._save()
        if self._now() - datetime.fromisoformat(self._down_since) >= SERVER_MAY_BE_DOWN_FOR:
            self._tell_once(
                "",
                f"the page server hasn't answered since {self._down_since}, so the files of the moved pages can be older than the pages. The program goes on trying",
            )


def build_parser() -> argparse.ArgumentParser:
    home = Path.home()
    parser = ToolArgumentParser(
        prog=TOOL_NAME,
        tool_name=TOOL_NAME,
        description="Copy each change of the pages whose home is the page server into their files in ~/NN-pages and ~/NN-closed-pages, as a commit under its author's name. Runs until it is "
        "stopped, and prints one JSON object for each round that copied something or met a new problem. Exit 0 if it was stopped, or if with --once every file has the newest text; 1 if with "
        "--once one hasn't; 2 if it couldn't do its work. It starts google_docs_from_files_update after a copy, which can go on for some minutes after this program has ended.",
    )
    parser.add_argument("--once", action="store_true", help="Do one round, then exit.")
    parser.add_argument("--moved_pages_list", type=Path, default=find_moved_pages_list(), help="The list of these pages (default: %(default)s).")
    parser.add_argument("--pages_folder", type=Path, default=home / "NN-pages", help="Default: %(default)s.")
    parser.add_argument("--closed_folder", type=Path, default=home / "NN-closed-pages", help="Default: %(default)s.")
    parser.add_argument(
        "--state", type=Path, default=home / f".local/state/nn-agents/{TOOL_NAME}/state.json", help="What this program remembers (default: %(default)s)."
    )
    return parser


def main(
    arguments: Sequence[str],
    server: PageServer | None = None,
    run_git: RunGit = run_git,
    send_message: SendMessage = send_as_this_program,
    update_docs: Callable[[str], str] = start_google_docs_update,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    pause: Callable[[float], None] = time.sleep,
    lock_wait_s: float = LOCK_WAIT_S,
) -> int:
    """server: None asks the one that the list names."""
    args = build_parser().parse_args(arguments)
    try:
        with hold_lock(args.state.with_suffix(".lock")) as held:
            if not held:
                raise RuntimeError(f"another {TOOL_NAME} is running with {args.state}, so this one did nothing; on ned-box it is nn-moved-pages-update.service")

            def tell_put_back(text: str) -> None:
                try:
                    send_message(TOLD_OF_PROBLEMS, f"{TOOL_NAME}: {text}", True)
                except RuntimeError as error:
                    print(f"{TOOL_NAME}: {TOLD_OF_PROBLEMS} couldn't be told: {error}", file=sys.stderr, flush=True)

            folders = PagesFolders(args.pages_folder, args.closed_folder, args.moved_pages_list, with_sign_of_life(run_git), lock_wait_s, tell_put_back)
            update = MovedPagesUpdate(folders, args.state, server=server, send_message=with_sign_of_life(send_message), update_docs=update_docs, now=now)
            loaded_code, last_reasons = LoadedCode(), []
            while True:
                tell_systemd_alive()
                done = update.run_round()
                output = {
                    "output_state": "incomplete" if done.reasons else "up_to_date",
                    "changed": bool(done.copied),
                    "copied": done.copied,
                    "not_copied": done.not_copied,
                    "reasons": done.reasons,
                }
                if args.once:
                    return print_tool_output(TOOL_NAME, output, EXIT_CODES, one_line=True)
                if done.copied or done.reasons != last_reasons:
                    print(json.dumps(output, ensure_ascii=False), flush=True)
                last_reasons = done.reasons
                if loaded_code.is_new_code_ready():
                    replace_this_program(TOOL_NAME)
                pause(LOOK_INTERVAL_S)
    except KeyboardInterrupt:  # Ctrl-C, or systemd's SIGTERM: the next start goes on from the files
        return 0
    except Exception as error:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        reason = " ".join(str(error).split()) or type(error).__name__
        return print_tool_output(TOOL_NAME, {"output_state": "error", "changed": False, "reasons": [reason]}, EXIT_CODES, one_line=True)


def stop_on_sigterm() -> None:
    """Let systemd's stop end the program the way Ctrl-C does."""
    signal.signal(signal.SIGTERM, signal.default_int_handler)


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run python -m nn.pinfo.docs_system.{TOOL_NAME}\n")
    sys.exit(2)
