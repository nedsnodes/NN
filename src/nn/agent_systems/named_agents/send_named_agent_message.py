"""Send a message from a timer or tool to named agents running on this machine.

Usage (without TEXT, or with - as TEXT, the message is read from stdin):
    uv run --project ~/NN python -m nn.agent_systems.named_agents.send_named_agent_message --from SENDER --to AGENT1,AGENT2 [--can_wait] [TEXT] [--config PATH] [--dry-run]

Agents message each other with Claude Code's SendMessage tool. A plain program has no such tool, so this one saves TEXT to a file in
~/.local/state/nn-agents/messages/ and, for each recipient, writes one line to the messaging socket of its session, the same that
SendMessage uses. It runs no model, so a usage limit doesn't stop it. The recipient sees TEXT itself, or, if that is long, only the
request to read the file. Claude Code gives no answer on the socket, so "sent" means that the line was written, not that it was read.

A parked agent is started first, as for an agent's own SendMessage (wake_named_agent). If it can't be started, or runs on another
machine, it is refused. The file stays either way, as the record.

--can_wait is for a message that nobody is held up by, from an agent or a program on ned-box. It only keeps TEXT, in that file and in
one for each recipient, and runs nothing: no model, no agent. The recipient gets it at its next prompt, or after a day as an ordinary
message (waiting_messages__common.py). It works for nn-leader too. The output_state is then "kept" (exit 0), "not_sent" (nothing was
kept: a recipient isn't a named agent, or this is the Mac) or "error" (kept lists the recipients for whom it was kept all the same).

Output is one JSON object on stdout: output_state "sent" (every recipient's session has the message), "not_sent" (at least one
refused; see refused) or "error" (at least one unknown; see sent, refused and unknown). Exit 0 for sent and kept, 1 for not_sent, 2 for
error. --dry-run writes, starts and sends nothing. It reports not_sent if a recipient would be refused now, or else would_start (exit 2,
since it can't tell) if one is parked: the real send starts it. The promises are in agent_systems__contract, sections 7 and 17.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import socket
import subprocess
import sys
import uuid
from collections.abc import Callable, Container, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple, Protocol

from nn.agent_systems.named_agents.named_agent_message_wake_hook import (
    WAKE_DEADLINE_S,
    WakePaths,
    describe_failure,
    find_receiving_session,
    is_daemon_running,
    wake_named_agent,
)
from nn.agent_systems.named_agents.named_agent_start_inputs import build_argparse_type, check_named_agent_start_argument
from nn.agent_systems.named_agents.waiting_messages__common import (
    AGENTS_STATE_FOLDER,
    NN_LEADER,
    build_waiting_message,
    keep_message,
    write_private_file,
)
from nn.common.command_frame__common import ToolArgumentParser
from nn.common.nn_agents_config__common import NnAgentsConfigError, read_nn_agents_config
from nn.common.prompt_file__common import read_prompt_file

TOOL_NAME = "send_named_agent_message"
COMMAND = f"uv run --project ~/NN python -m nn.agent_systems.named_agents.{TOOL_NAME}"
DEFAULT_MESSAGES_FOLDER = AGENTS_STATE_FOLDER / "messages"
# Masters in NN Agent Instructions.
RECIPIENT_PROMPT_FILE = Path(__file__).with_name("send_named_agent_message_recipient__prompt.md")
RECIPIENT_WHOLE_TEXT_PROMPT_FILE = Path(__file__).with_name("send_named_agent_message_recipient_whole_text__prompt.md")
WHOLE_TEXT_MAX_CHARACTERS = 9_000  # a longer text is better read in parts
MESSAGE_TAG = "cross-session-message"  # what Claude Code puts around a message from another session
WRITE_TIMEOUT_S = 10
SEND_COMMAND_TIMEOUT_S = WAKE_DEADLINE_S + WRITE_TIMEOUT_S + 60  # for the whole command: all recipients are handled side by side
EXIT_CODES = {"sent": 0, "kept": 0, "not_sent": 1}

Runner = Callable[..., subprocess.CompletedProcess]


class MessagingConnection(Protocol):
    """The part of a connected socket that a send uses."""

    def sendall(self, data: bytes, /) -> object: ...

    def close(self) -> None: ...


def build_send_named_agent_message_command(sender: str, recipients: str, *, can_wait: bool = False, config: Path | None = None) -> list[str]:
    """This tool's own command, for a program that sends through its command runner; recipients is comma-separated, and the text goes on stdin."""
    command = [sys.executable, "-m", f"nn.agent_systems.named_agents.{TOOL_NAME}", "--from", sender, "--to", recipients]
    return [*command, *(["--can_wait"] if can_wait else []), *(["--config", str(config)] if config else [])]


