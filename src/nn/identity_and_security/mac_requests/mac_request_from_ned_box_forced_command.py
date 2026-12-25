#!/usr/bin/env python3
"""Wake an NN agent on this Mac, or open a Google Doc in its browser, at ned-box's request.

Usage: SSH_ORIGINAL_COMMAND='<request>' /usr/bin/python3 -I ~/NN/src/nn/identity_and_security/mac_requests/mac_request_from_ned_box_forced_command.py

This program is the forced command of one line in the Mac's
~/.ssh/authorized_keys, the line that admits ned-box's key. That line also
carries `restrict` (no forwarding, no pty) and `from=`. sshd runs it in
place of whatever ned-box asked to run, and puts ned-box's request in
SSH_ORIGINAL_COMMAND. The request is never handed to a shell. sshd runs it with
the Mac's /usr/bin/python3 (3.9), outside uv, so it imports only the standard
library and uses no syntax newer than 3.9.

THE TWO ACCEPTED SHAPES. The first:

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

The second:

    open <url>

- The verb is exactly `open`, followed by exactly one word, a Google Docs
  document link that matches GOOGLE_DOC_URL_PATTERN in full:
  https://docs.google.com/document/d/ID, optionally with /edit, then ?tab=t.TAB,
  then #heading=h.HEADING. Export links, other hosts and other Google file types
  are refused.
- The link is given to OPEN_PROGRAM as its one argument, with no shell, and opens
  in the Mac's default browser. When it exits 0, stdout carries `OPEN_ACK <url>`.

So the most this program can do is rewrite one of two fixed files under the
Mac's home with the time, and show any Google Doc, whoever wrote it, in the
browser where the user is signed in, which may come to the front.

Every request, accepted or refused, is appended to REQUEST_LOG_PATH, so the
user can see what ned-box asked his Mac to do. An accepted request is logged
before anything is done, and a request that cannot be logged does
nothing.

Output is plain text and the exit status below, not NN's usual JSON and 0/1/2
(NN Tool Writing__runbook §3): this runs under sshd on the Mac's Python 3.9,
and its callers, mac_agent_wake and mac_doc_open in nn.identity_and_security.mac_requests, are the JSON CLIs.

Exit status: 0 woken or opened; 2 refused (even when the refusal could not be logged,
which stderr then says); 3 an accepted request could not be logged, so nothing
was done; 6 the wake file could not be written; 7 the link could not be opened.
"""

import os
import re
import subprocess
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
OPEN_VERB = "open"
GOOGLE_DOC_URL_PATTERN = re.compile(
    r"https://docs\.google\.com/document/d/[A-Za-z0-9_-]{20,100}(?:/edit(?:\?tab=t\.[a-z0-9]{1,40})?(?:#heading=h\.[a-z0-9]{1,40})?)?"
)
OPEN_PROGRAM = "/usr/bin/open"
OPEN_TIMEOUT_SECONDS = 30
OPEN_ACK = "nn-open-ack"

EXIT_WOKEN = 0
EXIT_REFUSED = 2
EXIT_LOG_UNWRITABLE = 3
EXIT_WAKE_FAILED = 6
EXIT_OPEN_FAILED = 7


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
        raise RequestRefused(f"the request does not start with {WAKE_VERB!r} or {OPEN_VERB!r}, the only verbs this key may use")
    if len(words) != 2 or words[1] not in WAKE_AGENT_NAMES:
        raise RequestRefused(f"{WAKE_VERB} takes exactly one agent name, one of {', '.join(WAKE_AGENT_NAMES)}")
    return words[1]


def google_doc_url(request):
    """The link an open request names; raises RequestRefused. Checks the text alone, so ned-box can run it before sending."""
    verb, _, url = request.partition(" ")
    if verb != OPEN_VERB or not GOOGLE_DOC_URL_PATTERN.fullmatch(url):
        raise RequestRefused(
            f"{OPEN_VERB} takes exactly one Google Docs link: https://docs.google.com/document/d/ID, optionally with /edit, then ?tab=t.TAB, then #heading=h.HEADING"
        )
    return url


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


def open_google_doc(request, url):
    """Open a checked, logged link in the default browser; return the exit status."""
    try:
        done = subprocess.run([OPEN_PROGRAM, url], check=False, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=OPEN_TIMEOUT_SECONDS)
        failure = None if done.returncode == 0 else f"{OPEN_PROGRAM} exited {done.returncode}: {done.stderr.strip()}"
    except (OSError, subprocess.TimeoutExpired) as error:
        failure = str(error)
    log_error = append_to_request_log("open-failed" if failure else "opened", request)
    if failure:
        print(f"{PROGRAM}: {url} may not have opened on the Mac: {failure}", file=sys.stderr)
        print("Give the user the link, so they can open it themselves.", file=sys.stderr)
    else:
        print(f"{OPEN_ACK} {url}")
    if log_error:
        print(f"{PROGRAM}: the outcome could not be added to the request log {REQUEST_LOG_PATH}: {log_error}. Tell the user this error.", file=sys.stderr)
    return EXIT_OPEN_FAILED if failure else 0


def main():
    # sshd passes a forced command no arguments, so only a person running it by hand reaches this.
    if sys.argv[1:] in (["--help"], ["-h"]):
        print(__doc__)
        return 0
    request = os.environ.get("SSH_ORIGINAL_COMMAND")
    url = agent = None
    try:
        if request is not None and request.split(" ")[0] == OPEN_VERB:
            url = google_doc_url(request)
        else:
            agent = wake_agent_name(request)
    except RequestRefused as refusal:
        log_error = append_to_request_log("refused", request)
        print(f"{PROGRAM}: nothing was done, because {refusal}.", file=sys.stderr)
        print(
            f"Send exactly: {WAKE_VERB} <agent>, naming one of {', '.join(WAKE_AGENT_NAMES)}, or {OPEN_VERB} <Google Docs link>; "
            "on ned-box, mac_agent_wake and mac_doc_open in nn.identity_and_security.mac_requests send them.",
            file=sys.stderr,
        )
        if log_error:
            print(f"The refusal could not be added to the request log {REQUEST_LOG_PATH} either: {log_error}", file=sys.stderr)
        return EXIT_REFUSED
    log_error = append_to_request_log("accepted", request)
    if log_error:
        print(f"{PROGRAM}: nothing was done, because the request could not be added to the request log {REQUEST_LOG_PATH}: {log_error}.", file=sys.stderr)
        print("Every request ned-box makes of the Mac is logged first. Tell the user this error.", file=sys.stderr)
        return EXIT_LOG_UNWRITABLE
    if url:
        return open_google_doc(request, url)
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
