"""Send one checked request from ned-box to the user's Mac, for open_doc_on_mac and open_nn_leader_on_mac.

The request goes over ssh with the key ~/.ssh/id_ed25519_mac_side_action, which
the Mac admits only for its forced command, mac_request_from_ned_box_forced_command.py.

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
from pathlib import Path

from nn.identity_and_security.mac_requests import mac_request_from_ned_box_forced_command as forced_command

AGENTS_CONFIG_PATH = Path.home() / ".config" / "nn-agents" / "nn-agents.json"
# Give the Mac by mDNS name: the router assigns its address by DHCP, and the address changes.
MAC_SSH_DESTINATION_KEY = "mac_ssh_destination"
MAC_SIDE_ACTION_KEY = Path.home() / ".ssh" / "id_ed25519_mac_side_action"
SSH_EXIT_CONNECTION_FAILED = 255
SSH_TIMEOUT_SECONDS = 60.0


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
            errors="replace",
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


if __name__ == "__main__":
    print(
        "mac_request_send__common: nothing was sent, because this is a library. Run one of these on ned-box:\n"
        "uv run --project ~/NN python -m nn.identity_and_security.mac_requests.open_doc_on_mac URL\n"
        "uv run --project ~/NN python -m nn.identity_and_security.mac_requests.open_nn_leader_on_mac",
        file=sys.stderr,
    )
    raise SystemExit(2)
