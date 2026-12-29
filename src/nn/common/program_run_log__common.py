"""Write down each run of an NN program: when, which program, with which options, who started it, how long it took, its CPU time and how it ended.

src/nn/__init__.py and nn_gdocs/__init__.py start it, so every program that runs as python -m nn.X, imports nn, or is nn-gdocs is logged without
doing anything. A run is two lines in ~/.local/state/NN_logs/tools/program_runs/DATE.jsonl, joined by run: one at the start, one at the end.
A run without a second line was killed, replaced itself with another program, or is still going.
session is the Claude Code session whose agent ran the program, and started_by_run is the run of the program that started this one.

log_unusual_event writes another log, of the places in the code that shouldn't be reached. Import it from nn or nn_gdocs, whose __init__.py hands
out a function that does nothing if this file can't be loaded.

It uses only what Python has loaded or loads in no time, because it runs in every program, and it never stops or changes one: the callers of
log_this_run, log_end and log_unusual_event drop any error. nn_gdocs can't import nn, so it has a link to this file.
"""

from __future__ import annotations

import atexit
import os
import sys
import time
from _json import encode_basestring_ascii as to_json  # json itself takes 9 ms to load

FOLDER = ".local/state/NN_logs/tools/program_runs"
EVENTS_FOLDER = ".local/state/NN_logs/tools/unusual_events"
# For option names too. Shorter than every token shape in git_hook_check, so that no whole token can be in the log. Longer values are mostly texts and IDs.
LONGEST_VALUE = 30
SESSION_VARIABLE = "CLAUDE_CODE_SESSION_ID"  # Claude Code sets it for each command that an agent runs
RUN_VARIABLE = "NN_PROGRAM_RUN"  # "RUN SESSION" of the program that runs, for the programs that it starts
PYTHON_LIBRARY = os.path.dirname(os.__file__) + "/"

_this_run = {"program": "", "run": ""}  # empty if this process isn't logged
_last_output_state: list[object] = []


def split_command_line(command_line: list[str]) -> tuple[str, list[str]] | None:
    """The program and its arguments, from Python's own command line; None for python -c, a script on stdin, or an interactive Python."""
    rest = command_line[1:]
    while rest and rest[0].startswith("-"):
        option = rest.pop(0)
        if option == "--":
            break
        if option == "-":
            return None
        if option.startswith("--"):
            continue
        # Short options can stand together, as in -Bm, and the first that takes a value has all that follows it, or else the next argument.
        letters = option[1:]
        at = next((place for place, letter in enumerate(letters) if letter in "cmWX"), None)
        if at is None:
            continue
        value = letters[at + 1 :] or (rest.pop(0) if rest else "")
        if letters[at] == "c" or (letters[at] == "m" and not value):
            return None
        if letters[at] == "m":
            return value.removesuffix(".__main__"), rest
    return (os.path.basename(rest[0]), rest[1:]) if rest else None


def is_short(text: str) -> bool:
    return len(text) <= LONGEST_VALUE and not any(character.isspace() for character in text)


def shown_value(text: str) -> str:
    return text if is_short(text) else f"<{len(text)} characters>"


def shown_argument(argument: str) -> str:
    """The argument if it is a name, a number or something else short; else only its option and length, because it may be a text or a secret."""
    if is_short(argument):
        return argument
    option, equals, value = argument.partition("=") if argument.startswith("--") else ("", "", argument)
    if not equals or not is_short(option):
        return shown_value(argument)
    return f"{option}={shown_value(value)}"


def who_started_it() -> str:
    """The named agent in whose session the program runs, or else the systemd unit, or else nothing."""
    if agent := os.environ.get("NN_AGENT_NAME"):
        return agent
    try:
        with open("/proc/self/cgroup", encoding="utf-8") as file:
            return file.read().strip().rpartition("/")[2]
    except OSError:  # a Mac has no such file
        return ""


def checkout_of_the_code() -> str:
    """The checkout whose code runs. It marks what isn't NN's real use: runs in ~/NN-test, and an agent trying its own branch."""
    return __file__.partition("/src/")[0]


def find_starting_run(session: str) -> str:
    """The run of the program that started this one, or "". A program can leave an agent running, whose programs inherit the variable but have
    another session, so a run of another session doesn't count."""
    run, _, its_session = os.environ.get(RUN_VARIABLE, "").partition(" ")
    return run if its_session == session else ""


def write_line(fields: str, *, log_folder: str = FOLDER, folder_mode: int = 0o700, file_mode: int = 0o600) -> None:
    """Append one line in one write, so that the lines of programs that run at the same time don't mix. The modes are for a new folder and file."""
    now = time.time()
    folder = os.path.join(os.path.expanduser("~"), log_folder)
    path = os.path.join(folder, time.strftime("%Y-%m-%d.jsonl", time.gmtime(now)))
    line = f'{{"at": "{time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))}", {fields}}}\n'.encode()
    flags = os.O_WRONLY | os.O_APPEND
    try:
        file = os.open(path, flags)
    except FileNotFoundError:
        if not os.path.isdir(folder):
            os.makedirs(folder, exist_ok=True)
            os.chmod(folder, folder_mode)  # the mode that makedirs and open take is cut by the umask
        file = os.open(path, flags | os.O_CREAT, file_mode)
        os.fchmod(file, file_mode)
    try:
        os.write(file, line)
    finally:
        os.close(file)


