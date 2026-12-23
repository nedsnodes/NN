"""Check that every named agent running on this machine is connected to Remote Control.

Usage:
    uv run --project ~/NN python -m nn.named_agents.check_named_agents_remote_control

Remote Control is how agents on another machine, and the user's phone, reach a session. named_agent_start turns it on;
this finds a session that has lost it. An agent is running if the tmux session with its name exists. Claude Code
records each session in ~/.claude/sessions/PID.json, where bridgeSessionId is the Remote Control session's ID, or
null when it's disconnected. That field isn't documented, so a Claude Code update may change it.

Output is one JSON object on stdout: output_state "all_connected", "not_connected" (names in not_connected, with
what to do in reasons) or "error". Exit 0, 1 or 2 in that order. It changes nothing.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

TOOL_NAME = "check_named_agents_remote_control"
COMMAND = f"uv run --project ~/NN python -m nn.named_agents.{TOOL_NAME}"
DEFAULT_CONFIG = Path.home() / ".config" / "nn-agents" / "nn-agents.json"
DEFAULT_SESSIONS_FOLDER = Path.home() / ".claude" / "sessions"
EXIT_CODES = {"all_connected": 0, "not_connected": 1}

Runner = Callable[..., subprocess.CompletedProcess]


def list_running_named_agents(config: Path, run: Runner) -> list[str]:
    """The agents in config whose tmux session exists."""
    names = json.loads(config.read_text(encoding="utf-8"))["agents"]
    listed = run(["tmux", "list-sessions", "-F", "#{session_name}"], capture_output=True, text=True, timeout=30)
    if listed.returncode != 0 and "no server running" not in listed.stderr:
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
    running = list_running_named_agents(config, run)
    connected = read_connected_tmux_sessions(sessions_folder) if running else set()
    missing = [name for name in running if name not in connected]
    return {
        "output_state": "not_connected" if missing else "all_connected",
        "connected": [name for name in running if name in connected],
        "not_connected": missing,
        "reasons": [
            f"{name} is running but not on Remote Control. If it started under a minute ago, check again. Otherwise ask it with SendMessage to hand itself "
            f"off (named_agent_park --hand-off), which restarts it with Remote Control on; if it can't, type /remote-control in tmux session {name}."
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
        description="Exit 0 if every named agent running on this machine is on Remote Control, 1 if any isn't, 2 if it could not tell.",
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
