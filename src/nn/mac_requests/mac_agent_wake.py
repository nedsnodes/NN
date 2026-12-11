"""Wake an NN agent that runs on the user's Mac, so it reads the scratchpad.

Usage, on ned-box: uv run --project ~/NN python -m nn.mac_requests.mac_agent_wake AGENT

where AGENT is agy or nn-leader. The Mac's ssh forced command,
mac_request_from_ned_box_forced_command.py, rewrites that agent's wake file,
~/.local/state/nn-agents/wake/AGENT, with the time; the agent's session waits on
the file and reads the scratchpad when it changes. named_agent_resume_daemon
runs this when a scratchpad entry names a Mac agent.

The request goes over ssh with the key ~/.ssh/id_ed25519_mac_side_action, which
the Mac admits for that forced command only. This program checks the request
with the forced command's own function first, so a request the Mac would
refuse is refused here, with the same reason, before any connection is made.

Exit status: 0 woken; 2 refused or bad usage; 1 not woken (the Mac could not be
reached, didn't answer in time, or couldn't write the file).

NN_MAC_SSH_DESTINATION overrides the Mac's address and NN_MAC_SSH_PROGRAM the ssh
program: the seams the tests use.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from nn.mac_requests import mac_request_from_ned_box_forced_command as forced_command

PROGRAM = "mac_agent_wake"
# By mDNS name: the router assigns the Mac its address by DHCP, and the address changes.
DEFAULT_MAC_SSH_DESTINATION = "el@edwards-macbook-air.local"
MAC_SIDE_ACTION_KEY = Path.home() / ".ssh" / "id_ed25519_mac_side_action"
SSH_EXIT_CONNECTION_FAILED = 255
SSH_TIMEOUT_SECONDS = 60.0

EXIT_WOKEN = 0
EXIT_NOT_WOKEN = 1
EXIT_USAGE_OR_REFUSED = 2


def ssh_command(request: str, destination: str, ssh_program: str = "ssh") -> list[str]:
    return [
        ssh_program,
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


def connection_failure_lines(stderr: str, destination: str, agent: str) -> list[str]:
    if "Permission denied" in stderr:
        return [
            f"{PROGRAM}: the Mac refused the key {MAC_SIDE_ACTION_KEY}, so {agent} was not woken.",
            "Tell nn-leader: the Mac's ~/.ssh/authorized_keys line for this key is missing or changed.",
        ]
    if "Host key verification failed" in stderr:
        return [
            f"{PROGRAM}: ned-box doesn't know the Mac's host key, so ssh stopped before connecting and {agent} was not woken.",
            f"Tell nn-leader; the one-time fix, on ned-box, is: ssh -o StrictHostKeyChecking=accept-new {destination} true (the Mac then refuses 'true', as expected).",
        ]
    return [
        f"{PROGRAM}: couldn't reach the Mac at {destination}, so {agent} was not woken: {stderr.strip() or 'ssh exited 255'}.",
        f"The Mac may be asleep or off the network; {agent} must be told by hand to read the scratchpad.",
    ]


def wake_mac_agent(agent: str, *, out: TextIO = sys.stdout, err: TextIO = sys.stderr) -> int:
    request = f"{forced_command.WAKE_VERB} {agent}"
    try:
        forced_command.wake_agent_name(request)
    except forced_command.RequestRefused as refusal:
        print(f"{PROGRAM}: no request was sent, because {refusal}.", file=err)
        return EXIT_USAGE_OR_REFUSED
    destination = os.environ.get("NN_MAC_SSH_DESTINATION") or DEFAULT_MAC_SSH_DESTINATION
    ssh_program = os.environ.get("NN_MAC_SSH_PROGRAM") or "ssh"
    try:
        result = subprocess.run(ssh_command(request, destination, ssh_program), check=False, capture_output=True, text=True, timeout=SSH_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        print(f"{PROGRAM}: ssh to the Mac at {destination} didn't finish within {SSH_TIMEOUT_SECONDS:g} seconds, so {agent} may not have been woken.", file=err)
        return EXIT_NOT_WOKEN
    except OSError as error:
        print(f"{PROGRAM}: couldn't run {ssh_program}, so {agent} was not woken: {error}.", file=err)
        return EXIT_NOT_WOKEN
    if result.returncode == SSH_EXIT_CONNECTION_FAILED:
        for line in connection_failure_lines(result.stderr, destination, agent):
            print(line, file=err)
        return EXIT_NOT_WOKEN
    out.write(result.stdout)
    err.write(result.stderr)
    if result.returncode == forced_command.EXIT_REFUSED:
        return EXIT_USAGE_OR_REFUSED
    return EXIT_WOKEN if result.returncode == 0 else EXIT_NOT_WOKEN


def main(argv: Sequence[str] | None = None, *, out: TextIO = sys.stdout, err: TextIO = sys.stderr) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments in (["--help"], ["-h"]):
        print(__doc__, file=out)
        return 0
    if len(arguments) != 1:
        print(f"usage: {PROGRAM} AGENT, naming one of {', '.join(forced_command.WAKE_AGENT_NAMES)}", file=err)
        return EXIT_USAGE_OR_REFUSED
    return wake_mac_agent(arguments[0], out=out, err=err)


if __name__ == "__main__":
    raise SystemExit(main())
