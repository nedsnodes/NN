"""What every NN daemon that systemd runs needs in its loop: a sign of life, and a fresh start when its code changed.

Sign of life: tell_systemd_alive, each time around the loop and, through with_sign_of_life, before and after each program
that the daemon runs. The service's WatchdogSec must be longer than the longest single thing that the daemon waits for:
without a sign for that long, systemd stops the daemon and starts it again.

New code: ask LoadedCode.is_new_code_ready between two pieces of work and, if it says yes, call replace_this_program.
The process ID stays the same, so systemd counts no restart.

The .service file starts .venv/bin/python itself, not uv run: the watchdog and the signs of life are for the service's main
process, which would be uv. maintenance__contract, section 23, has the promises.
"""

from __future__ import annotations

import os
import socket
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import NoReturn

from nn.common.program_run_log__common import RUN_VARIABLE

SOURCE_FOLDER = Path(__file__).resolve().parents[2]  # src/ of the checkout that this program runs from
LOOK_INTERVAL_S = 60.0
LOADING_TIME_S = 20.0  # a daemon has loaded its code within this time, also on a busy ned-box

FileTimes = dict[Path, int | None]  # None: the file is gone


def tell_systemd_alive() -> None:
    """Does nothing if systemd didn't start this program, or if systemd can't be reached."""
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify:
            notify.setblocking(False)
            notify.sendto(b"WATCHDOG=1", "\0" + address[1:] if address.startswith("@") else address)
    except OSError as error:
        print(f"daemon_loop: couldn't tell systemd that this program is alive: {error}", file=sys.stderr, flush=True)


def with_sign_of_life[**P, R](function: Callable[P, R], tell_alive: Callable[[], None] = tell_systemd_alive) -> Callable[P, R]:
    """The same function, with a sign of life before and after each call."""

    def call(*args: P.args, **kwargs: P.kwargs) -> R:
        tell_alive()
        try:
            return function(*args, **kwargs)
        finally:
            tell_alive()

    return call


def list_loaded_files() -> set[Path]:
    """The files in this checkout's src/ from which this program has loaded its modules."""
    files = (getattr(module, "__file__", None) for module in list(sys.modules.values()))
    return {path for file in files if file and (path := Path(file)).is_relative_to(SOURCE_FOLDER)}


def read_file_time(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return None


class LoadedCode:
    """Make one when the daemon starts, after its imports."""

    def __init__(self, list_files: Callable[[], set[Path]] = list_loaded_files, now: Callable[[], float] = time.time) -> None:
        self._list_files = list_files
        self._now = now
        self._last_look = now()
        self._loaded = {path: self._read_loaded_time(path) for path in list_files()}
        self._seen = self._loaded

    def _read_loaded_time(self, path: Path) -> int | None:
        """None if the file changed while this program was loading, because the older text may be the one that was loaded."""
        changed = read_file_time(path)
        if changed is not None and 0 <= self._now() - changed / 1e9 < LOADING_TIME_S:
            return None
        return changed

    def is_new_code_ready(self) -> bool:
        """Whether a loaded file was changed, moved or deleted, and all are as they were a look ago, so that a git pull has ended.

        Looks at most once in LOOK_INTERVAL_S, and says no in between."""
        if self._now() - self._last_look < LOOK_INTERVAL_S:
            return False
        self._last_look = self._now()
        for path in self._list_files() - self._loaded.keys():  # loaded since the last look
            self._loaded[path] = self._read_loaded_time(path)
        before, self._seen = self._seen, {path: read_file_time(path) for path in self._loaded}
        return self._seen != self._loaded and self._seen == before


def build_replacement(command_line: list[str], environment: Mapping[str, str]) -> tuple[list[str], dict[str, str]]:
    """The command and environment of a fresh copy. Without RUN_VARIABLE, or the log of program runs would say that the old copy started the new one."""
    return [sys.executable, *command_line[1:]], {name: value for name, value in environment.items() if name != RUN_VARIABLE}


def replace_this_program(name: str) -> NoReturn:
    """Start this program's command afresh in the same process. Files that Python opened are closed, so its locks are free; no finally block runs."""
    print(f"{name}: its code changed, so it starts afresh", file=sys.stderr, flush=True)
    sys.stdout.flush()
    command, environment = build_replacement(sys.orig_argv, os.environ)
    os.execve(command[0], command, environment)
