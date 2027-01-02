"""Claude Code PreToolUse hook on SendMessage: wake a parked named agent, so that the message reaches it.

Usage (from .claude/settings.json; stdin is the hook's JSON input):
    ~/NN/.venv/bin/python "$CLAUDE_PROJECT_DIR/src/nn/agent_systems/named_agents/named_agent_message_wake_hook.py" 2>/dev/null || true
Usage (how the Mac's hook asks ned-box over ssh):
    python3 named_agent_message_wake_hook.py --wake NAME --sender SENDER --over-remote-control

SendMessage reaches only a running session. When its `to` is NAME or "NAME [ref]", and NAME is in nn-agents.json's
agents, the hook makes sure that NAME can receive:
  1. NAME can receive once no NAME-park session exists and NAME's Claude Code session accepts connections on its
     messaging socket (find_live_session, which also finds it under another name). NAME-park matters because named_agent_park ends NAME's session while it is still live, so a
     message sent then would be lost. If NAME can receive, the send goes ahead at once.
  2. Otherwise the hook writes a request file, which named_agent_wake_daemon looks for every second. The daemon starts
     NAME, or writes a reply file saying why it can't. The hook waits for either, then withdraws the request.
  3. If the daemon refuses, isn't running, or NAME can't receive within WAKE_DEADLINE_S, the hook denies the send and
     says why. It must decide before the settings' timeout, because Claude Code lets a send go when its hook times out.
The send then goes to that session's socket (`to` becomes "uds:" and its path), not to its name. Claude Code lists a
session that has just started twice, once more over Remote Control, and refuses its name as ambiguous; and a [ref] is
out of date once NAME has restarted, so "NAME [ref]" goes to NAME's present session whatever the ref. Only a sender in
bypassPermissions mode gets this, because auto mode can deny a call that a hook changed.
Any other `to` (a subagent, main, a bridge: or uds: address, an agent on the Mac) goes ahead unchanged, except nn-leader.

On ned-box, a send to nn-leader, which runs on the Mac, first runs OPEN_NN_LEADER_MODULE. That opens nn-leader if it is
closed and returns its Remote Control session ID. The send then goes to "bridge:" and that ID, because the desktop app
can give nn-leader's session another title. The hook does this only if nn-agents.json has mac_ssh_destination, so a test
with a config of its own never opens the real nn-leader. For every send to a bridge: address, the hook also tells the
sender (additionalContext) that an unconfirmed delivery is normal, because some senders took it for a failure and sent
their message again.

On the Mac, the hook runs this file on ned-box over ssh, if the Mac's nn-agents.json has ned_box_ssh_destination, and
there it also waits until NAME's session has joined Remote Control, which is how the Mac reaches it. The send then goes
ahead unchanged, and the hook tells the sender the session's bridge: address, for the case that SendMessage refuses the
name: Claude Code's Remote Control list can still hold an ended session of the same name, or show NAME under another title
after it was connected again. The hook doesn't change `to` there, because nn-leader doesn't run in bypassPermissions mode.
If ssh fails, the send goes ahead, and SendMessage says itself whether NAME can be reached.

--wake prints one JSON object: output_state "can_receive" (exit 0), "not_a_named_agent" (exit 0), "refused" (exit 1),
"config_unreadable" or "error" (exit 2), with reasons. If nn-agents.json can't be read, the hook lets the send go and tells the sender. With --over-remote-control, can_receive also has bridge_session_id. The hook always exits 0.

It is stdlib only and is run by path, so each worktree's settings and code match and no install step is needed.
"""

import argparse
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

