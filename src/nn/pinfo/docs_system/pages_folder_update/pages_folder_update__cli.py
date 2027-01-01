"""The command line of pages_folder_update: runs until it is stopped, or for one round with --once."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

from nn.agent_systems.named_agents.named_agent_message_wake_hook import WakePaths
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.daemon_loop__common import LoadedCode, replace_this_program, tell_systemd_alive, with_sign_of_life
from nn.common.json_file__common import read_JSON_file
from nn.common.nn_agents_config__common import read_nn_agents_config
from nn.common.nn_gdocs_run__common import find_nn_gdocs, run_nn_gdocs
from nn.pinfo.docs_system.comment_thread_sweep.unanswered_comments import find_recipient
from nn.pinfo.docs_system.moved_pages_update.moved_pages_list__common import find_moved_pages_list
from nn.pinfo.docs_system.pages_folder_update.home_files__common import LOCK_WAIT_S, PAGES_WITH_FILE_AS_HOME
from nn.pinfo.docs_system.pages_folder_update.pages_folder_update import TOOL_NAME, PagesFolderUpdate, RunGdocs, RunGit

HOME = Path.home()
LOOK_INTERVAL_S = 5.0
EXIT_CODES = {"up_to_date": 0, "incomplete": 1}
GIT_AUTHOR = ("-c", f"user.name={TOOL_NAME}", "-c", f"user.email={TOOL_NAME}@localhost", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null")


def run_git(arguments: list[str], folder: Path) -> str:
    # A named agent's session names its GitHub App in these, and they would win over -c user.name.
    environment = {name: value for name, value in os.environ.items() if not name.startswith(("GIT_AUTHOR_", "GIT_COMMITTER_"))}
    done = subprocess.run(["git", *GIT_AUTHOR, *arguments], cwd=folder, env=environment, capture_output=True, timeout=120, check=False)
    # Not text=True, which would turn each line end of another kind in a page into \n.
    output, errors = done.stdout.decode("utf-8"), done.stderr.decode("utf-8", "replace")
    if done.returncode != 0:
        raise subprocess.CalledProcessError(done.returncode, done.args, output, errors)
    return output


def send_to_named_agent(recipient: str, text: str, can_wait: bool, sender: str = TOOL_NAME) -> None:
    """Raises RuntimeError if the message isn't delivered."""
    outcome = run_send_named_agent_message(sender, recipient, text, subprocess.run, can_wait=can_wait)
    if not outcome.reached:
        raise RuntimeError(outcome.problem)


def print_json(value: dict[str, Any]) -> None:
    print(json.dumps(value, ensure_ascii=False), flush=True)


def read_user_permission_ids(config: Path) -> frozenset[str]:
    """As list-changes gives them in last_modifying_user.permission_id."""
    if not config.is_file():
        print(f"{TOOL_NAME}: there is no {config}, so nobody is told what the user types", file=sys.stderr, flush=True)
        return frozenset()
    what_to_do = 'give it "human_permission_ids": the list of the user\'s permission IDs, as nn-gdocs probe-doc shows them'
    ids = read_JSON_file(config, dict, what_to_do).get("human_permission_ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(one, str) for one in ids):
        raise ValueError(f"human_permission_ids in {config} isn't a list with at least one text; {what_to_do}")
    return frozenset(ids)


def find_live_recipient(owner: str) -> str:
    return find_recipient(owner, read_nn_agents_config(WakePaths().config)["agents"])


@contextmanager
def hold_update_lock(state_path: Path) -> Iterator[None]:
    """Two of these programs would undo each other's files."""
    state_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with state_path.with_suffix(".lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(
                f"another {TOOL_NAME} is running with the state file {state_path}, so this one did nothing. Leave that one running: on ned-box it is "
                "nn-pages-folder-update.service, and it looks for changes every 20 seconds."
            ) from None
        yield


def build_pages_folder_update_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        prog=TOOL_NAME,
        tool_name=TOOL_NAME,
        description="Keep a folder with the text of every NN page, as TITLE.md, the same as the Google Docs. Runs until it is stopped, and prints one JSON object for each "
        "round that changed or missed something. Exit 0 if it was stopped, or if its round with --once missed nothing; 1 if that round missed a page; 2 if Google or Git did not answer, or it could not go on.",
    )
    parser.add_argument("--account", default="claude", help="The nn-gdocs account (default: %(default)s).")
    parser.add_argument("--pages_folder", type=Path, default=HOME / "NN-pages", help="Where the pages go (default: %(default)s).")
    parser.add_argument(
        "--closed_folder",
        type=Path,
        default=HOME / "NN-closed-pages",
        help="Where test plans and risky cases go, which some agents may not read (default: %(default)s).",
    )
    parser.add_argument(
        "--state",
        type=Path,
        default=HOME / ".local/state/nn-agents/pages_folder_update/state.json",
        help="The JSON file that remembers which version each file has (default: %(default)s). Without it, all pages are exported again.",
    )
    parser.add_argument(
        "--log",
        type=Path,
        default=HOME / ".local/state/NN_logs/pinfo/docs_system/pages_folder_update.jsonl",
        help="Gets one line for each page that was written, with when it changed and when it was written (default: %(default)s).",
    )
    parser.add_argument(
        "--people_config",
        type=Path,
        default=HOME / ".config/nedsnodes/comment-thread-sweep.json",
        help="The JSON file whose human_permission_ids lists the user's Google accounts (default: %(default)s). A page's owner is told what they typed.",
    )
    parser.add_argument(
        "--interval_s",
        type=float,
        default=20.0,
        help="Seconds between two questions to Google (default: %(default)s). In between, it looks every 5 seconds for docs that nn-gdocs changed on this machine.",
    )
    parser.add_argument(
        "--marks_folder",
        type=Path,
        default=HOME / ".local/state/nn-gdocs/doc_writes",
        help="Where nn-gdocs marks each doc that it changed (default: %(default)s).",
    )
    parser.add_argument(
        "--pages_with_file_as_home",
        type=Path,
        default=PAGES_WITH_FILE_AS_HOME,
        help="The JSON file that lists the pages whose home is their file (default: %(default)s). Only page_change changes those.",
    )
    parser.add_argument(
        "--moved_pages_list",
        type=Path,
        default=find_moved_pages_list(),
        help="The JSON file that lists the pages whose home is the page server (default: %(default)s). Only moved_pages_update writes their files.",
    )
    parser.add_argument("--once", action="store_true", help="Do one round, then exit.")
    return parser