def log_this_run() -> None:
    """Write the first line now, and the second when Python ends. The callers catch every error, as they must for a broken file anyway."""
    program = None if "PYTEST_VERSION" in os.environ else split_command_line(sys.orig_argv)
    if program is None:
        return
    name, arguments = program
    began = time.time()
    run = f"{int(began * 1000)}-{os.getpid()}"
    session = os.environ.get(SESSION_VARIABLE, "")
    shown = ", ".join(to_json(shown_argument(argument)) for argument in arguments)
    write_line(
        f'"run": "{run}", "program": {to_json(name)}, "arguments": [{shown}], "started_by": {to_json(who_started_it())}, '
        f'"checkout": {to_json(checkout_of_the_code())}, "session": {to_json(session)}, "started_by_run": {to_json(find_starting_run(session))}'
    )
    os.environ[RUN_VARIABLE] = f"{run} {session}"
    _this_run.update(program=name, run=run)
    plain_exit = sys.exit
    codes: list[object] = []

    def exit_and_remember(code: object = None, /) -> None:
        codes.append(code)
        plain_exit(code)

    def log_end() -> None:
        try:
            if uncaught := getattr(sys, "last_value", None):
                exit_code = "130" if isinstance(uncaught, KeyboardInterrupt) else "1"
            elif not codes:  # Python doesn't say which code a raise SystemExit had, so programs end with sys.exit
                exit_code = "null"
            else:
                code = codes[-1]
                exit_code = "0" if code is None else str(code % 256) if isinstance(code, int) else "1"  # % 256 as the shell sees it
            output_state = to_json(shown_value(str(_last_output_state[0]))) if _last_output_state else "null"
            cpu = os.times()
            write_line(
                f'"run": "{run}", "seconds": {time.time() - began:.2f}, "cpu_seconds": {cpu.user + cpu.system:.2f}, '
                f'"cpu_seconds_of_children": {cpu.children_user + cpu.children_system:.2f}, "exit_code": {exit_code}, "output_state": {output_state}'
            )
        except Exception:  # noqa: BLE001, S110 - a program must never fail because of its log
            pass

    sys.exit = exit_and_remember
    atexit.register(log_end)


def log_output_state(state: object) -> None:
    """Note the output_state that the program has printed, for the last line of its run."""
    _last_output_state[:] = [state]


def shown_path(path: str) -> str:
    return path.removeprefix(checkout_of_the_code() + "/")


def find_error_line(error: BaseException) -> str:
    """FILE:LINE of the last line of our own code that the error passed through, or, without one, of the last line outside every library."""
    own_code = checkout_of_the_code() + "/src/"
    found = ""
    found_in_own_code = False
    step = error.__traceback__
    while step:
        path = step.tb_frame.f_code.co_filename
        is_library = path.startswith((PYTHON_LIBRARY, "<")) or "/.venv/" in path or "/site-packages/" in path
        is_own_code = path.startswith(own_code)
        if not is_library and (is_own_code or not found_in_own_code):
            found, found_in_own_code = f"{shown_path(path)}:{step.tb_lineno}", is_own_code
        step = step.tb_next
    return found


def log_unusual_event(place_id: str, kind: str, message: str, /, error: BaseException | None = None, **values: object) -> None:
    """Log that the code reached a place that it shouldn't, or dropped an error. It never raises.

    place_id: 32 hexadecimal characters from python3 -c 'import secrets; print(secrets.token_hex(16))', new for each place.
    kind: "unexpected" if we believe that this never happens; "warning" if it can happen, but someone should know when it does.
    message: always the same text for one place. What differs goes into the values, and never a secret, because a short value is logged as it is.
    """
    try:
        if "PYTEST_VERSION" in os.environ:
            return
        caller = sys._getframe(1)
        shown = ", ".join(f"{to_json(name)}: {to_json(shown_value(str(value)))}" for name, value in values.items())
        write_line(
            f'"id": {to_json(place_id)}, "kind": {to_json(kind)}, "message": {to_json(message)}, "values": {{{shown}}}, '
            f'"error": {to_json(type(error).__name__ if error else "")}, "error_at": {to_json(find_error_line(error) if error else "")}, '
            f'"program": {to_json(_this_run["program"])}, "run": {to_json(_this_run["run"])}, '
            f'"session": {to_json(os.environ.get(SESSION_VARIABLE, ""))}, "checkout": {to_json(checkout_of_the_code())}, '
            f'"file": {to_json(shown_path(caller.f_code.co_filename))}, "function": {to_json(caller.f_code.co_name)}, "line": {caller.f_lineno}',
            log_folder=EVENTS_FOLDER,
            folder_mode=0o755,
            file_mode=0o644,
        )
    except Exception:  # noqa: BLE001, S110 - a program must never fail because of its log
        pass


if __name__ == "__main__":
    sys.stderr.write("program_run_log__common isn't a command: every NN program starts it by itself\n")
    sys.exit(2)
