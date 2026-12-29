"""Check that every named agent running on ned-box is connected to Remote Control.

Usage:
    uv run --project ~/NN python -m nn.agent_systems.named_agents.check_named_agents_remote_control

Remote Control is how agents on another machine, and the user's phone, reach a session. named_agent_start turns it on, and
named_agents_reconnect_and_continue turns it on again where it was lost; this finds a session where it is still off. An agent is
running if the tmux session with its name exists. Claude Code records each session in ~/.claude/sessions/PID.json, where
bridgeSessionId is the Remote Control session's ID, or null when it's disconnected. That field isn't documented, so a Claude Code
update may change it. It reads /proc, so it runs on Linux only.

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

from nn.agent_systems.named_agents import named_agents_reconnect_and_continue
from nn.agent_systems.named_agents.named_agent_park import NAMED_AGENT_PARK_COMMAND
from nn.common.nn_agents_config__common import nn_agents_config_path, read_nn_agents_config

TOOL_NAME = "check_named_agents_remote_control"
COMMAND = f"uv run --project ~/NN python -m nn.agent_systems.named_agents.{TOOL_NAME}"
DEFAULT_CONFIG = nn_agents_config_path()
DEFAULT_SESSIONS_FOLDER = Path.home() / ".claude" / "sessions"
INSTRUCTIONS_SUFFIX = "__instructions.md"
RECONNECT_UNIT = "nn-named-agents-reconnect-and-continue"
EXIT_CODES = {"all_connected": 0, "not_connected": 1}
# What tmux prints when its server has stopped, and when it hasn't run since the last reboot.
NO_TMUX_SERVER = ("no server running", "No such file or directory")

Runner = Callable[..., subprocess.CompletedProcess]


def list_running_named_agents(names: Iterable[str], run: Runner) -> list[str]:
    """The named agents whose tmux session exists."""
    listed = run(["tmux", "list-sessions", "-F", "#{session_name}"], capture_output=True, text=True, timeout=30)
    if listed.returncode != 0 and not any(sign in listed.stderr for sign in NO_TMUX_SERVER):
        raise RuntimeError(f"tmux list-sessions exited {listed.returncode}: {listed.stderr.strip()}")
    return sorted(set(names) & set(listed.stdout.splitlines()))


def read_process_start(pid: int, proc: Path) -> str | None:
    """The process's start time as Linux counts it, or None if it isn't running; a reused PID has a different one."""
    try:
        stat = (proc / str(pid) / "stat").read_text(encoding="utf-8")
    except (FileNotFoundError, ProcessLookupError):
        return None
    return stat.rpartition(")")[2].split()[19]  # field 22; the name in field 2 may hold spaces


def read_connected_tmux_sessions(sessions_folder: Path, proc: Path) -> set[str]:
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
        started = read_process_start(session.get("pid"), proc)
        if session.get("bridgeSessionId") and started is not None and started == session.get("procStart"):
            connected.add(str(session.get("tmux") or "").split(":")[0])
    return connected


def describe_reconnecting(name: str, agents: dict[str, dict[str, Any]]) -> str:
    """What to do about an agent without Remote Control, the cheapest first."""
    account = agents.get(name, {}).get("github_account", "GITHUB_ACCOUNT")
    hand_off = f"{NAMED_AGENT_PARK_COMMAND} {name} {account} --hand-off"
    steps = [
        f"type /remote-control in {name}'s terminal: tmux attach -t '={name}'",
        f"only if that fails, ask {name} to hand off, which turns Remote Control on but costs a whole new start: {hand_off}",
    ]
    if name in agents:  # the program looks after no others
        steps[:0] = [
            f"wait two minutes and run this check again: {named_agents_reconnect_and_continue.TOOL_NAME} runs every minute and connects it",
            f"if {name} is still listed, read why in the field waiting of that program's last runs: journalctl --user -u {RECONNECT_UNIT} -n 20 -o cat",
        ]
    return "\n".join([f"{name} is running but not on Remote Control. Do these in order until it is:", *(f"{n}. {step}" for n, step in enumerate(steps, 1))])


def check_named_agents_remote_control(config: Path, sessions_folder: Path, proc: Path, run: Runner) -> dict[str, Any]:
    if not proc.is_dir():
        raise RuntimeError(f"this check reads {proc}, so run it on ned-box")
    agents = read_nn_agents_config(config)["agents"]
    # An agent has an instructions file here before it is added to the config.
    instructed = {file.name.removesuffix(INSTRUCTIONS_SUFFIX) for file in config.parent.glob(f"*{INSTRUCTIONS_SUFFIX}")}
    running = list_running_named_agents({*agents, *instructed}, run)
    connected = read_connected_tmux_sessions(sessions_folder, proc) if running else set()
    missing = [name for name in running if name not in connected]
    return {
        "output_state": "not_connected" if missing else "all_connected",
        "connected": [name for name in running if name in connected],
        "not_connected": missing,
        "reasons": [describe_reconnecting(name, agents) for name in missing],
    }


def main(
    arguments: Sequence[str],
    config: Path = DEFAULT_CONFIG,
    sessions_folder: Path = DEFAULT_SESSIONS_FOLDER,
    proc: Path = Path("/proc"),
    run: Runner = subprocess.run,
) -> int:
    argparse.ArgumentParser(
        prog=COMMAND,
        description="Exit 0 if every named agent running on ned-box is on Remote Control, 1 if any isn't, 2 if it could not tell.",
    ).parse_args(arguments)
    try:
        output = check_named_agents_remote_control(config, sessions_folder, proc, run)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output = {"output_state": "error", "reasons": [f"{type(error).__name__}: {error}"]}
    print(json.dumps(output, indent=2))
    for reason in output["reasons"]:
        print(f"{TOOL_NAME}: {' '.join(reason.split())}", file=sys.stderr)
    return EXIT_CODES.get(output["output_state"], 2)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
