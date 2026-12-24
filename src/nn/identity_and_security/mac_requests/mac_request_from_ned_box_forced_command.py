#!/usr/bin/env python3
"""Wake an NN agent that runs on this Mac, at ned-box's request.

Usage: SSH_ORIGINAL_COMMAND='<request>' /usr/bin/python3 -I ~/NN/src/nn/identity_and_security/mac_requests/mac_request_from_ned_box_forced_command.py

This program is the forced command of one line in the Mac's
~/.ssh/authorized_keys, the line that admits ned-box's key. That line also
carries `restrict` (no forwarding, no pty) and `from=`. sshd runs it in
place of whatever ned-box asked to run, and puts ned-box's request in
SSH_ORIGINAL_COMMAND. The request is never handed to a shell. sshd runs it with
the Mac's /usr/bin/python3 (3.9), outside uv, so it imports only the standard
library and uses no syntax newer than 3.9.

THE ONE ACCEPTED SHAPE:

    wake <agent>

- The verb is exactly `wake`, followed by exactly one word, which must be one
  of WAKE_AGENT_NAMES: `agy` or `nn-leader`. Anything else is refused.
- The agent's wake file, WAKE_DIRECTORY_UNDER_HOME/<agent> under the Mac's
  home, is replaced with one holding the current UTC time: written to a temp
  file in the same folder, then moved over it with os.replace, so a failed
  write leaves the old file whole. The agent's own session waits on that file
  and reads the scratchpad when it changes. THE READER CONTRACT: a waiter
  stat-polls the path (its modification time or content) and never watches
  the file itself (kqueue, fswatch), since each wake is a new file. No word of the request reaches the file's
  contents; the name only picks one of the fixed paths.
- Once the file is written, stdout carries the line `WAKE_ACK <agent>`, so
  ned-box can tell a real wake from an exit 0 by anything else (an old forced
  command, or a key line without one).

So the most this program can do is rewrite one of two fixed files under the
Mac's home with the time.

Every request, accepted or refused, is appended to REQUEST_LOG_PATH, so the
user can see what ned-box asked his Mac to do. An accepted request is logged
before the file is written, and a request that cannot be logged writes
nothing.

Output is plain text and the exit status below, not NN's usual JSON and 0/1/2
(NN Tool Writing__runbook §3): this runs under sshd on the Mac's Python 3.9,
and its caller, nn.identity_and_security.mac_requests.mac_agent_wake, is the JSON CLI.

Exit status: 0 woken; 2 refused (even when the refusal could not be logged,
which stderr then says); 3 an accepted request could not be logged, so nothing
was written; 6 the wake file could not be written.
"""

import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

PROGRAM = "mac-request-from-ned-box-forced-command"
REQUEST_LOG_PATH = Path.home() / ".claude" / "mac-window-opened-for-ned-box.log"
WAKE_VERB = "wake"
WAKE_AGENT_NAMES = ("agy", "nn-leader")
WAKE_DIRECTORY_UNDER_HOME = Path(".local") / "state" / "nn-agents" / "wake"
WAKE_ACK = "nn-wake-ack"

EXIT_WOKEN = 0
EXIT_REFUSED = 2
EXIT_LOG_UNWRITABLE = 3
EXIT_WAKE_FAILED = 6


class RequestRefused(Exception):
    pass


def utc_stamp():
    # Microseconds, so two wakes within one second still change a wake file's content.
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def wake_agent_name(request):
    """The agent a wake request names; raises RequestRefused. Checks the text alone, so ned-box can run it before sending."""
    if request is None:
        raise RequestRefused("no request: SSH_ORIGINAL_COMMAND is unset, so this login asked for an interactive shell, which this key is not allowed")
    words = request.split(" ")
    if words[0] != WAKE_VERB:
        raise RequestRefused(f"the request does not start with the verb {WAKE_VERB!r}, the only one this key may use")
    if len(words) != 2 or words[1] not in WAKE_AGENT_NAMES:
        raise RequestRefused(f"{WAKE_VERB} takes exactly one agent name, one of {', '.join(WAKE_AGENT_NAMES)}")
    return words[1]


def append_to_request_log(outcome, request):
    """Append one line; return the OSError's text when the line was not written, else None."""
    try:
        REQUEST_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with REQUEST_LOG_PATH.open("a") as log:
            log.write(f"{utc_stamp()} {outcome} {request!r}\n")
    except OSError as error:
        return str(error)
    return None


def replace_wake_file(wake_file, text):
    """Write text to a temp file beside wake_file, then move it over wake_file; on failure the old file stays whole."""
    handle, temp_path = tempfile.mkstemp(prefix=f".{wake_file.name}.", dir=str(wake_file.parent))
    try:
        with os.fdopen(handle, "w") as temp:
            temp.write(text)
        os.chmod(temp_path, 0o644)
        os.replace(temp_path, str(wake_file))
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def main():
    # sshd passes a forced command no arguments, so only a person running it by hand reaches this.
    if sys.argv[1:] in (["--help"], ["-h"]):
        print(__doc__)
        return 0
    request = os.environ.get("SSH_ORIGINAL_COMMAND")
    try:
        agent = wake_agent_name(request)
    except RequestRefused as refusal:
        log_error = append_to_request_log("refused", request)
        print(f"{PROGRAM}: nothing was done, because {refusal}.", file=sys.stderr)
        print(
            f"Send exactly: {WAKE_VERB} <agent>, naming one of {', '.join(WAKE_AGENT_NAMES)}; on ned-box, nn.identity_and_security.mac_requests.mac_agent_wake sends it.",
            file=sys.stderr,
        )
        if log_error:
            print(f"The refusal could not be added to the request log {REQUEST_LOG_PATH} either: {log_error}", file=sys.stderr)
        return EXIT_REFUSED
    log_error = append_to_request_log("accepted", request)
    if log_error:
        print(f"{PROGRAM}: {agent} was not woken, because the request could not be added to the request log {REQUEST_LOG_PATH}: {log_error}.", file=sys.stderr)
        print("Every request ned-box makes of the Mac is logged first. Tell the user this error.", file=sys.stderr)
        return EXIT_LOG_UNWRITABLE
    wake_file = Path.home() / WAKE_DIRECTORY_UNDER_HOME / agent
    try:
        wake_file.parent.mkdir(parents=True, exist_ok=True)
        replace_wake_file(wake_file, utc_stamp() + "\n")
    except OSError as error:
        log_error = append_to_request_log("wake-failed", request)
        print(f"{PROGRAM}: {agent} was not woken, because its wake file {wake_file} could not be written: {error}.", file=sys.stderr)
        print("Tell the user this error; the agent will not see new scratchpad entries until it is woken by hand.", file=sys.stderr)
        if log_error:
            print(f"The failure could not be added to the request log {REQUEST_LOG_PATH}: {log_error}", file=sys.stderr)
        return EXIT_WAKE_FAILED
    log_error = append_to_request_log("woken", request)
    print(f"{PROGRAM}: woke {agent} on the Mac by rewriting {wake_file}")
    print(f"{WAKE_ACK} {agent}")
    if log_error:
        print(
            f"{PROGRAM}: {agent} was woken, but the outcome could not be added to the request log {REQUEST_LOG_PATH}: {log_error}. Tell the user this error.",
            file=sys.stderr,
        )
    return EXIT_WOKEN


if __name__ == "__main__":
    sys.exit(main())
