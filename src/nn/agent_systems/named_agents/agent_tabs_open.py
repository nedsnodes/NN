"""Open an iTerm2 tab on the user's Mac for each agent session as it starts, on the Mac and on ned-box.

Usage:
    uv run --project ~/NN python -m nn.agent_systems.named_agents.agent_tabs_open [--dry-run]

launchd runs it every 10 seconds (nn-follow-agent-tabs.plist). A tab closes by itself when its session ends. The promises are in
agent_systems__contract, section 20.

It asks iTerm2 at most once for each session start, and writes that down before it asks. While the Mac's screen is locked, iTerm2 takes a
request, doesn't answer, and opens the tab when the user is back, so a request that is repeated after a timeout opens a second tab.
"""

from __future__ import annotations

import plistlib
import re
import shlex
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.parsers.expat import ExpatError

from nn import log_unusual_event
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output

TOOL_NAME = "agent_tabs_open"
EXIT_CODES = {"opened": 0, "would_open": 0, "timed_out": 0, "nothing_to_do": 0}
STATE_FOLDER = Path.home() / ".local" / "state" / "nn-agents"
# The user wants no tabs for the agents that test and for the experts. The other names are those of helpers, trials and mini-agents.
NAMES_WITHOUT_TAB = re.compile(r"(fleet-|mini-).*|.*(-park|-trial|_trial|_(test_manager|test_coder|expert)(_\d+)?)")
MAC_TMUX = "/opt/homebrew/bin/tmux"
SESSION_FORMAT = "#S #{session_created}"
LIST_COMMANDS = {
    "mac": [MAC_TMUX, "list-sessions", "-F", SESSION_FORMAT],
    "box": ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "ned-box", f"tmux list-sessions -F '{SESSION_FORMAT}'"],
}
NO_TMUX_SERVER_EXIT_CODE = 1
COMMAND_TIMEOUT_S = 20
TAB_SCRIPT = """with timeout of 5 seconds
  tell application "iTerm2"
    if (count of windows) = 0 then
      create window with default profile command "{command}"
    else
      tell current window to create tab with default profile command "{command}"
    end if
  end tell
end timeout"""
APPLE_EVENT_TIMED_OUT = "(-1712)"

Runner = Callable[..., subprocess.CompletedProcess]


class ListingError(Exception):
    """A machine's sessions can't be listed."""


@dataclass(frozen=True)
class AgentTabsOpenPaths:
    agent_tabs_opened_file: Path = field(default_factory=lambda: STATE_FOLDER / "agent-tabs-opened.txt")
    log_file: Path = field(default_factory=lambda: STATE_FOLDER / "nn-follow-agent-tabs.log")


@dataclass(frozen=True)
class SessionStart:
    machine: str  # a key of LIST_COMMANDS
    name: str
    created: str

    @property
    def line(self) -> str:
        """Its line in agent_tabs_opened_file."""
        return f"{self.machine}:{self.name}:{self.created}"

    @property
    def attach_command(self) -> str:
        attach = f"attach -t ={shlex.quote(self.name)}"
        return f"{MAC_TMUX} {attach}" if self.machine == "mac" else f"/usr/bin/ssh -t ned-box {shlex.quote(f'tmux {attach}')}"


def run_command(command: list[str], run: Runner) -> subprocess.CompletedProcess:
    return run(command, capture_output=True, text=True, timeout=COMMAND_TIMEOUT_S)


def is_screen_locked(run: Runner) -> bool:
    try:
        return plistlib.loads(run_command(["ioreg", "-n", "Root", "-d1", "-a"], run).stdout.encode()).get("IOConsoleLocked") is True
    except (OSError, subprocess.TimeoutExpired, ValueError, ExpatError, AttributeError) as error:
        log_unusual_event("b1d9f3c1bc30f8569f6aa31ce3917ac6", "program_failed", "Whether the Mac's screen is locked can't be read", error)
        return False


def list_session_starts(machine: str, run: Runner) -> list[SessionStart]:
    try:
        done = run_command(LIST_COMMANDS[machine], run)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ListingError(f"{type(error).__name__}: {error}") from error
    if done.returncode not in (0, NO_TMUX_SERVER_EXIT_CODE):
        raise ListingError(f"exit {done.returncode}: {done.stderr.strip()}")
    lines = done.stdout.splitlines() if done.returncode == 0 else []
    return [SessionStart(machine, name, created) for name, _, created in (line.rpartition(" ") for line in lines)]