TOOL_NAME = "named_agent_message_wake_hook"
# Long enough for a park helper to end an idle NAME (20 s) and for a start behind a few others.
# A NAME still working on a late message can take longer to park; then the sender is told so.
WAKE_DEADLINE_S = 180
SSH_TIMEOUT_S = WAKE_DEADLINE_S + 10  # the hook's timeout in .claude/settings.json is 10 more
CHECK_EVERY_S = 0.5
NN_LEADER = "nn-leader"
# What claude -p writes, as for a mini-agent. A terminal session has "cli", and one in the desktop app "claude-desktop".
PROGRAM_ENTRYPOINT = "sdk-cli"
MAC_SSH_DESTINATION_KEY = "mac_ssh_destination"  # in nn-agents.json; OPEN_NN_LEADER_MODULE reads it too
# Run as a program, because this file is stdlib only. It has its own, shorter time limit.
OPEN_NN_LEADER_MODULE = "nn.identity_and_security.mac_requests.open_nn_leader_on_mac"
OPEN_NN_LEADER_TIMEOUT_S = 150
REQUEST_SUFFIX = ".request.json"
REPLY_SUFFIX = ".reply.json"
DAEMON_PID_FILE_NAME = "daemon.pid"
PARK_SESSION_SUFFIX = "-park"
SCRIPT_ON_NED_BOX = "NN/src/nn/agent_systems/named_agents/named_agent_message_wake_hook.py"  # from the home folder, where ssh starts
NAME_AND_REF_PATTERN = re.compile(r"(?P<name>[A-Za-z0-9][A-Za-z0-9_-]*)(?: \[[0-9a-f]+\])?")
BRIDGE_PREFIX = "bridge:"
CONFIG_UNREADABLE = "config_unreadable"  # output_state of --wake
UNCONFIRMED_DELIVERY_NOTE = (
    "This message goes to a session on another machine. An unconfirmed delivery is normal there and no sign of failure, "
    "so don't send the message again by any route."
)

Runner = Callable[..., subprocess.CompletedProcess]


class ConfigUnreadableError(Exception):
    """nn-agents.json is there but can't be used, so nobody knows who is a named agent; the message names the file."""


@dataclass(frozen=True)
class WakeResult:
    """Either the session that can receive, or why none can."""

    session: dict | None = None
    refusal: str | None = None


def wake_requests_folder(wake_daemon_state_file: Path) -> Path:
    """Beside the daemon's state file, so a test's daemon with its own state file never serves the real daemon's requests."""
    return wake_daemon_state_file.with_name(wake_daemon_state_file.name + ".wake-requests")


@dataclass(frozen=True)
class WakePaths:
    config: Path = field(default_factory=lambda: Path.home() / ".config" / "nn-agents" / "nn-agents.json")
    requests: Path = field(default_factory=lambda: wake_requests_folder(Path.home() / ".local" / "state" / "nn-agents" / "named_agent_wake_daemon_state.json"))
    sessions: Path = field(default_factory=lambda: Path.home() / ".claude" / "sessions")
    worktrees: Path = field(default_factory=lambda: Path.home() / "NN-worktrees")


def write_json_atomically(path: Path, payload: dict) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}")
    temporary.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def accepts_connections(socket_path: str) -> bool:
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(2)
        try:
            client.connect(socket_path)
        except OSError:
            return False
    return True


def read_session_records(sessions: Path) -> list[dict]:
    """What Claude Code's files say of the running sessions."""
    records = []
    for file in sessions.glob("*.json"):
        try:
            record = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # the session just ended, or is being written
        if isinstance(record, dict):
            records.append(record)
    return records


def is_same_name(one: object, other: str) -> bool:
    """Whether they differ at most in capitals and in -, _ and spaces, as after the user renamed a session in the Claude app."""

    def simplify(name: str) -> str:
        return name.casefold().replace("-", "_").replace(" ", "_")

    return isinstance(one, str) and simplify(one) == simplify(other)


def runs_in_folder(session: dict, folder: Path) -> bool:
    """Whether the session runs in folder or below it, and isn't a claude -p, which an agent may have started there itself."""
    cwd = session.get("cwd")
    return isinstance(cwd, str) and Path(cwd).is_relative_to(folder) and session.get("entrypoint") != PROGRAM_ENTRYPOINT


def find_live_session(name: str, sessions: Path, worktrees: Path) -> dict | None:
    """Claude Code's own record of the agent's running session whose messaging socket accepts connections.

    A session can have lost the agent's name: the user can change it in the Claude app, and /branch changes it too. So the ways to find it
    are tried in this order, and of several sessions that one way finds, the newest counts.
    """
    records = sorted(read_session_records(sessions), key=lambda session: session.get("startedAt") or 0, reverse=True)
    ways: list[Callable[[dict], bool]] = [
        lambda session: session.get("name") == name,
        lambda session: is_same_name(session.get("name"), name),
        lambda session: runs_in_folder(session, worktrees / name),
        lambda session: any(former.get("name") == name for former in session.get("formerNames") or []),
    ]
    return next((session for is_found in ways for session in records if is_found(session) and has_open_socket(session)), None)


