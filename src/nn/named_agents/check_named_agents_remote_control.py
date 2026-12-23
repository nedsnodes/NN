"""Check that every named agent running on ned-box is connected to Remote Control.

Usage:
    uv run --project ~/NN python -m nn.named_agents.check_named_agents_remote_control

Remote Control is how agents on another machine, and the user's phone, reach a session. named_agent_start turns it on;
this finds a session that has lost it. An agent is running if the tmux session with its name exists. Claude Code
records each session in ~/.claude/sessions/PID.json, where bridgeSessionId is the Remote Control session's ID, or
null when it's disconnected. It reads /proc, so it runs on Linux only. That field isn't documented, so a Claude Code update may change it.

Output is one JSON object on stdout: output_state "all_connected", "not_connected" (names in not_connected, with
what to do in reasons) or "error". Exit 0, 1 or 2 in that order. It changes nothing.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from nn.named_agents.named_agent_park import NAMED_AGENT_PARK_COMMAND

TOOL_NAME = "check_named_agents_remote_control"
COMMAND = f"uv run --project ~/NN python -m nn.named_agents.{TOOL_NAME}"
DEFAULT_CONFIG = Path.home() / ".config" / "nn-agents" / "nn-agents.json"
DEFAULT_SESSIONS_FOLDER = Path.home() / ".claude" / "sessions"
EXIT_CODES = {"all_connected": 0, "not_connected": 1}
# What tmux prints when its server has stopped, and when it hasn't run since the last reboot.
NO_TMUX_SERVER = ("no server running", "No such file or directory")

Runner = Callable[..., subprocess.CompletedProcess]


def list_running_named_agents(names: Iterable[str], run: Runner) -> list[str]:
    """The named agents whose tmux session exists."""
    listed = run(["tmux", "list-sessions", "-F", "#{session_name}"], capture_output=True, text=True, timeout=30)
    if listed.returncode != 0 and not any(sign in listed.stderr for sign in NO_TMUX_SERVER):
        raise RuntimeError(f"tmux list-sessions exited {listed.returncode}: {listed.stderr.strip()}")
    return sorted(set(names) & set(listed.stdout.split()))


def read_process_start(pid: int) -> str | None:
    """The process's start time as Linux counts it, or None if it isn't running; a reused PID has a different one."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except (FileNotFoundError, ProcessLookupError):
        return None
    return stat.rpartition(")")[2].split()[19]  # field 22; the name in field 2 may hold spaces


def read_connected_tmux_sessions(sessions_folder: Path) -> set[str]:
    """The tmux sessions holding a Claude Code session that is connected to Remote Control."""
    if not sessions_folder.is_dir():
        raise RuntimeError(f"no folder {sessions_folder}, where Claude Code recorded its sessions")
    connected: set[str] = set()
    for file in sessions_folder.glob("*.json"):
        try:
            session = json.loads(file.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):  # the session ended, or is writing its file, right now
            continue
        # "tmux" is "SESSION_NAME:@WINDOW.%PANE". A crash can leave a file behind, so its process must still be the same one.
        if session.get("bridgeSessionId") and read_process_start(session.get("pid")) == session.get("procStart"):
            connected.add(str(session.get("tmux") or "").split(":")[0])
    return connected


def check_named_agents_remote_control(config: Path, sessions_folder: Path, run: Runner) -> dict[str, Any]:
    if not Path("/proc/self/stat").exists():
        raise RuntimeError("this check reads /proc, so run it on ned-box")
    agents = json.loads(config.read_text(encoding="utf-8"))["agents"]
    running = list_running_named_agents(agents, run)
    connected = read_connected_tmux_sessions(sessions_folder) if running else set()
    missing = [name for name in running if name not in connected]
    return {
        "output_state": "not_connected" if missing else "all_connected",
        "connected": [name for name in running if name in connected],
        "not_connected": missing,
        "reasons": [
            f"{name} is running but not on Remote Control. Run this check again first, and act only if {name} is still listed.\n"
            f"If {name} answers SendMessage, ask it to save its checkpoint and restart itself, which turns Remote Control on: "
            f"{NAMED_AGENT_PARK_COMMAND} {name} {agents[name].get('github_account', 'GITHUB_ACCOUNT')} --hand-off\n"
            f"If it can't, type /remote-control in its terminal: tmux attach -t {name}"
            for name in missing
        ],
    }


def main(
    arguments: Sequence[str],
    config: Path = DEFAULT_CONFIG,
    sessions_folder: Path = DEFAULT_SESSIONS_FOLDER,
    run: Runner = subprocess.run,
) -> int:
    argparse.ArgumentParser(
        prog=COMMAND,
        description="Exit 0 if every named agent running on ned-box is on Remote Control, 1 if any isn't, 2 if it could not tell.",
    ).parse_args(arguments)
    try:
        output = check_named_agents_remote_control(config, sessions_folder, run)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output = {"output_state": "error", "reasons": [f"{type(error).__name__}: {error}"]}
    print(json.dumps(output, indent=2))
    for reason in output["reasons"]:
        print(f"{TOOL_NAME}: {' '.join(reason.split())}", file=sys.stderr)
    return EXIT_CODES.get(output["output_state"], 2)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