@dataclass(frozen=True)
class SendOutcome:
    """What a program that ran this tool needs to know."""

    sent: tuple[str, ...]  # the recipients that have the message, or for whom it was kept
    problem: str | None  # why each of the others doesn't
    refused: bool = False  # the others surely don't have it; False with a problem: for at least one of them nobody can tell

    @property
    def reached(self) -> bool:
        return bool(self.sent)


class MessageRecipient(NamedTuple):
    """Who gets a program's message, and whether it has to wait for that agent's next prompt (can_wait of run_send_named_agent_message)."""

    name: str
    can_wait: bool


def choose_message_recipient(owner: str, agents: Container[str], fallback: str) -> MessageRecipient:
    """Who gets a program's message that is meant for owner, such as the owner of a task row: fallback if owner is no agent in agents, those of the config.

    nn-leader runs on the Mac, where a program on ned-box reaches it only at its next prompt."""
    if owner == NN_LEADER:
        return MessageRecipient(owner, can_wait=True)
    return MessageRecipient(owner if owner in agents else fallback, can_wait=False)


def run_send_named_agent_message(sender: str, recipients: str, text: str, run: Runner, *, can_wait: bool = False, config: Path | None = None) -> SendOutcome:
    """Run this tool as a command through the caller's runner; recipients is comma-separated. Never raises for a failed send.

    config: the nn-agents.json that lists the recipients, if not the real one."""
    command = build_send_named_agent_message_command(sender, recipients, can_wait=can_wait, config=config)
    try:
        done = run(command, input=text, capture_output=True, text=True, timeout=SEND_COMMAND_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        return SendOutcome((), f"{TOOL_NAME} failed to finish: {type(error).__name__}: {error}")
    try:
        output = json.loads(done.stdout)
        sent = (*output.get("sent", []), *output.get("kept", []))
        missed = {**output.get("refused", {}), **output.get("unknown", {})}
    except (json.JSONDecodeError, AttributeError):
        sent, missed = (), {}
    if done.returncode == 0:
        return SendOutcome(tuple(recipients.split(",")), None)
    # Each reason is cut on its own, so that a long one can't hide the next recipient's.
    reasons = "; ".join(f"{name}: {reason[:300]}" for name, reason in missed.items()) or " ".join(done.stderr.split())[:300]
    return SendOutcome(sent, f"{TOOL_NAME} exit {done.returncode}: {reasons}", refused=done.returncode == 1)


def connect_to_messaging_socket(path: str) -> socket.socket:
    """Raises OSError if nobody listens there. Each later sendall raises TimeoutError once it has taken WRITE_TIMEOUT_S in all."""
    connection = socket.socket(socket.AF_UNIX)
    connection.settimeout(WRITE_TIMEOUT_S)
    try:
        connection.connect(path)
    except OSError:
        connection.close()
        raise
    return connection


def build_messaging_line(sender: str, text: str, file: Path) -> bytes:
    """The line that Claude Code takes from its messaging socket as a message from another session."""
    text = text.rstrip("\r\n")
    if len(text) <= WHOLE_TEXT_MAX_CHARACTERS and MESSAGE_TAG not in text:
        body = read_prompt_file(RECIPIENT_WHOLE_TEXT_PROMPT_FILE, sender=sender, file=file, text=text)
    else:
        body = read_prompt_file(RECIPIENT_PROMPT_FILE, sender=sender, file=file)
    # Never the bare sender, which may be a named agent: the message would then pass for one from that agent's own session.
    content = f'<{MESSAGE_TAG} from-name="message_from_{sender}">\n{body}\n</{MESSAGE_TAG}>'
    message = {"msgV": 1, "type": "user", "message": {"role": "user", "content": content}, "priority": "next"}
    return (json.dumps(message) + "\n").encode()


def save_message_file(folder: Path, sender: str, text: str, now: datetime) -> Path:
    file = folder / f"{now:%Y-%m-%d_%H%M%S}_{sender}_{uuid.uuid4().hex[:6]}.md"
    write_private_file(file, text.rstrip("\n") + "\n")
    return file


def find_reason_to_refuse(name: str, agents: Container[str], platform: str) -> str | None:
    """Why no message can reach name from here, whether or not it runs."""
    if platform == "darwin":
        return "This tool sends only on ned-box. From the Mac, send the message with SendMessage."
    if name in agents:
        return None
    if name == NN_LEADER:
        return (
            "nn-leader runs on the Mac, where this tool can't send. If nobody is held up by the message, run this again with --can_wait: nn-leader then "
            "gets it at its next prompt. Otherwise send it to coordination_manager, and ask it to pass the message on."
        )
    return "It isn't a named agent on ned-box. Correct the name."


def send_named_agent_message(
    sender: str,
    recipients: list[str],
    text: str,
    folder: Path,
    run: Runner,
    now: Callable[[], datetime],
    wake_paths: WakePaths,
    platform: str,
    connect: Callable[[str], MessagingConnection],
) -> dict[str, Any]:
    agents = {} if platform == "darwin" else read_named_agents(wake_paths)
    file = save_message_file(folder, sender, text, now())
    line = build_messaging_line(sender, text, file)

    def send(recipient: str) -> tuple[str, str]:
        """The list or object of the output that recipient belongs in, and the reason."""
        refusal = find_reason_to_refuse(recipient, agents, platform)
        if refusal:
            return "refused", refusal
        try:
            result = wake_named_agent(recipient, sender, wake_paths, run=run)
        except Exception as error:  # noqa: BLE001 - the other recipients still get the message
            return "refused", describe_failure(recipient, error)
        if result.session is None:
            return "refused", str(result.refusal)
        try:
            connection = connect(result.session["messagingSocketPath"])
        except OSError as error:
            return "refused", f"Its session has just closed ({type(error).__name__}: {error})."
        with contextlib.closing(connection):
            try:
                connection.sendall(line)
            except OSError as error:
                return "unknown", f"writing to its session failed: {type(error).__name__}: {error}"
        return "sent", ""

    output: dict[str, Any] = {"changed": True, "message_file": str(file), "sent": [], "refused": {}, "unknown": {}}
    with ThreadPoolExecutor(max_workers=len(recipients)) as pool:
        for recipient, (state, reason) in zip(recipients, pool.map(send, recipients), strict=True):
            if state == "sent":
                output["sent"].append(recipient)
            else:
                output[state][recipient] = reason
    output["output_state"] = "error" if output["unknown"] else "not_sent" if output["refused"] else "sent"
    output["reasons"] = [
        f"{name} didn't get the message: {reason} The text is in {file}. If you send it again, send it to {name} only."
        for name, reason in output["refused"].items()
    ] + [f"Unknown whether {name} got the message: {reason}. The text is in {file}; sending again may repeat it." for name, reason in output["unknown"].items()]
    return output


def plan_named_agent_message(recipients: list[str], folder: Path, run: Runner, wake_paths: WakePaths, platform: str) -> dict[str, Any]:
    """What a real run would do now."""
    agents = {} if platform == "darwin" else read_named_agents(wake_paths)
    refusals, starts, actions = {}, [], [f"save the text in {folder}"]
    for name in recipients:
        refusal = find_reason_to_refuse(name, agents, platform)
        if not refusal and not find_receiving_session(name, wake_paths, run, over_remote_control=False):
            if is_daemon_running(wake_paths.requests):
                starts.append(name)
                actions.append(f"start {name}, through named_agent_wake_daemon")
            else:
                refusal = "It isn't running, or is parking, and named_agent_wake_daemon, which would start it, isn't running."
        if refusal:
            refusals[name] = refusal
        else:
            actions.append(f"message {name}")
    return {
        "output_state": "not_sent" if refusals else "would_start" if starts else "sent",
        "changed": True,
        "planned_actions": actions,
        "reasons": [f"{name} would be refused: {refusal}" for name, refusal in refusals.items()]
        + [f"{name} is parked. A real send starts it first, and is refused if the start fails." for name in starts],
    }


def read_named_agents(wake_paths: WakePaths) -> dict[str, Any]:
    agents = read_nn_agents_config(wake_paths.config).get("agents")
    if not isinstance(agents, dict):
        raise NnAgentsConfigError(f"{wake_paths.config} needs agents, an object")
    return agents


def find_reasons_not_to_keep(recipients: list[str], wake_paths: WakePaths, platform: str) -> list[str]:
    if platform == "darwin":
        return ["--can_wait works only on ned-box, so nothing was kept. From the Mac, send the message now, with SendMessage."]
    agents = read_named_agents(wake_paths)
    return [
        f"{name} isn't a named agent, so nothing was kept for anyone. Correct the name, or leave it out, and run the command again."
        for name in recipients
        if name not in agents and name != NN_LEADER
    ]


def keep_named_agent_message(
    sender: str,
    recipients: list[str],
    text: str,
    folder: Path,
    now: datetime,
    wake_paths: WakePaths,
    state_folder: Path,
    platform: str,
    *,
    dry_run: bool,
) -> dict[str, Any]:
    """Keep text for each recipient until its next prompt. Runs no other program."""
    output: dict[str, Any] = {"output_state": "not_sent", "changed": False, "message_file": None, "kept": [], "reasons": []}
    output["reasons"] = find_reasons_not_to_keep(recipients, wake_paths, platform)
    if output["reasons"]:
        return output | ({"planned_actions": []} if dry_run else {})
    output["output_state"] = "kept"
    if dry_run:
        return output | {"changed": True, "planned_actions": [f"keep the message for {name} until its next prompt" for name in recipients]}
    file = save_message_file(folder, sender, text, now)
    for name in recipients:
        try:
            keep_message(build_waiting_message(state_folder, sender, name, now.astimezone(), file, text.rstrip("\n")))
        except OSError as error:
            output["reasons"].append(f"The message couldn't be kept for {name}: {type(error).__name__}: {error}. If you run this again, name only {name}.")
        else:
            output["kept"].append(name)
    if output["reasons"]:
        output["output_state"] = "error"
    if not output["kept"]:
        file.unlink()
        return output
    return output | {"changed": True, "message_file": str(file)}


def parse_recipients(argument: str) -> list[str]:
    names = [check_named_agent_start_argument(name.strip()) for name in argument.split(",")]
    return list(dict.fromkeys(names))


def build_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        description="Exit 0 if every recipient's session has the message, 1 if any can't get it, 2 if it could not tell. "
        "Sends a message from a timer or tool to named agents running on this machine. Agents use SendMessage instead, "
        "except for a message that can wait: --can_wait keeps it, and then exit 0 means that it was kept for every recipient, "
        "1 that it was kept for nobody because a recipient or this machine is wrong, and 2 that something failed.",
    )
    parser.add_argument(
        "--from",
        dest="sender",
        required=True,
        type=build_argparse_type(check_named_agent_start_argument),
        help="the timer's or tool's name, or the agent that set the timer",
    )
    parser.add_argument("--to", dest="recipients", required=True, type=build_argparse_type(parse_recipients), help="agents who must act, comma-separated")
    parser.add_argument("text", nargs="?", metavar="TEXT", help="the message; - or no TEXT reads it from stdin")
    parser.add_argument(
        "--can_wait",
        action="store_true",
        help="nobody is held up by this message: keep it for each recipient's next prompt, and start nobody; only on ned-box, for its agents and nn-leader",
    )
    parser.add_argument("--config", type=Path, metavar="PATH", help="the config that lists the agents, if not ~/.config/nn-agents/nn-agents.json")
    parser.add_argument("--dry-run", action="store_true", help="show what would be sent or kept; write and send nothing")
    return parser


