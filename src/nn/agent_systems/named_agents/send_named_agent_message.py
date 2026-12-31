"""Send a message from a timer or tool to named agents running on this machine.

Usage (without TEXT, or with - as TEXT, the message is read from stdin):
    uv run --project ~/NN python -m nn.agent_systems.named_agents.send_named_agent_message --from SENDER --to AGENT1,AGENT2 [--can_wait | --never_keep] [TEXT] [--dry-run]

Agents message each other with Claude Code's SendMessage tool. A plain program has no such tool, so this one saves
TEXT to a file in ~/.local/state/nn-agents/messages/ and, for each recipient, runs a short headless claude that sends
"Message from SENDER: read FILE and act on it." The model never copies TEXT, so it can't garble it, and success is
read from SendMessage's own result, not from what the model says.

A parked agent is started first, as for an agent's own SendMessage: the headless claude gets named_agent_message_wake_hook
on its command line, since it runs outside the repo and so doesn't load the repo's settings. If it can't be started, or runs on another machine, it is refused. The file stays
either way, as the record.

If claude fails before it has sent the message, as at a usage limit, or can't be started at all, TEXT is kept for that recipient instead. The recipient
gets it at its next prompt or from due_agent_messages_send, whichever comes first (waiting_messages__common.py). With --never_keep, on the Mac, or if the recipient isn't in nn-agents.json, it counts as refused.

--can_wait is for a message that nobody is held up by, from an agent or a program on ned-box. It only keeps TEXT, in that file and in
one for each recipient, and runs nothing: no model, no agent. The recipient gets it at its next prompt, or after a day as an ordinary
message (waiting_messages__common.py). It works for nn-leader too. The output_state is then "kept" (exit 0), "not_sent" (nothing was
kept: a recipient isn't a named agent, or this is the Mac) or "error" (kept lists the recipients for whom it was kept all the same).

Output is one JSON object on stdout: output_state "sent" (every recipient's session has the message, which isn't
proof that its agent read it), "kept" (every recipient has it or gets it later; see sent and kept), "not_sent" (at least one refused; see refused) or
"error" (at least one unknown; see sent, kept, refused and unknown). claude_failed lists those for whom claude failed before it sent the message, kept
or refused. Exit 0 for sent and kept, 1 for not_sent, 2 for error. --dry-run writes, starts and sends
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
from typing import Any

from nn.agent_systems.named_agents.named_agent_message_wake_hook import (
    HOOK_TIMEOUT_S,
    WakePaths,
    build_hook_settings,
    is_daemon_running,
    is_named_agent,
)
from nn.agent_systems.named_agents.named_agent_start_inputs import build_argparse_type, check_named_agent_start_argument
from nn.agent_systems.named_agents.waiting_messages__common import (
    AGENTS_STATE_FOLDER,
    NN_LEADER,
    WaitingMessage,
    build_waiting_message,
    keep_message,
    write_private_file,
)
from nn.common.claude_failure__common import find_claude_own_words
from nn.common.command_frame__common import ToolArgumentParser
from nn.common.nn_agents_config__common import NnAgentsConfigError, read_nn_agents_config
from nn.common.prompt_file__common import read_prompt_file

TOOL_NAME = "send_named_agent_message"
COMMAND = f"uv run --project ~/NN python -m nn.agent_systems.named_agents.{TOOL_NAME}"
DEFAULT_MESSAGES_FOLDER = AGENTS_STATE_FOLDER / "messages"
# Masters in NN Agent Instructions.
SENDER_PROMPT_FILE = Path(__file__).with_name("send_named_agent_message_sender__prompt.md")
RECIPIENT_PROMPT_FILE = Path(__file__).with_name("send_named_agent_message_recipient__prompt.md")
SENDING_MODEL = "claude-haiku-5-5"
CLAUDE_WORDS_MAX_CHARACTERS = 200
SEND_TIMEOUT_S = HOOK_TIMEOUT_S + 90  # the hook may wait for a start before the send
SEND_COMMAND_TIMEOUT_S = SEND_TIMEOUT_S + 30  # for the whole command, with up to 3 recipients messaged at once
EXIT_CODES = {"sent": 0, "kept": 0, "not_sent": 1}

Runner = Callable[..., subprocess.CompletedProcess]


def build_send_named_agent_message_command(sender: str, recipients: str, *, can_wait: bool = False, never_keep: bool = False) -> list[str]:
    """This tool's own command, for a program that sends through its command runner; recipients is comma-separated, and the text goes on stdin."""
    options = [*(["--can_wait"] if can_wait else []), *(["--never_keep"] if never_keep else [])]
    return [sys.executable, "-m", f"nn.agent_systems.named_agents.{TOOL_NAME}", "--from", sender, "--to", recipients, *options]


