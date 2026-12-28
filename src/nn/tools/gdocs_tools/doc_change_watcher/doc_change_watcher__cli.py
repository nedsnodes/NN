"""The command line of doc_change_watcher: runs until it is stopped, or for one round with --once."""

from __future__ import annotations

import argparse
import fcntl
import json
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.daemon_loop__common import LoadedCode, replace_this_program, tell_systemd_alive, with_sign_of_life
from nn.pinfo.docs_system.docs_export.docs_export import resolve_nn_gdocs_bin
from nn.tools.gdocs_tools.doc_change_watcher.doc_change_watcher import TOOL_NAME, CommandResult, CommandRunner, DocChangeWatcher, WatcherStateError

DEFAULT_STATE_PATH = Path.home() / ".local" / "state" / "nn-agents" / "doc_change_watcher" / "state.json"


def run_subprocess(command: list[str], *, timeout_s: float) -> CommandResult:
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout_s, check=False)


def send_to_named_agent(recipient: str, text: str) -> None:
    """Raises RuntimeError if the message isn't delivered."""
    outcome = run_send_named_agent_message(TOOL_NAME, recipient, text, subprocess.run)
    if not outcome.reached:
        raise RuntimeError(outcome.problem)


def print_json(value: dict[str, Any]) -> None:
    print(json.dumps(value, ensure_ascii=False), flush=True)


@contextmanager
def hold_watcher_lock(state_path: Path) -> Iterator[None]:
    """Two watchers would overwrite each other's state."""
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock = state_path.with_suffix(".lock").open("w")
    except OSError as error:
        raise WatcherStateError(f"can't write beside the state file {state_path} ({type(error).__name__}: {error}). No check was run.") from error
    with lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise WatcherStateError(
                f"another {TOOL_NAME} is running with the state file {state_path}, so this one did nothing. Leave that one running. "
                "On ned-box it is nn-doc-change-watcher.service; to restart it, run systemctl --user restart nn-doc-change-watcher.service."
            ) from None
        yield


def build_doc_change_watcher_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=TOOL_NAME,
        description="Watch which Google Docs change, and run link_doc_names and comment_thread_sweep on each NN doc once it has been quiet for 2 minutes. Runs until it is "
        "stopped, and prints one JSON object for each run of the checks. Exit 0 if it was stopped, or finished its round with --once; 2 if it could not go on.",
        allow_abbrev=False,
    )
    parser.add_argument("--account", default="claude", help="The nn-gdocs account (default: %(default)s).")
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE_PATH, help="The JSON file that remembers where it stopped (default: %(default)s).")
    parser.add_argument("--interval_s", type=float, default=10.0, help="Seconds between two looks at Drive's changes (default: %(default)s).")
    parser.add_argument("--nn-gdocs-bin", help="Path to nn-gdocs (default: NN_GDOCS_BIN or the local venv).")
    parser.add_argument("--once", action="store_true", help="Do one round, then exit.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Do one round and print what the checks would write and whom they would tell, without writing, saving the state or sending a message. Works beside a running watcher.",
    )
    return parser


def run_doc_change_watcher_cli(
    argv: list[str] | None = None,
    run_command: CommandRunner = run_subprocess,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
    send_message: Callable[[str, str], None] = send_to_named_agent,
    tell_alive: Callable[[], None] = tell_systemd_alive,
    loaded_code: LoadedCode | None = None,
    replace: Callable[[str], NoReturn] = replace_this_program,
) -> int:
    parser = build_doc_change_watcher_parser()
    args = parser.parse_args(argv)
    if not 1 <= args.interval_s <= 3600:
        parser.error("--interval_s must be from 1 to 3600")
    loaded_code = loaded_code or LoadedCode()
    try:
        with nullcontext() if args.dry_run else hold_watcher_lock(args.state):
            nn_gdocs = [resolve_nn_gdocs_bin(args.nn_gdocs_bin), "--account", args.account]
            watcher = DocChangeWatcher(
                nn_gdocs,
                args.account,
                args.state,
                run_command=with_sign_of_life(run_command, tell_alive),
                now=now,
                send_message=with_sign_of_life(send_message, tell_alive),
                report=print_json,
                dry_run=args.dry_run,
            )
            try:
                while True:
                    tell_alive()
                    watcher.run_round()
                    if args.once or args.dry_run:
                        break
                    if loaded_code.is_new_code_ready():
                        replace(TOOL_NAME)  # run_round has saved the state
                    sleep(args.interval_s)
            except KeyboardInterrupt:  # Ctrl-C, or systemd's SIGTERM: a check that was running is stopped, and its docs are still due
                watcher.save()
    except Exception as error:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        reason = " ".join(str(error).split()) or type(error).__name__
        print(f"{TOOL_NAME}: {reason}", file=sys.stderr)
        print_json({"output_state": "error", "reasons": [reason]})
        return 2
    return 0


def stop_on_sigterm() -> None:
    """Let systemd's stop end the program the way Ctrl-C does."""
    signal.signal(signal.SIGTERM, signal.default_int_handler)


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run python -m nn.tools.gdocs_tools.doc_change_watcher\n")
    sys.exit(2)