def main(
    arguments: Sequence[str],
    folder: Path = DEFAULT_MESSAGES_FOLDER,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = datetime.now,
    wake_paths: WakePaths | None = None,
    state_folder: Path = AGENTS_STATE_FOLDER,
    platform: str = sys.platform,
    connect: Callable[[str], MessagingConnection] = connect_to_messaging_socket,
) -> int:
    parser = build_parser()
    args = parser.parse_args(arguments)
    wake_paths = wake_paths or WakePaths()
    if args.config:
        wake_paths = replace(wake_paths, config=args.config)
    output: dict[str, Any]
    try:
        text = sys.stdin.read() if args.text in (None, "-") else args.text
        if not text.strip():
            parser.error("the message is empty: pass TEXT or pipe it on stdin")
        if args.can_wait:
            output = keep_named_agent_message(args.sender, args.recipients, text, folder, now(), wake_paths, state_folder, platform, dry_run=args.dry_run)
        elif args.dry_run:
            output = plan_named_agent_message(args.recipients, folder, run, wake_paths, platform)
        else:
            output = send_named_agent_message(args.sender, args.recipients, text, folder, run, now, wake_paths, platform, connect)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output = {"output_state": "error", "changed": None, "reasons": [f"{type(error).__name__}: {error}"]}
        if args.can_wait:
            output |= {"changed": False, "message_file": None, "kept": []}
    output["dry_run"] = args.dry_run
    print(json.dumps(output, indent=2, ensure_ascii=False))
    for reason in output["reasons"]:
        print(f"{TOOL_NAME}: {' '.join(reason.split())}", file=sys.stderr)
    return EXIT_CODES.get(output["output_state"], 2)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