def ask_for_tab(start: SessionStart, run: Runner) -> tuple[str, str]:
    """Ask iTerm2 for the tab. Return "opened", "timed_out" or "error", and what osascript said. Raises OSError if osascript can't be started."""
    command = start.attach_command.replace("\\", "\\\\").replace('"', '\\"')
    try:
        done = run_command(["osascript", "-e", TAB_SCRIPT.format(command=command)], run)
    except subprocess.TimeoutExpired as error:
        return "timed_out", str(error)
    if done.returncode == 0:
        return "opened", ""
    return "timed_out" if APPLE_EVENT_TIMED_OUT in done.stderr else "error", done.stderr.strip()


def save_starts(file: Path, lines: list[str]) -> None:
    write_file_atomically(file, "".join(f"{line}\n" for line in lines), 0o600)


def open_agent_tabs(file: Path, run: Runner, output: dict[str, Any]) -> None:
    """Open the tabs that are due, or with a dry run only plan them, and put that into output."""
    if run_command(["pgrep", "-q", "-x", "iTerm2"], run).returncode != 0 or is_screen_locked(run):
        return
    saved = file.read_text(encoding="utf-8").splitlines() if file.exists() else []
    starts, unlisted = [], []
    for machine in LIST_COMMANDS:
        try:
            starts += list_session_starts(machine, run)
        except ListingError as error:
            unlisted.append(machine)
            output["warnings"].append(f"the sessions on {'the Mac' if machine == 'mac' else 'ned-box'} can't be listed: {error}")
    listed = {start.line for start in starts}
    known = [line for line in saved if line in listed or line.partition(":")[0] in unlisted]
    due = [start for start in starts if start.line not in known and not NAMES_WITHOUT_TAB.fullmatch(start.name)]
    if output["dry_run"]:
        output["planned_actions"] = [f"open a tab for {start.name}: {start.attach_command}" for start in due]
        if due:
            output.update(output_state="would_open", changed=True)
        return
    if known != saved:
        save_starts(file, known)
    for start in due:
        save_starts(file, [*known, start.line])
        try:
            output["output_state"], problem = ask_for_tab(start, run)
            output["changed"] = True
        except OSError as error:
            output["output_state"], problem = "error", f"{type(error).__name__}: {error}"
        if output["output_state"] == "error":
            save_starts(file, known)
            output["reasons"].append(f"iTerm2 couldn't be asked for a tab for {start.name}, and the next run tries again: {problem}")
            return
        known.append(start.line)
        output[output["output_state"]].append(start.name)
        if output["output_state"] == "timed_out":
            output["reasons"].append(
                f"iTerm2 didn't answer the request for a tab for {start.name}. It may open the tab later, so it isn't asked again. "
                "If no tab comes, open it by hand: " + start.attach_command
            )
            return


def log_problems(log_file: Path, problems: list[str]) -> None:
    """Add a run's problems to the log as one line, unless its last line says the same."""
    text = " ".join(" | ".join(problems).split())
    lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines() if log_file.exists() else []
    time = f"{datetime.now(UTC).astimezone():%Y-%m-%d %H:%M:%S} "
    if text and (not lines or lines[-1][len(time) :] != text):
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with log_file.open("a", encoding="utf-8") as log:
            log.write(f"{time}{text}\n")


def main(arguments: Sequence[str] | None = None, paths: AgentTabsOpenPaths | None = None, run: Runner = subprocess.run) -> int:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=f"uv run --project ~/NN python -m nn.agent_systems.named_agents.{TOOL_NAME}",
        description="Open an iTerm2 tab on this Mac for each agent session that has started on the Mac or on ned-box, once for each start. "
        "Exit 0 if all went well, also if there was nothing to do, or if iTerm2 didn't answer in time and may open the tab later; "
        "2 if something failed: see reasons.",
    )
    parser.add_argument("--dry-run", action="store_true", help="only show which tabs would be opened; ask iTerm2 for nothing and write nothing")
    options = parser.parse_args(arguments)
    paths = paths or AgentTabsOpenPaths()
    output: dict[str, Any] = {"output_state": "nothing_to_do", "dry_run": options.dry_run, "changed": False, "opened": [], "timed_out": []}
    output |= {"reasons": [], "warnings": []} | ({"planned_actions": []} if options.dry_run else {})
    try:
        open_agent_tabs(paths.agent_tabs_opened_file, run, output)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output["output_state"] = "error"
        output["reasons"].append(f"the run stopped partway: {type(error).__name__}: {error}")
    if not options.dry_run:
        try:
            log_problems(paths.log_file, output["reasons"] + output["warnings"])
        except OSError as error:
            output["warnings"].append(f"{paths.log_file} can't be written: {error}")
    return print_tool_output(TOOL_NAME, output, EXIT_CODES, one_line=True)


if __name__ == "__main__":
    sys.exit(main())
