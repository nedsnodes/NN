"""Send a message from a timer or tool to named agents running on this machine.

Usage (TEXT may come on stdin instead):
    uv run --project ~/NN python -m nn.agent_systems.named_agents.send_named_agent_message --from SENDER --to AGENT1,AGENT2 [TEXT] [--dry-run]

Agents message each other with Claude Code's SendMessage tool. A plain program has no such tool, so this one saves
TEXT to a file in ~/.local/state/nn-agents/messages/ and, for each recipient, runs a short headless claude that sends
"Message from SENDER: read FILE and act on it." The model never copies TEXT, so it can't garble it, and success is
read from SendMessage's own result, not from what the model says.

A parked agent is started first, as for an agent's own SendMessage: the headless claude gets named_agent_message_wake_hook
on its command line, since it runs outside the repo and so doesn't load the repo's settings. If it can't be started, or runs on another machine, it is refused. The file stays
either way, as the record.

Output is one JSON object on stdout: output_state "sent" (every recipient's session has the message, which isn't
proof that its agent read it), "not_sent" (at least one refused; see refused) or "error" (at least one unknown; see
sent, refused and unknown). Exit 0 for sent, 1 for not_sent, 2 for error. --dry-run writes, starts and sends
nothing. It reports not_sent if a recipient has no tmux session here and can't be started here, or else would_start
(exit 2, since it can't tell) if one is parked: the real send starts it.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import uuid
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, NoReturn

from nn.agent_systems.named_agents.named_agent_message_wake_hook import (
    HOOK_TIMEOUT_S,
    WakePaths,
    build_hook_settings,
    is_daemon_running,
    is_named_agent,
)
from nn.agent_systems.named_agents.named_agent_start_inputs import build_argparse_type, check_named_agent_start_argument
from nn.common.prompt_file__common import read_prompt_file

TOOL_NAME = "send_named_agent_message"
COMMAND = f"uv run --project ~/NN python -m nn.agent_systems.named_agents.{TOOL_NAME}"
DEFAULT_MESSAGES_FOLDER = Path.home() / ".local" / "state" / "nn-agents" / "messages"
# Masters in NN Agent Instructions.
SENDER_PROMPT_FILE = Path(__file__).with_name("send_named_agent_message_sender__prompt.md")
RECIPIENT_PROMPT_FILE = Path(__file__).with_name("send_named_agent_message_recipient__prompt.md")
SENDING_MODEL = "claude-haiku-5-5"
SEND_TIMEOUT_S = HOOK_TIMEOUT_S + 90  # the hook may wait for a start before the send
SEND_COMMAND_TIMEOUT_S = SEND_TIMEOUT_S + 30  # for the whole command, with up to 3 recipients messaged at once
EXIT_CODES = {"sent": 0, "not_sent": 1}

Runner = Callable[..., subprocess.CompletedProcess]


def build_send_named_agent_message_command(sender: str, recipients: str) -> list[str]:
    """This tool's own command, for a program that sends through its command runner; recipients is comma-separated, and the text goes on stdin."""
    return [sys.executable, "-m", f"nn.agent_systems.named_agents.{TOOL_NAME}", "--from", sender, "--to", recipients]


@dataclass(frozen=True)
class SendOutcome:
    """What a program that ran this tool needs to know."""

    sent: tuple[str, ...]  # the recipients that have the message
    problem: str | None  # why each of the others doesn't
    refused: bool = False  # the others surely don't have it; False with a problem: for at least one of them nobody can tell

    @property
    def reached(self) -> bool:
        return bool(self.sent)