@dataclass(frozen=True)
class SendOutcome:
    """What a program that ran this tool needs to know."""

    sent: tuple[str, ...]  # the recipients that have the message, or for whom it was kept
    problem: str | None  # why each of the others doesn't
    refused: bool = False  # the others surely don't have it; False with a problem: for at least one of them nobody can tell
    claude_failed: bool = False  # for at least one recipient, before it sent the message, which was then kept or, with never_keep, refused

    @property
    def reached(self) -> bool:
        return bool(self.sent)


def run_send_named_agent_message(sender: str, recipients: str, text: str, run: Runner, *, can_wait: bool = False, never_keep: bool = False) -> SendOutcome:
    """Run this tool as a command through the caller's runner; recipients is comma-separated. Never raises for a failed send."""
    if can_wait and never_keep:
        raise ValueError("can_wait keeps the message, and never_keep forbids that")
    command = build_send_named_agent_message_command(sender, recipients, can_wait=can_wait, never_keep=never_keep)
    try:
        done = run(command, input=text, capture_output=True, text=True, timeout=SEND_COMMAND_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        return SendOutcome((), f"{TOOL_NAME} failed to finish: {type(error).__name__}: {error}")
    try:
        output = json.loads(done.stdout)
        sent = (*output.get("sent", []), *output.get("kept", []))
        missed = {**output.get("refused", {}), **output.get("unknown", {})}
        claude_failed = bool(output.get("claude_failed"))
    except (json.JSONDecodeError, AttributeError):
        sent, missed, claude_failed = (), {}, False
    if done.returncode == 0:
        return SendOutcome(tuple(recipients.split(",")), None, claude_failed=claude_failed)
    # Each reason is cut on its own, so that a long one can't hide the next recipient's.
    reasons = "; ".join(f"{name}: {reason[:300]}" for name, reason in missed.items()) or " ".join(done.stderr.split())[:300]
    return SendOutcome(sent, f"{TOOL_NAME} exit {done.returncode}: {reasons}", refused=done.returncode == 1, claude_failed=claude_failed)


class SendResultUnknownError(Exception):
    """The headless claude failed, or never called SendMessage as asked, so whether the message went is unknown."""


class ClaudeFailedError(Exception):
    """The headless claude never started, or ended with an error without a call of SendMessage, so the message surely didn't go. The text says why."""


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


def read_failure_before_send(stdout: str) -> str | None:
    """What claude said, if it ended with an error without a call of SendMessage; otherwise None."""
    failure = None
    for line in stdout.splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict):
            continue
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if any(block.get("type") == "tool_use" and block.get("name") == "SendMessage" for block in content or [] if isinstance(block, dict)):
            return None
        if record.get("type") == "result" and record.get("is_error") is True:
            said = find_claude_own_words(record)[:CLAUDE_WORDS_MAX_CHARACTERS]
            failure = f"claude said: {said}" if said else "claude gave no reason"
    return failure


def send_to_one_agent(sender: str, recipient: str, message: str, folder: Path, run: Runner, wake_paths: WakePaths) -> str | None:
    """None if sent, or the reason it was refused; ClaudeFailedError if it surely wasn't sent, SendResultUnknownError if it can't tell."""
    try:
        done = run(
            build_send_command(sender, recipient, message, wake_paths),
            capture_output=True,
            text=True,
            timeout=SEND_TIMEOUT_S,
            cwd=folder,
            stdin=subprocess.DEVNULL,
        )
    except OSError as error:
        raise ClaudeFailedError(f"claude couldn't be started: {type(error).__name__}: {error}") from error
    except subprocess.TimeoutExpired as error:
        raise SendResultUnknownError(f"the headless claude didn't finish in time: {error}") from error
    failure = read_failure_before_send(done.stdout)
    if failure:
        raise ClaudeFailedError(failure)
    try:
        return read_send_result(done.stdout, recipient, message)
    except SendResultUnknownError as error:
        raise SendResultUnknownError(f"{error} (claude exit {done.returncode}: {(done.stderr or done.stdout).strip()[-300:]})") from error


def save_message_file(folder: Path, sender: str, text: str, now: datetime) -> Path:
    file = folder / f"{now:%Y-%m-%d_%H%M%S}_{sender}_{uuid.uuid4().hex[:6]}.md"
    write_private_file(file, text.rstrip("\n") + "\n")
    return file


