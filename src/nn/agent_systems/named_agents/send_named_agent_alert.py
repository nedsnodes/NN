"""Send an alert from plain code (the wake daemon, the park helper) to an agent who can act on it.

Usage:
    uv run --project ~/NN python -m nn.agent_systems.named_agents.send_named_agent_alert --from SENDER --config PATH
        [--about AGENT] [--detach LOG] [--dry-run] TEXT

It messages the managers in ALERT_RECIPIENTS in turn (send_named_agent_message, which starts a parked one) and stops at
the first whose session has the message. It skips --about, the agent in trouble, and any manager that --config doesn't
list, so a test config's alerts never reach a real manager. Only a running wake daemon can start a parked manager, so an
alert about the daemon's own exit reaches only a manager that is already running.

If claude fails before it has sent the alert, as at a usage limit, the alert is kept for that manager (send_named_agent_message). The manager gets it at
its next prompt or from due_agent_messages_send, which waits an hour after each failed try. A kept alert counts as sent, and the next manager isn't
tried, because a message to it would need the same claude. On the Mac no alert can be kept: it then counts as not sent to that manager, and the next one
is tried.

--detach LOG does all that in a background process that logs to LOG. Programs send alerts that way, through
start_named_agent_alert, because a send can take minutes: the wake daemon must stay free to start the manager that its
own alert is for, and a park helper's session keeps its agent from being started for as long as it lives.

Output is one JSON object on stdout: output_state "sent" (a manager has the alert, or it is kept for one) or "started" (exit 0), "not_sent" (exit 1)
or "error" (exit 2).
--dry-run sends and writes nothing. It lists who would be tried, but can't tell which of them can be reached.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.nn_agents_config__common import NnAgentsConfigError, read_nn_agents_config

TOOL_NAME = "send_named_agent_alert"
MODULE = f"nn.agent_systems.named_agents.{TOOL_NAME}"
# agent_systems_manager owns these tools; coordination_manager is for when that one can't be started or is in trouble.
ALERT_RECIPIENTS = ("agent_systems_manager", "coordination_manager")
ALERTS_LOG_NAME = "named-agent-alerts.log"
DEFAULT_LOG = Path.home() / ".local" / "state" / "nn-agents" / ALERTS_LOG_NAME
LAUNCH_TIMEOUT_S = 30
EXIT_CODES = {"sent": 0, "started": 0, "not_sent": 1}

Runner = Callable[..., subprocess.CompletedProcess]


def build_alert_command(sender: str, text: str, config: Path, *, about: str, detach: Path | None = None) -> list[str]:
    command = [sys.executable, "-m", MODULE, "--from", sender, "--config", str(config)]
    return [*command, *([f"--about={about}"] if about else []), *(["--detach", str(detach)] if detach else []), "--", text]


def start_named_agent_alert(
    sender: str, text: str, config: Path, log: Callable[[str], None], *, about: str = "", run: Runner = subprocess.run, log_file: Path = DEFAULT_LOG
) -> None:
    """Start sending an alert in the background. Never raises for a failure, but logs it."""
    command = build_alert_command(sender, text, config, about=about, detach=log_file)
    try:
        done = run(command, capture_output=True, text=True, timeout=LAUNCH_TIMEOUT_S)
        problem = None if done.returncode == 0 else f"exit {done.returncode}: {_tail(done)}"
    except (OSError, subprocess.TimeoutExpired) as error:
        problem = f"{type(error).__name__}: {error}"
    if problem is not None:
        log(f"couldn't start {TOOL_NAME}: {problem}")


def _tail(done: subprocess.CompletedProcess) -> str:
    return " ".join((done.stderr or done.stdout or "").split())[-300:]


def list_managers_to_try(config: Path, about: str) -> list[str]:
    try:
        agents = read_nn_agents_config(config)["agents"]
        if not isinstance(agents, dict):
            raise TypeError('"agents" is not an object')
    except (NnAgentsConfigError, KeyError, TypeError) as error:
        raise ValueError(f"can't read the agents in {config} ({type(error).__name__}: {error})") from error
    return [name for name in ALERT_RECIPIENTS if name != about and name in agents]


def plan_named_agent_alert(config: Path, about: str) -> dict[str, Any]:
    managers = list_managers_to_try(config, about)
    if not managers:
        return {"output_state": "not_sent", "changed": False, "planned_actions": [], "reasons": [f"{config} lists no manager to send it to"]}
    planned = " or, if that fails, ".join(f"message {name}, starting it if it is parked" for name in managers)
    return {"output_state": "sent", "changed": True, "planned_actions": [planned], "reasons": []}


def send_named_agent_alert(sender: str, text: str, config: Path, *, about: str, run: Runner) -> dict[str, Any]:
    reasons: list[str] = []
    for recipient in list_managers_to_try(config, about):
        outcome = run_send_named_agent_message(sender, recipient, text, run)
        if outcome.reached:
            return {"output_state": "sent", "changed": True, "recipient": recipient, "reasons": reasons}
        reasons.append(str(outcome.problem))
    return {"output_state": "not_sent", "changed": None, "recipient": None, "reasons": reasons or [f"{config} lists no manager to send it to"]}


def detach_command(command: list[str], log_file: Path) -> dict[str, Any]:
    """Run command in its own session, so that it outlives the caller and the caller's tmux session."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("a", encoding="utf-8") as log:
        log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {TOOL_NAME} {shlex.join(command)}\n")
        log.flush()
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    return {"output_state": "started", "changed": True, "log": str(log_file), "reasons": []}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=f"uv run --project ~/NN python -m {MODULE}",
        allow_abbrev=False,
        description="Exit 0 if a manager has the alert or it is kept for one, both with output_state sent (with --detach: if the send started), 1 if neither "
        "is known, 2 on an error. If claude fails before it has sent the alert, the alert is kept, and the manager gets it at its next prompt or from "
        "due_agent_messages_send, which waits an hour after each failed try. On the Mac no alert can be kept, so it then counts as not sent. "
        "Sends an alert from plain code to an agent who can act on it. Agents use SendMessage instead.",
    )
    parser.add_argument("--from", dest="sender", required=True, help="the program's name")
    parser.add_argument("--config", type=Path, required=True, help="the nn-agents.json whose agents may get the alert")
    parser.add_argument("--about", default="", help="the agent in trouble, which doesn't get the alert")
    parser.add_argument("--detach", type=Path, metavar="LOG", help="send in the background, logging to LOG")
    parser.add_argument("--dry-run", action="store_true", help="show who would be tried; send and write nothing")
    parser.add_argument("text", metavar="TEXT", help="the alert")
    return parser


def main(arguments: Sequence[str], run: Runner = subprocess.run) -> int:
    args = build_parser().parse_args(arguments)
    output: dict[str, Any]
    try:
        if args.dry_run:
            output = plan_named_agent_alert(args.config, args.about)
        elif args.detach is not None:
            output = detach_command(build_alert_command(args.sender, args.text, args.config, about=args.about), args.detach)
        else:
            output = send_named_agent_alert(args.sender, args.text, args.config, about=args.about, run=run)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output = {"output_state": "error", "changed": None, "reasons": [f"{type(error).__name__}: {error}"]}
    output["dry_run"] = args.dry_run
    print(json.dumps(output, ensure_ascii=False))
    for reason in output["reasons"]:
        print(f"{TOOL_NAME}: {' '.join(reason.split())}", file=sys.stderr)
    return EXIT_CODES.get(output["output_state"], 2)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