def run_send_named_agent_message(sender: str, recipients: str, text: str, run: Runner) -> SendOutcome:
    """Run this tool as a command through the caller's runner; recipients is comma-separated. Never raises for a failed send."""
    try:
        done = run(build_send_named_agent_message_command(sender, recipients), input=text, capture_output=True, text=True, timeout=SEND_COMMAND_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        return SendOutcome((), f"{TOOL_NAME} failed to finish: {type(error).__name__}: {error}")
    if done.returncode == 0:
        return SendOutcome(tuple(recipients.split(",")), None)
    try:
        output = json.loads(done.stdout)
        sent = tuple(output.get("sent", []))
        missed = {**output.get("refused", {}), **output.get("unknown", {})}
    except (json.JSONDecodeError, AttributeError):
        sent, missed = (), {}
    # Each reason is cut on its own, so that a long one can't hide the next recipient's.
    reasons = "; ".join(f"{name}: {reason[:300]}" for name, reason in missed.items()) or " ".join(done.stderr.split())[:300]
    return SendOutcome(sent, f"{TOOL_NAME} exit {done.returncode}: {reasons}", refused=done.returncode == 1)


class SendResultUnknownError(Exception):
    """The headless claude failed, or never called SendMessage as asked, so whether the message went is unknown."""


def build_send_command(sender: str, recipient: str, message: str, wake_paths: WakePaths) -> list[str]:
    return [
        "claude",
        "-p",
        read_prompt_file(SENDER_PROMPT_FILE, recipient=recipient, message=message),
        "--name",
        # Never the bare sender, which may be a named agent: messages to that agent would then reach this session.
        f"message_from_{sender}",
        "--model",
        SENDING_MODEL,
        # Only these tools, and no MCP servers, so the model can do nothing but send.
        "--tools",
        "SendMessage,ToolSearch",
        "--strict-mcp-config",
        "--settings",
        json.dumps(build_hook_settings(sys.executable, wake_paths, sender)),
        "--allowedTools",
        "SendMessage,ToolSearch",
        "--output-format",
        "stream-json",
        "--verbose",
    ]


def read_send_result(stdout: str, recipient: str, message: str) -> str | None:
    """None if SendMessage accepted this message for this recipient, or its reason for refusing."""
    calls: set[str] = set()
    refusal = None
    for line in stdout.splitlines():
        try:
            content = json.loads(line)["message"]["content"]
        except (json.JSONDecodeError, KeyError, TypeError):
            continue
        for block in content if isinstance(content, list) else []:
            if block.get("type") == "tool_use" and block.get("name") == "SendMessage":
                if block["input"].get("to") == recipient and block["input"].get("message") == message:
                    calls.add(block["id"])
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in calls:
                body = block.get("content")
                text = body if isinstance(body, str) else "".join(part.get("text", "") for part in body or [])
                try:
                    result = json.loads(text)
                except json.JSONDecodeError:
                    refusal = text
                    continue
                if isinstance(result, dict) and result.get("success") is True:
                    return None
                refusal = str(result.get("message") or text) if isinstance(result, dict) else text
    if refusal is None:
        raise SendResultUnknownError("the headless claude never called SendMessage with this recipient and message")
    return " ".join(refusal.split())


def send_to_one_agent(sender: str, recipient: str, message: str, folder: Path, run: Runner, wake_paths: WakePaths) -> str | None:
    """None if sent, or the reason it was refused; SendResultUnknownError if it can't tell."""
    try:
        done = run(
            build_send_command(sender, recipient, message, wake_paths),
            capture_output=True,
            text=True,
            timeout=SEND_TIMEOUT_S,
            cwd=folder,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SendResultUnknownError(f"the headless claude failed to finish: {type(error).__name__}: {error}") from error
    try:
        return read_send_result(done.stdout, recipient, message)
    except SendResultUnknownError as error:
        raise SendResultUnknownError(f"{error} (claude exit {done.returncode}: {(done.stderr or done.stdout).strip()[-300:]})") from error


def send_named_agent_message(sender: str, recipients: list[str], text: str, folder: Path, run: Runner, now: datetime, wake_paths: WakePaths) -> dict[str, Any]:
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / f"{now:%Y-%m-%d_%H%M%S}_{sender}_{uuid.uuid4().hex[:6]}.md"
    file.touch(mode=0o600)  # the text may hold the user's words
    file.write_text(text.rstrip("\n") + "\n", encoding="utf-8")
    message = read_prompt_file(RECIPIENT_PROMPT_FILE, sender=sender, file=file)
    output: dict[str, Any] = {"changed": True, "message_file": str(file), "sent": [], "refused": {}, "unknown": {}}

    def send(recipient: str) -> tuple[str, str, str | None]:
        try:
            refusal = send_to_one_agent(sender, recipient, message, folder, run, wake_paths)
        except SendResultUnknownError as error:
            return recipient, "unknown", str(error)
        return recipient, "sent" if refusal is None else "refused", refusal

    with ThreadPoolExecutor(max_workers=3) as pool:
        for recipient, state, reason in pool.map(send, recipients):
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


def plan_named_agent_message(recipients: list[str], folder: Path, run: Runner, wake_paths: WakePaths) -> dict[str, Any]:
    """What a real run would do, judging whether each recipient is running by whether its tmux session exists."""
    stopped = [name for name in recipients if run(["tmux", "has-session", "-t", f"={name}"], capture_output=True).returncode != 0]
    startable = [name for name in stopped if is_named_agent(name, wake_paths.config) and is_daemon_running(wake_paths.requests)]
    unreachable = [name for name in stopped if name not in startable]
    return {
        "output_state": "not_sent" if unreachable else "would_start" if startable else "sent",
        "changed": True,
        "planned_actions": [
            f"save the text in {folder}",
            *(f"start {name}, through named_agent_wake_daemon" for name in startable),
            *(f"message {name}" for name in recipients),
        ],
        "reasons": [
            f"{name} would be refused: it has no tmux session here, and it isn't in {wake_paths.config}'s agents or named_agent_wake_daemon isn't running."
            for name in unreachable
        ]
        + [f"{name} is parked. A real send starts it first, and is refused if the start fails." for name in startable],
    }


def parse_recipients(argument: str) -> list[str]:
    names = [check_named_agent_start_argument(name.strip()) for name in argument.split(",")]
    return list(dict.fromkeys(names))


class SendNamedAgentMessageArgumentParser(argparse.ArgumentParser):
    """argparse, with its error line starting with the tool's name."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{TOOL_NAME}: error: {message}\n")


def build_parser() -> argparse.ArgumentParser:
    parser = SendNamedAgentMessageArgumentParser(
        prog=COMMAND,
        description="Exit 0 if every recipient's session has the message, 1 if any refused it, 2 if it could not tell. "
        "Sends a message from a timer or tool to named agents running on this machine. Agents use SendMessage instead.",
    )
    parser.add_argument(
        "--from",
        dest="sender",
        required=True,
        type=build_argparse_type(check_named_agent_start_argument),
        help="the timer's or tool's name, or the agent that set the timer",
    )
    parser.add_argument("--to", dest="recipients", required=True, type=build_argparse_type(parse_recipients), help="agents who must act, comma-separated")
    parser.add_argument("text", nargs="?", metavar="TEXT", help="the message (default: stdin)")
    parser.add_argument("--dry-run", action="store_true", help="show what would be sent; write and send nothing")
    return parser


def main(
    arguments: Sequence[str],
    folder: Path = DEFAULT_MESSAGES_FOLDER,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = datetime.now,
    wake_paths: WakePaths | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(arguments)
    wake_paths = wake_paths or WakePaths()
    output: dict[str, Any]
    try:
        text = args.text if args.text is not None else sys.stdin.read()
        if not text.strip():
            parser.error("the message is empty: pass TEXT or pipe it on stdin")
        if args.dry_run:
            output = plan_named_agent_message(args.recipients, folder, run, wake_paths)
        else:
            output = send_named_agent_message(args.sender, args.recipients, text, folder, run, now(), wake_paths)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output = {"output_state": "error", "changed": None, "reasons": [f"{type(error).__name__}: {error}"]}
    output["dry_run"] = args.dry_run
    print(json.dumps(output, indent=2, ensure_ascii=False))
    for reason in output["reasons"]:
        print(f"{TOOL_NAME}: {' '.join(reason.split())}", file=sys.stderr)
    return EXIT_CODES.get(output["output_state"], 2)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
