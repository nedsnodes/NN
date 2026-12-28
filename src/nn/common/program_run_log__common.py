"""Write down each run of an NN program: when, which program, with which options, who started it, how long it took, its CPU time and its exit code.

src/nn/__init__.py and nn_gdocs/__init__.py start it, so every program that runs as python -m nn.X, imports nn, or is nn-gdocs is logged without
doing anything. A run is two lines in ~/.local/state/NN_logs/tools/program_runs/DATE.jsonl, joined by run: one at the start, one at the end.
A run without a second line was killed, replaced itself with another program, or is still going.
session is the Claude Code session whose agent ran the program, and started_by_run is the run of the program that started this one.

It uses only what Python has loaded or loads in no time, because it runs in every program, and it never stops or changes one: its callers and
log_end drop any error. nn_gdocs can't import nn, so it has a link to this file.
"""

from __future__ import annotations

import atexit
import os
import sys
import time
from _json import encode_basestring_ascii as to_json  # json itself takes 9 ms to load

FOLDER = ".local/state/NN_logs/tools/program_runs"
# For option names too. Shorter than every token shape in git_hook_check, so that no whole token can be in the log. Longer values are mostly texts and IDs.
LONGEST_VALUE = 30
SESSION_VARIABLE = "CLAUDE_CODE_SESSION_ID"  # Claude Code sets it for each command that an agent runs
RUN_VARIABLE = "NN_PROGRAM_RUN"  # "RUN SESSION" of the program that runs, for the programs that it starts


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


def shown_argument(argument: str) -> str:
    """The argument if it is a name, a number or something else short; else only its option and length, because it may be a text or a secret."""
    if is_short(argument):
        return argument
    option, equals, value = argument.partition("=") if argument.startswith("--") else ("", "", argument)
    if not equals or not is_short(option):
        return f"<{len(argument)} characters>"
    return argument if is_short(value) else f"{option}=<{len(value)} characters>"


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


def write_line(fields: str) -> None:
    """Append one line in one write, so that the lines of programs that run at the same time don't mix."""
    now = time.time()
    folder = os.path.join(os.path.expanduser("~"), FOLDER)
    path = os.path.join(folder, time.strftime("%Y-%m-%d.jsonl", time.gmtime(now)))
    line = f'{{"at": "{time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))}", {fields}}}\n'.encode()
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
    try:
        file = os.open(path, flags, 0o600)
    except FileNotFoundError:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        file = os.open(path, flags, 0o600)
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
            cpu = os.times()
            write_line(
                f'"run": "{run}", "seconds": {time.time() - began:.2f}, "cpu_seconds": {cpu.user + cpu.system:.2f}, '
                f'"cpu_seconds_of_children": {cpu.children_user + cpu.children_system:.2f}, "exit_code": {exit_code}'
            )
        except Exception:  # noqa: BLE001, S110 - a program must never fail because of its log
            pass

    sys.exit = exit_and_remember
    atexit.register(log_end)


if __name__ == "__main__":
    sys.stderr.write("program_run_log__common isn't a command: every NN program starts it by itself\n")
    sys.exit(2)