def keep_unsent_message(message: WaitingMessage, wake_paths: WakePaths, platform: str) -> str:
    """Keep a message that claude failed to send, for due_agent_messages_send to send at its next run. Return "" or why it can't be kept."""
    if platform == "darwin":
        return "a message can be kept only on ned-box"
    try:
        if message.recipient == NN_LEADER or message.recipient not in read_named_agents(wake_paths):
            return f"no program can send {message.recipient} a kept message"
        keep_message(message)
    except (OSError, NnAgentsConfigError) as error:
        return f"{type(error).__name__}: {error}"
    return ""


def send_named_agent_message(
    sender: str,
    recipients: list[str],
    text: str,
    folder: Path,
    run: Runner,
    now: Callable[[], datetime],
    wake_paths: WakePaths,
    state_folder: Path,
    platform: str,
    *,
    never_keep: bool,
) -> dict[str, Any]:
    file = save_message_file(folder, sender, text, now())
    message = read_prompt_file(RECIPIENT_PROMPT_FILE, sender=sender, file=file)
    output: dict[str, Any] = {"changed": True, "message_file": str(file), "sent": [], "kept": [], "refused": {}, "unknown": {}, "claude_failed": []}
    kept_reasons = []

    def keep(recipient: str) -> str:
        waiting = build_waiting_message(state_folder, sender, recipient, now().astimezone(), file, text.rstrip("\n"), is_due_at_once=True)
        return keep_unsent_message(waiting, wake_paths, platform)

    def send(recipient: str) -> tuple[str, str | None, bool]:
        """The list or object of output that recipient belongs in, the reason, and whether claude failed before it sent the message."""
        try:
            refusal = send_to_one_agent(sender, recipient, message, folder, run, wake_paths)
        except ClaudeFailedError as error:
            failure = f"claude failed before it sent the message; {error}"
            if never_keep:
                return "refused", f"{failure}.", True
            # Kept here, not once every send has ended, because the command may be stopped while it waits for the others.
            problem = keep(recipient)
            return ("refused", f"{failure}. It couldn't be kept for later: {problem}.", True) if problem else ("kept", failure, True)
        except SendResultUnknownError as error:
            return "unknown", str(error), False
        return "sent" if refusal is None else "refused", refusal, False

    with ThreadPoolExecutor(max_workers=3) as pool:
        for recipient, (state, reason, claude_failed) in zip(recipients, pool.map(send, recipients), strict=True):
            if claude_failed:
                output["claude_failed"].append(recipient)
            if state in ("sent", "kept"):
                output[state].append(recipient)
            else:
                output[state][recipient] = reason
            if state == "kept":
                kept_reasons.append(
                    f"The message for {recipient} is kept: {reason}. {recipient} gets it at its next prompt or from due_agent_messages_send, "
                    "whichever comes first, so don't send it again."
                )
    states = {"error": output["unknown"], "not_sent": output["refused"], "kept": output["kept"]}
    output["output_state"] = next((state for state, names in states.items() if names), "sent")
    output["reasons"] = (
        kept_reasons
        + [
            f"{name} didn't get the message: {reason} The text is in {file}. If you send it again, send it to {name} only."
            for name, reason in output["refused"].items()
        ]
        + [
            f"Unknown whether {name} got the message: {reason}. The text is in {file}; sending again may repeat it."
            for name, reason in output["unknown"].items()
        ]
    )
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
        description="Exit 0 if every recipient's session has the message or gets it later, 1 if any refused it, 2 if it could not tell. "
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
    parser.add_argument(
        "--never_keep",
        action="store_true",
        help="if claude fails before it has sent the message, count it as refused; without this, it is kept and sent later",
    )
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
) -> int:
    parser = build_parser()
    args = parser.parse_args(arguments)
    wake_paths = wake_paths or WakePaths()
    output: dict[str, Any]
    try:
        text = sys.stdin.read() if args.text in (None, "-") else args.text
        if not text.strip():
            parser.error("the message is empty: pass TEXT or pipe it on stdin")
        if args.can_wait and args.never_keep:
            parser.error("--can_wait keeps the message, and --never_keep forbids that: use only one of them")
        if args.can_wait:
            output = keep_named_agent_message(args.sender, args.recipients, text, folder, now(), wake_paths, state_folder, platform, dry_run=args.dry_run)
        elif args.dry_run:
            output = plan_named_agent_message(args.recipients, folder, run, wake_paths)
        else:
            output = send_named_agent_message(
                args.sender, args.recipients, text, folder, run, now, wake_paths, state_folder, platform, never_keep=args.never_keep
            )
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