def run_pages_folder_update_cli(
    argv: list[str] | None = None,
    run_gdocs: RunGdocs | None = None,
    run_git: RunGit = run_git,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
    send_message: Callable[[str, str, bool], None] = send_to_named_agent,
    find_owner_recipient: Callable[[str], str] = find_live_recipient,
    tell_alive: Callable[[], None] = tell_systemd_alive,
    loaded_code: LoadedCode | None = None,
    replace: Callable[[str], NoReturn] = replace_this_program,
    lock_wait_s: float = LOCK_WAIT_S,
) -> int:
    parser = build_pages_folder_update_parser()
    args = parser.parse_args(argv)
    if not 1 <= args.interval_s <= 3600:
        parser.error("--interval_s must be from 1 to 3600")
    loaded_code = loaded_code or LoadedCode()
    try:
        if run_gdocs is None:
            nn_gdocs = find_nn_gdocs()

            def run_gdocs(arguments: list[str]) -> dict[str, Any]:
                return run_nn_gdocs(arguments, account=args.account, nn_gdocs=nn_gdocs)

        with hold_update_lock(args.state):
            update = PagesFolderUpdate(
                args.pages_folder,
                args.closed_folder,
                args.state,
                args.log,
                run_gdocs=with_sign_of_life(run_gdocs, tell_alive),
                run_git=with_sign_of_life(run_git, tell_alive),
                now=now,
                send_message=with_sign_of_life(send_message, tell_alive),
                marks_folder=args.marks_folder,
                user_permission_ids=read_user_permission_ids(args.people_config),
                find_recipient=find_owner_recipient,
                pause=sleep,
                pages_with_file_as_home=args.pages_with_file_as_home,
                moved_pages_list=args.moved_pages_list,
                lock_wait_s=lock_wait_s,
            )
            seconds_to_question = 0.0
            while True:
                tell_alive()
                asks_google = seconds_to_question <= 0
                done = update.run_round(asks_google=asks_google)
                state = "incomplete" if done.reasons else "up_to_date"
                changed = bool(done.written or done.removed or done.restored)
                output = {
                    "output_state": state,
                    "changed": changed,
                    "written": done.written,
                    "removed": done.removed,
                    "restored": done.restored,
                    "reasons": done.reasons,
                }
                if args.once:
                    return print_tool_output(TOOL_NAME, output if done.knows_changes else {**output, "output_state": "error"}, EXIT_CODES, one_line=True)
                if changed or done.new_failures or (done.reasons and asks_google):
                    print_json(output)
                    if done.reasons:
                        print(f"{TOOL_NAME}: incomplete: {' '.join('; '.join(done.reasons).split())}", file=sys.stderr, flush=True)
                if loaded_code.is_new_code_ready():
                    replace(TOOL_NAME)
                if asks_google:
                    seconds_to_question = args.interval_s
                pause = min(LOOK_INTERVAL_S, seconds_to_question) if args.marks_folder.is_dir() else seconds_to_question
                seconds_to_question -= pause
                sleep(pause)
    except KeyboardInterrupt:  # Ctrl-C, or systemd's SIGTERM: the next start does what this round left
        return 0
    except Exception as error:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        reason = " ".join(str(error).split()) or type(error).__name__
        return print_tool_output(TOOL_NAME, {"output_state": "error", "reasons": [reason]}, EXIT_CODES, one_line=True)


def stop_on_sigterm() -> None:
    """Let systemd's stop end the program the way Ctrl-C does."""
    signal.signal(signal.SIGTERM, signal.default_int_handler)


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run python -m nn.pinfo.docs_system.pages_folder_update\n")
    sys.exit(2)