def has_open_socket(session: dict) -> bool:
    socket_path = session.get("messagingSocketPath")
    return bool(socket_path) and accepts_connections(socket_path)


def find_receiving_session(name: str, paths: WakePaths, run: Runner, *, over_remote_control: bool) -> dict | None:
    """The session in which name can receive a message now, or None."""
    if is_parking(name, run):  # first: a park that ends after this check takes its old session with it
        return None
    session = find_live_session(name, paths.sessions, paths.worktrees)
    return session if session and (not over_remote_control or session.get("bridgeSessionId")) else None


def is_parking(name: str, run: Runner) -> bool:
    return run(["tmux", "has-session", "-t", f"={name}{PARK_SESSION_SUFFIX}"], capture_output=True, timeout=15).returncode == 0


def is_daemon_running(requests: Path) -> bool:
    try:
        os.kill(int((requests / DAEMON_PID_FILE_NAME).read_text(encoding="utf-8")), 0)
    except (OSError, ValueError):
        return False
    return True


def read_reply(file: Path) -> str | None:
    try:
        return str(json.loads(file.read_text(encoding="utf-8"))["reason"])
    except FileNotFoundError:
        return None


def wake_named_agent(
    name: str,
    sender: str,
    paths: WakePaths,
    *,
    over_remote_control: bool = False,
    run: Runner = subprocess.run,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> WakeResult:
    """Return the session once name can receive a message, or why it can't, with what the sender should do."""
    session = find_receiving_session(name, paths, run, over_remote_control=over_remote_control)
    if session:
        return WakeResult(session)
    if not is_daemon_running(paths.requests):
        return WakeResult(
            refusal=f"{name} isn't running, or is parking, and named_agent_wake_daemon, which would start it, isn't running on ned-box. "
            "Tell nn-leader. To see why, run on ned-box: XDG_RUNTIME_DIR=/run/user/$(id -u) systemctl --user status nn-named-agent-wake-daemon. "
            "Send again once it runs."
        )
    deadline = clock() + WAKE_DEADLINE_S
    request_id = uuid.uuid4().hex
    request, reply = paths.requests / (request_id + REQUEST_SUFFIX), paths.requests / (request_id + REPLY_SUFFIX)
    write_json_atomically(request, {"name": name, "sender": sender, "expires_at": deadline})
    try:
        while clock() < deadline:
            sleep(CHECK_EVERY_S)
            session = find_receiving_session(name, paths, run, over_remote_control=over_remote_control)
            if session:
                return WakeResult(session)
            reason = read_reply(reply)
            if reason is not None:
                return WakeResult(refusal=reason)
    finally:
        request.unlink(missing_ok=True)
        reply.unlink(missing_ok=True)
    who_helps = "coordination_manager" if name == "agent_systems_manager" else "agent_systems_manager"
    if_it_fails_again = f"If that fails too, tell {who_helps} with SendMessage"
    if is_parking(name, run):
        return WakeResult(
            refusal=f"{name} is finishing its last turn before it parks, and can't receive a message until it has. That usually takes a few minutes, and at most 30. Send again then."
        )
    if over_remote_control and find_live_session(name, paths.sessions, paths.worktrees):
        return WakeResult(
            refusal=f"{name} runs, but isn't on Remote Control, so no message from the Mac can reach it. The program named_agents_reconnect_and_continue "
            f"usually connects it again within a few minutes.\nSend again once, in about 10 minutes.\n{if_it_fails_again}."
        )
    return WakeResult(
        refusal=f"{name} couldn't receive a message within {WAKE_DEADLINE_S} s of being asked to start.\n"
        f"Send again once.\n{if_it_fails_again}, and look at it on ned-box with: tmux capture-pane -p -t '={name}:'"
    )


def read_config(path: Path) -> dict:
    """nn-agents.json, or {} without one, as on a machine with no named agents. Raises ConfigUnreadableError if it is there but can't be used."""
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise ConfigUnreadableError(f"{path} can't be read: {type(error).__name__}: {error}") from error
    if not isinstance(config, dict):
        raise ConfigUnreadableError(f"{path} holds no JSON object")
    return config


def read_recipient_name(to: object) -> str | None:
    match = NAME_AND_REF_PATTERN.fullmatch(to.strip()) if isinstance(to, str) else None
    return match["name"] if match else None


def decide_send_from_mac(name: str, sender: str, destination: str, run: Runner) -> dict | None:
    """Run --wake on ned-box. Deny the send if name can't receive, or give the sender its session's address; None if there is nothing to say."""
    remote = shlex.join(["python3", SCRIPT_ON_NED_BOX, "--wake", name, "--sender", sender, "--over-remote-control"])
    command = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", destination, remote]
    try:
        done = run(command, capture_output=True, text=True, timeout=SSH_TIMEOUT_S, stdin=subprocess.DEVNULL)
        answer = json.loads(done.stdout)
        if answer["output_state"] == CONFIG_UNREADABLE:
            return build_unreadable_config_note(name, f"On ned-box, {' '.join(answer['reasons'])}")
        if answer["output_state"] in ("refused", "error"):
            return build_denial(" ".join(answer["reasons"]))
        session_id = answer.get("bridge_session_id")  # missing for an agent that isn't on ned-box, or if ned-box has older code
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        return None
    if not session_id:
        return None
    return {"additionalContext": f"If SendMessage refuses the name {name}, send to {BRIDGE_PREFIX}{session_id} instead."}


def decide_nn_leader_send(tool_input: dict, permission_mode: str | None, run: Runner) -> dict:
    """Open nn-leader on the Mac if it is closed, then send to its Remote Control session, or deny the send."""
    command = [sys.executable, "-m", OPEN_NN_LEADER_MODULE]
    try:
        done = run(command, capture_output=True, text=True, timeout=OPEN_NN_LEADER_TIMEOUT_S, stdin=subprocess.DEVNULL)
        answer = json.loads(done.stdout)
        state, session_id, reasons = answer["output_state"], answer["bridge_session_id"], " ".join(answer["reasons"])
        if not isinstance(session_id, str):
            raise TypeError(f"bridge_session_id isn't text: {session_id!r}")
    except Exception as error:  # noqa: BLE001 - denied, because a send to nn-leader's name can reach nobody
        return build_denial(describe_failure(NN_LEADER, error))
    if state not in ("opened", "already_open"):
        retry = "Send again once; if that is refused too, tell" if state == "not_opened" else "Don't send again. Tell"
        return build_denial(f"nn-leader couldn't be opened on the Mac ({state}): {reasons} {retry} coordination_manager.")
    if not session_id:
        return build_denial(
            "nn-leader is open on the Mac but isn't on Remote Control, so SendMessage can't reach it now. Don't send again with SendMessage. "
            "Put the message in a file on ned-box and run this instead, which works without Remote Control: "
            "uv run --project ~/NN python -m nn.agent_systems.named_agents.send_named_agent_message --from YOUR_NAME --to nn-leader --can_wait < FILE\n"
            "nn-leader gets it at its next prompt. If somebody is held up until then, also tell coordination_manager."
        )
    address = f"{BRIDGE_PREFIX}{session_id}"
    if permission_mode != "bypassPermissions":
        return build_denial(f"nn-leader is open on the Mac, but its name may not reach it. Send the message to this address instead: {address}")
    return {"updatedInput": {**tool_input, "to": address}, "additionalContext": UNCONFIRMED_DELIVERY_NOTE}


def decide(event: dict, paths: WakePaths, run: Runner = subprocess.run, platform: str = sys.platform, sender: str | None = None) -> dict | None:
    """Return the hook's decision (deny the send, change its address, tell the sender something), or None to let it go as it is.

    Without a sender, it is named after the session's folder.
    """
    tool_input = event.get("tool_input") or {}
    to = tool_input.get("to")
    if not tool_input.get("message"):  # with no message it only subscribes to NAME's next idle notice
        return None
    if platform != "darwin" and isinstance(to, str) and to.strip().startswith(BRIDGE_PREFIX):
        return {"additionalContext": UNCONFIRMED_DELIVERY_NOTE}
    name = read_recipient_name(to)
    if name is None:
        return None
    sender = sender or Path(event.get("cwd") or "unknown").name
    try:
        config = read_config(paths.config)
    except ConfigUnreadableError as error:
        return None if name == "main" else build_unreadable_config_note(name, str(error))
    if platform == "darwin":
        destination = config.get("ned_box_ssh_destination")
        if name == "main" or not destination:
            return None
        return decide_send_from_mac(name, sender, destination, run)
    if name not in config.get("agents", {}):
        if name == NN_LEADER and config.get(MAC_SSH_DESTINATION_KEY):
            return decide_nn_leader_send(tool_input, event.get("permission_mode"), run)
        return None
    try:
        result = wake_named_agent(name, sender, paths, run=run)
    except Exception as error:  # noqa: BLE001 - denied, because a send to a parking agent would be lost with no error
        return build_denial(describe_failure(name, error))
    if result.session is None:
        return build_denial(result.refusal)
    if event.get("permission_mode") != "bypassPermissions":
        return None
    # With no permissionDecision, so the usual permission rules still apply.
    return {"updatedInput": {**tool_input, "to": f"uds:{result.session['messagingSocketPath']}"}}


def build_denial(reason: str) -> dict:
    return {"permissionDecision": "deny", "permissionDecisionReason": f"Message not sent. {reason}"}


def build_unreadable_config_note(name: str, problem: str) -> dict:
    """What the sender must know of a send that goes ahead all the same, because the name may be a subagent's."""
    return {
        "additionalContext": f"{problem}. That file lists the named agents, so if {name} is one and is parked, it wasn't started and may not get this message. "
        "Tell agent_systems_manager, or nn-leader if you send to agent_systems_manager, that the file must be repaired."
    }


def describe_failure(name: str, error: Exception) -> str:
    return f"{TOOL_NAME} failed while waking {name}: {type(error).__name__}: {error}. Tell coordination_manager."


def print_wake_result(name: str, sender: str, paths: WakePaths, *, over_remote_control: bool) -> int:
    try:
        if name not in read_config(paths.config).get("agents", {}):
            print(json.dumps({"output_state": "not_a_named_agent", "reasons": []}))
            return 0
    except ConfigUnreadableError as error:
        print(f"{TOOL_NAME}: {error}", file=sys.stderr)
        print(json.dumps({"output_state": CONFIG_UNREADABLE, "reasons": [str(error)]}))
        return 2
    try:
        result = wake_named_agent(name, sender, paths, over_remote_control=over_remote_control)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        reason = describe_failure(name, error)
        print(f"{TOOL_NAME}: {reason}", file=sys.stderr)
        print(json.dumps({"output_state": "error", "reasons": [reason]}))
        return 2
    if result.session is None:
        print(json.dumps({"output_state": "refused", "reasons": [result.refusal]}))
        return 1
    address = {"bridge_session_id": result.session["bridgeSessionId"]} if over_remote_control else {}
    print(json.dumps({"output_state": "can_receive", "reasons": [], **address}))
    return 0


def main(arguments: list[str], paths: WakePaths | None = None) -> int:
    paths = paths or WakePaths()
    parser = argparse.ArgumentParser(
        prog=TOOL_NAME, allow_abbrev=False, description="Exit 0 if NAME can receive a message (or, as a hook, always), 1 if it can't, 2 if it could not tell."
    )
    parser.add_argument("--wake", metavar="NAME", help="wake NAME and print the result, instead of reading a hook's input on stdin")
    parser.add_argument("--sender", help="who is sending, for the daemon's log (default: the name of the session's folder)")
    parser.add_argument("--over-remote-control", action="store_true", help="with --wake: also wait until NAME has joined Remote Control")
    args = parser.parse_args(arguments)
    if args.wake:
        return print_wake_result(args.wake, args.sender or "unknown", paths, over_remote_control=args.over_remote_control)
    decision = decide(json.load(sys.stdin), paths, sender=args.sender)
    if decision:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", **decision}}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
