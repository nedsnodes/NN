"""Send an alert from plain code (the resume daemon, the park helper) to an agent who can act on it.

Usage:
    uv run --project ~/NN python -m nn.agent_systems.named_agents.send_named_agent_alert --from SENDER --config PATH
        --scratchpad ID --nn-gdocs PATH --docs-account NAME [--about AGENT] [--detach LOG] [--dry-run] TEXT

It messages the managers in ALERT_RECIPIENTS in turn (send_named_agent_message, which starts a parked one) and stops at
the first whose session has the message. It skips --about, the agent in trouble, and any manager that --config doesn't
list, so a test config's alerts never reach a real manager. When none has it, it posts the alert on the scratchpad
to nn-leader.

--detach LOG does all that in a background process that logs to LOG. Programs send alerts that way, through
start_named_agent_alert, because a send can take minutes: the resume daemon must stay free to start the manager that its
own alert is for, and a park helper's session keeps its agent from being started for as long as it lives.

Output is one JSON object on stdout: output_state "sent" or "started" (exit 0), "not_sent" (exit 1) or "error" (exit 2).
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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message

TOOL_NAME = "send_named_agent_alert"
MODULE = f"nn.agent_systems.named_agents.{TOOL_NAME}"
# agent_systems_manager owns these tools; coordination_manager is for when that one can't be started or is in trouble.
ALERT_RECIPIENTS = ("agent_systems_manager", "coordination_manager")
ALERT_FALLBACK_RECIPIENT = "nn-leader"
ALERTS_LOG_NAME = "named-agent-alerts.log"
DEFAULT_LOG = Path.home() / ".local" / "state" / "nn-agents" / ALERTS_LOG_NAME
LAUNCH_TIMEOUT_S = 30
SCRATCHPAD_POST_TIMEOUT_S = 30
EXIT_CODES = {"sent": 0, "started": 0, "not_sent": 1}

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class AlertRoute:
    """Where an alert can go: the managers config lists, or else the scratchpad."""

    config: Path
    scratchpad_id: str
    nn_gdocs: str
    docs_account: str


def build_alert_command(sender: str, text: str, route: AlertRoute, *, about: str, detach: Path | None = None) -> list[str]:
    command = [sys.executable, "-m", MODULE, "--from", sender, "--config", str(route.config), "--scratchpad", route.scratchpad_id]
    command += ["--nn-gdocs", route.nn_gdocs, "--docs-account", route.docs_account, f"--about={about}"]
    return [*command, *(["--detach", str(detach)] if detach else []), "--", text]


def start_named_agent_alert(
    sender: str, text: str, route: AlertRoute, log: Callable[[str], None], *, about: str = "", run: Runner = subprocess.run, log_file: Path = DEFAULT_LOG
) -> None:
    """Start sending an alert in the background. Never raises for a failure.

    If this tool can't start, it posts on the scratchpad from here: code in ~/NN that is too broken to import also stops
    agents from starting, and that is when an alert matters most.
    """
    command = build_alert_command(sender, text, route, about=about, detach=log_file)
    try:
        done = run(command, capture_output=True, text=True, timeout=LAUNCH_TIMEOUT_S)
        problem = None if done.returncode == 0 else f"exit {done.returncode}: {_tail(done)}"
    except (OSError, subprocess.TimeoutExpired) as error:
        problem = f"{type(error).__name__}: {error}"
    if problem is None:
        return
    log(f"couldn't start {TOOL_NAME}, so posting on the scratchpad: {problem}")
    post_problem = post_alert_on_scratchpad(sender, text, route, run)
    if post_problem:
        log(post_problem)


def post_alert_on_scratchpad(sender: str, text: str, route: AlertRoute, run: Runner) -> str | None:
    """None if posted, or why not."""
    command = [route.nn_gdocs, "--account", route.docs_account, "entry-post", route.scratchpad_id, "--from", sender, "--to", ALERT_FALLBACK_RECIPIENT, text]
    try:
        done = run(command, capture_output=True, text=True, timeout=SCRATCHPAD_POST_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"couldn't post the alert on the scratchpad: {type(error).__name__}: {error}"
    return None if done.returncode == 0 else f"couldn't post the alert on the scratchpad: exit {done.returncode}: {_tail(done)}"


def _tail(done: subprocess.CompletedProcess) -> str:
    return " ".join((done.stderr or done.stdout or "").split())[-300:]


def list_managers_to_try(config: Path, about: str) -> tuple[list[str], list[str]]:
    """The managers, and why there are none if config is unusable.

    That doesn't stop the alert, which goes to the scratchpad: a broken config may be what it is about.
    """
    try:
        agents = json.loads(config.read_text(encoding="utf-8"))["agents"]
        if not isinstance(agents, dict):
            raise TypeError('"agents" is not an object')
    except (OSError, ValueError, KeyError, TypeError) as error:
        return [], [f"can't read the agents in {config} ({type(error).__name__}: {error}), so no manager was tried"]
    return [name for name in ALERT_RECIPIENTS if name != about and name in agents], []


def plan_named_agent_alert(route: AlertRoute, about: str) -> dict[str, Any]:
    managers, reasons = list_managers_to_try(route.config, about)
    actions = [f"message {name}, starting it if it is parked" for name in managers]
    actions.append(f"post on the scratchpad to {ALERT_FALLBACK_RECIPIENT}")
    return {"output_state": "sent", "changed": True, "planned_actions": [" or, if that fails, ".join(actions)], "reasons": reasons}


def send_named_agent_alert(sender: str, text: str, route: AlertRoute, *, about: str, run: Runner) -> dict[str, Any]:
    managers, reasons = list_managers_to_try(route.config, about)
    for recipient in managers:
        outcome = run_send_named_agent_message(sender, recipient, text, run)
        if outcome.reached:
            return {"output_state": "sent", "changed": True, "recipient": recipient, "reasons": reasons}
        reasons.append(str(outcome.problem))
    problem = post_alert_on_scratchpad(sender, text, route, run)
    if problem is None:
        return {"output_state": "sent", "changed": True, "recipient": f"{ALERT_FALLBACK_RECIPIENT} (scratchpad)", "reasons": reasons}
    return {"output_state": "not_sent", "changed": None, "recipient": None, "reasons": [*reasons, problem]}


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
        description="Exit 0 if a manager or the scratchpad has the alert (with --detach: if the send started), 1 if neither has it, 2 on an error. "
        "Sends an alert from plain code to an agent who can act on it. Agents use SendMessage instead.",
    )
    parser.add_argument("--from", dest="sender", required=True, help="the program's name")
    parser.add_argument("--config", type=Path, required=True, help="the nn-agents.json whose agents may get the alert")
    parser.add_argument("--scratchpad", required=True, help="the doc ID for the fallback entry")
    parser.add_argument("--nn-gdocs", required=True, help="the nn-gdocs program")
    parser.add_argument("--docs-account", required=True, help="the Google Docs account that posts the fallback entry")
    parser.add_argument("--about", default="", help="the agent in trouble, which doesn't get the alert")
    parser.add_argument("--detach", type=Path, metavar="LOG", help="send in the background, logging to LOG")
    parser.add_argument("--dry-run", action="store_true", help="show who would be tried; send and write nothing")
    parser.add_argument("text", metavar="TEXT", help="the alert")
    return parser


def main(arguments: Sequence[str], run: Runner = subprocess.run) -> int:
    args = build_parser().parse_args(arguments)
    output: dict[str, Any]
    try:
        route = AlertRoute(args.config, args.scratchpad, args.nn_gdocs, args.docs_account)
        if args.dry_run:
            output = plan_named_agent_alert(route, args.about)
        elif args.detach is not None:
            output = detach_command(build_alert_command(args.sender, args.text, route, about=args.about), args.detach)
        else:
            output = send_named_agent_alert(args.sender, args.text, route, about=args.about, run=run)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output = {"output_state": "error", "changed": None, "reasons": [f"{type(error).__name__}: {error}"]}
    output["dry_run"] = args.dry_run
    print(json.dumps(output, ensure_ascii=False))
    for reason in output["reasons"]:
        print(f"{TOOL_NAME}: {' '.join(reason.split())}", file=sys.stderr)
    return EXIT_CODES.get(output["output_state"], 2)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
