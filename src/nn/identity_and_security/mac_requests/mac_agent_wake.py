"""Wake an NN agent that runs on the user's Mac, so it reads the scratchpad.

Usage, on ned-box: uv run --project ~/NN python -m nn.identity_and_security.mac_requests.mac_agent_wake AGENT

where AGENT is agy; open_nn_leader_on_mac is for nn-leader. The Mac's ssh forced command,
mac_request_from_ned_box_forced_command.py, rewrites that agent's wake file,
~/.local/state/nn-agents/wake/AGENT, with the time; the agent's session waits on
the file and reads the scratchpad when it changes. named_agent_resume_daemon
runs this when a scratchpad entry names a Mac agent.

The request goes over ssh with the key ~/.ssh/id_ed25519_mac_side_action, which
the Mac admits for that forced command only. This program checks the request
with the forced command's own function first, so a request the Mac would
refuse is refused here, with the same reason, before any connection is made.

It prints one JSON object whose output_state is woken (exit 0: the Mac printed
its wake acknowledgement for that agent), refused (exit 1: ned-box or the Mac
refused the request), not_woken (exit 2: the Mac couldn't be reached, didn't
answer in time, couldn't write the file, exited 0 without the
acknowledgement, or failed without the forced command's own refusal) or error (exit 2),
with the reasons in a reasons list.

The Mac's ssh destination (LOGIN@HOST) is the key "mac_ssh_destination" in
~/.config/nn-agents/nn-agents.json on ned-box. It has no default, so NN's public
code names no machine or login; when it is missing, nothing is sent and the
result is error. NN_MAC_SSH_PROGRAM overrides the ssh program: the seam the tests use.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from nn.identity_and_security.mac_requests import mac_request_from_ned_box_forced_command as forced_command

PROGRAM = "mac_agent_wake"
AGENTS_CONFIG_PATH = Path.home() / ".config" / "nn-agents" / "nn-agents.json"
# Give the Mac by mDNS name: the router assigns its address by DHCP, and the address changes.
MAC_SSH_DESTINATION_KEY = "mac_ssh_destination"
MAC_SIDE_ACTION_KEY = Path.home() / ".ssh" / "id_ed25519_mac_side_action"
SSH_EXIT_CONNECTION_FAILED = 255
SSH_TIMEOUT_SECONDS = 60.0

EXIT_WOKEN = 0
EXIT_REFUSED = 1
EXIT_NOT_WOKEN = 2
_EXIT_BY_STATE = {"woken": EXIT_WOKEN, "refused": EXIT_REFUSED, "not_woken": EXIT_NOT_WOKEN, "error": EXIT_NOT_WOKEN}


def ssh_command(request: str, destination: str, ssh_program: str = "ssh") -> list[str]:
    return [
        ssh_program,
        "-F",
        "none",  # no ssh_config, so no other IdentityFile can log in outside the forced command
        "-i",
        str(MAC_SIDE_ACTION_KEY),
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        "--",
        destination,
        request,
    ]


def connection_failure_reasons(stderr: str, destination: str, not_done: str) -> list[str]:
    if "Permission denied" in stderr:
        return [
            f"The Mac refused the key {MAC_SIDE_ACTION_KEY}, so {not_done}.",
            "The Mac's ~/.ssh/authorized_keys line for this key is missing or changed.",
        ]
    if "Host key verification failed" in stderr:
        return [
            f"ned-box doesn't know the Mac's host key, so ssh stopped before connecting and {not_done}.",
            "To fix it, read the Mac's host key fingerprint on the Mac itself (ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub).",
            f"Add it to ned-box's ~/.ssh/known_hosts only if it matches the one ssh shows for {destination}.",
            "A host key that changed may mean another machine answers at that name.",
        ]
    return [
        f"Couldn't reach the Mac at {destination}, so {not_done}: {stderr.strip() or 'ssh exited 255'}.",
        "The Mac may be asleep or off the network.",
    ]


class MacSshDestinationMissing(Exception):
    pass


def read_mac_ssh_destination(config_path: Path) -> str:
    """Return LOGIN@HOST from the ned-box config, or raise MacSshDestinationMissing saying what to fix."""
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise MacSshDestinationMissing(f"can't read {config_path} ({error})") from error
    destination = config.get(MAC_SSH_DESTINATION_KEY) if isinstance(config, dict) else None
    if not isinstance(destination, str) or not re.fullmatch(r"[^\s@-]\S*@[^\s@]+", destination):
        raise MacSshDestinationMissing(f'{config_path} has no "{MAC_SSH_DESTINATION_KEY}": "LOGIN@HOST" (the Mac\'s ssh destination)')
    return destination


def wake_mac_agent(agent: str) -> dict[str, object]:
    """Send one wake; return the JSON result, whose output_state is woken, refused, not_woken or error."""
    request = f"{forced_command.WAKE_VERB} {agent}"
    result: dict[str, object] = {"output_state": "not_woken", "agent": agent, "request": request, "reasons": []}
    try:
        forced_command.wake_agent_name(request)
    except forced_command.RequestRefused as refusal:
        reasons = [f"No request was sent, because {refusal}."]
        if agent == "nn-leader":
            reasons.append("To open nn-leader, run: uv run --project ~/NN python -m nn.identity_and_security.mac_requests.open_nn_leader_on_mac")
        return {**result, "output_state": "refused", "reasons": reasons}
    result = send_checked_request(
        result, "woken", ack=f"{forced_command.WAKE_ACK} {agent}", not_done=f"{agent} was not woken", maybe_not_done=f"{agent} may not have been woken"
    )
    if result["output_state"] == "error":
        result["reasons"] = [*result["reasons"], "Tell nn-leader."]
    elif result["output_state"] == "not_woken":
        advice = "If these reasons name something to fix, tell nn-leader. named_agent_resume_daemon retries its own wakes; if you ran mac_agent_wake by hand, run it once more after the fix, or later."
        result["reasons"] = [*result["reasons"], advice]
    return result


def send_checked_request(
    result: dict[str, object], done_state: str, *, ack: str, not_done: str, maybe_not_done: str, dry_run: bool = False, timeout: float | None = None
) -> dict[str, object]:
    """Send result["request"], which the forced command's own check has passed, to the Mac.

    Return RESULT with its reasons, and output_state done_state (only when the Mac printed ACK), refused or error;
    any other failure keeps the output_state RESULT came with. The reasons say what is wrong; what to do is the caller's to add. A dry run stops before ssh and returns done_state.
    """
    request = str(result["request"])
    timeout = SSH_TIMEOUT_SECONDS if timeout is None else timeout
    try:
        destination = read_mac_ssh_destination(AGENTS_CONFIG_PATH)
    except MacSshDestinationMissing as missing:
        return {**result, "output_state": "error", "reasons": [f"No request was sent, because {missing}."]}
    if not MAC_SIDE_ACTION_KEY.is_file():
        # Without its -i file, ssh falls back to the default keys, which could log in outside the forced command.
        return {**result, "output_state": "error", "reasons": [f"No request was sent, because the key {MAC_SIDE_ACTION_KEY} is missing."]}
    if dry_run:
        return {**result, "output_state": done_state, "changed": True, "planned_actions": [f"send {request!r} to the Mac"]}
    ssh_program = os.environ.get("NN_MAC_SSH_PROGRAM") or "ssh"
    try:
        done = subprocess.run(
            ssh_command(request, destination, ssh_program),
            check=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="backslashreplace",  # the Mac may already have acted, so an unreadable byte must not hide its answer
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {
            **result,
            "reasons": [f"ssh to the Mac at {destination} didn't finish within {timeout:g} seconds, so {maybe_not_done}."],
        }
    except OSError as error:
        return {**result, "reasons": [f"Couldn't run {ssh_program}, so {not_done}: {error}."]}
    if done.returncode == SSH_EXIT_CONNECTION_FAILED:
        return {**result, "reasons": connection_failure_reasons(done.stderr, destination, not_done)}
    mac_said = [line for line in [*done.stdout.splitlines(), *done.stderr.splitlines()] if line.strip()]
    if done.returncode == 0:
        if ack in done.stdout.splitlines():
            return {**result, "output_state": done_state, "reasons": mac_said}
        return {
            **result,
            "reasons": [
                f"The Mac exited 0 but did not answer with {ack!r}, so {maybe_not_done}.",
                "The Mac's authorized_keys line for this key may not run NN's forced command.",
                *mac_said,
            ],
        }
    forced_command_answered = any(line.startswith(f"{forced_command.PROGRAM}: ") for line in done.stderr.splitlines())
    # Python exits 2 too, when it can't open the forced command's file, so a refusal counts only in the forced command's own words.
    if done.returncode == forced_command.EXIT_REFUSED and forced_command_answered:
        return {**result, "output_state": "refused", "reasons": mac_said}
    reasons = [f"The Mac's side exited {done.returncode}, so {maybe_not_done}."]
    if not forced_command_answered:
        reasons.append("The Mac may not be able to run NN's forced command; check that the file its authorized_keys line names exists.")
    return {**result, "reasons": [*reasons, *mac_said]}


def main(argv: Sequence[str] | None = None, *, out: TextIO = sys.stdout, err: TextIO = sys.stderr) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments in (["--help"], ["-h"]):
        print(__doc__, file=out)
        return 0
    if len(arguments) != 1:
        print(f"{PROGRAM}: usage: {PROGRAM} AGENT, naming one of {', '.join(forced_command.WAKE_AGENT_NAMES)}", file=err)
        return EXIT_NOT_WOKEN
    try:
        result = wake_mac_agent(arguments[0])
    except Exception as exc:  # noqa: BLE001 - top-level CLI boundary (NN Tool Writing__runbook §3)
        result = {"output_state": "error", "agent": arguments[0], "reasons": [f"unexpected error ({type(exc).__name__}): {exc}"]}
    if result["output_state"] != "woken":
        print(f"{PROGRAM}: {result['output_state']}: {' '.join(str(reason) for reason in result['reasons'])}", file=err)
    print(json.dumps(result), file=out)
    return _EXIT_BY_STATE[str(result["output_state"])]


if __name__ == "__main__":
    raise SystemExit(main())
