"""What named_agent_start and named_agent_park share: how a park helper starts and is ended, and when a reopened session parks by itself.

The helper is named_agent_park running in a tmux session of its own. named_agent_park starts one when NAME runs it. named_agent_start
starts one when it reopens a coder's parked session, which then needs neither the command nor a session handoff note to park again:
the automatic park (agent_systems__contract, section 3).

It is a helper of named_agent_start and named_agent_park, not a command.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_context_handoff_hook import (
    AUTOMATIC_PARK_SESSION_SUFFIX,
    PARK_SESSION_SUFFIX,
    QUIET_PARK_SESSION_SUFFIX,
    is_coder,
)
from nn.agent_systems.named_agents.named_agent_session_record import SessionPlan

NAMED_AGENT_PARK_MODULE = "nn.agent_systems.named_agents.named_agent_park"
NAMED_AGENT_PARK_HELPER_FLAG = "--inside-helper"
# How long a parked agent's session stays open for the next message. nn-agents.json's park_quiet_wait_s overrides it.
NAMED_AGENT_PARK_QUIET_WAIT_S = 600
NAMED_AGENT_PARK_QUIET_WAIT_CONFIG_KEY = "park_quiet_wait_s"
NAMED_AGENT_PARK_COMMAND_TIMEOUT_S = 30

Runner = Callable[..., subprocess.CompletedProcess]


class NamedAgentParkError(Exception):
    """An input or a called program was unusable, so the tool could not check or act."""


def read_named_agent_park_config(config_file: Path) -> dict[str, object]:
    try:
        config = json.loads(config_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise NamedAgentParkError(f"can't read {config_file}: {error}") from error
    if not isinstance(config, dict):
        raise NamedAgentParkError(f"{config_file} holds a JSON {type(config).__name__}, not an object")
    return config


def read_named_agent_park_quiet_wait_s(config_file: Path) -> int:
    quiet_wait_s = read_named_agent_park_config(config_file).get(NAMED_AGENT_PARK_QUIET_WAIT_CONFIG_KEY, NAMED_AGENT_PARK_QUIET_WAIT_S)
    if type(quiet_wait_s) is not int or quiet_wait_s < 0:  # not isinstance: true and false are ints in Python
        raise NamedAgentParkError(
            f"{config_file}: {NAMED_AGENT_PARK_QUIET_WAIT_CONFIG_KEY} is {quiet_wait_s!r}; it must be a whole number of seconds, 0 or more"
        )
    return quiet_wait_s


def read_automatic_park_quiet_wait_s(name: str, session: SessionPlan, config_file: Path) -> int:
    """The quiet wait of the automatic park that is due when session starts, or 0 if none is due; raises NamedAgentParkError if the config is unusable."""
    return read_named_agent_park_quiet_wait_s(config_file) if session.was_parked and is_coder(name) else 0


def run_named_agent_park_command(command: list[str], run: Runner, *, timeout: float = NAMED_AGENT_PARK_COMMAND_TIMEOUT_S) -> subprocess.CompletedProcess:
    """Run tmux or git with a timeout; a missing program or a hang is a NamedAgentParkError, not a crash."""
    try:
        return run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NamedAgentParkError(f"{command[0]} failed to run: {error}") from error


def start_named_agent_park_helper(command: list[str], run: Runner) -> None:
    started = run_named_agent_park_command(command, run)
    if started.returncode != 0:
        raise NamedAgentParkError(f"tmux could not start {command[4]}: {started.stderr.strip()}")


def end_waiting_park_helpers(name: str, run: Runner) -> None:
    """End a helper of NAME that still waits for quiet. There is usually none, so a tmux that ends nothing is fine."""
    for suffix in (QUIET_PARK_SESSION_SUFFIX, AUTOMATIC_PARK_SESSION_SUFFIX):
        run_named_agent_park_command(["tmux", "kill-session", "-t", f"={name}{suffix}"], run)


def build_named_agent_park_helper_command(
    name: str, account: str, *, hand_off: bool, quiet_wait_s: int, config: Path, python: str, automatic: bool = False
) -> list[str]:
    inner = [python, "-m", NAMED_AGENT_PARK_MODULE, NAMED_AGENT_PARK_HELPER_FLAG, name, account]
    inner += ["--config", str(config), "--quiet-wait-s", str(quiet_wait_s)]
    inner += ["--hand-off"] if hand_off else []
    inner += ["--automatic"] if automatic else []
    suffix = find_waiting_park_suffix(automatic=automatic) if quiet_wait_s else PARK_SESSION_SUFFIX
    return ["tmux", "new-session", "-d", "-s", f"{name}{suffix}", "-c", str(Path.home()), *inner]


def find_waiting_park_suffix(*, automatic: bool) -> str:
    return AUTOMATIC_PARK_SESSION_SUFFIX if automatic else QUIET_PARK_SESSION_SUFFIX


if __name__ == "__main__":
    sys.stderr.write(
        f"named_agent_park: this module is a helper; run the tool instead: uv run --project ~/NN python -m {NAMED_AGENT_PARK_MODULE} NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
