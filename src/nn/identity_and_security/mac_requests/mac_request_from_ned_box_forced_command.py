#!/usr/bin/env python3
"""Open nn-leader, or open a Google Doc in the browser, on this Mac, at ned-box's request.

Usage: SSH_ORIGINAL_COMMAND='<request>' /usr/bin/python3 -I ~/NN/src/nn/identity_and_security/mac_requests/mac_request_from_ned_box_forced_command.py

This program is the forced command of one line in the Mac's
~/.ssh/authorized_keys, the line that admits ned-box's key. That line also
carries `restrict` (no forwarding, no pty) and `from=`. sshd runs it in
place of whatever ned-box asked to run, and puts ned-box's request in
SSH_ORIGINAL_COMMAND. The request is never handed to a shell. sshd runs it with
the Mac's /usr/bin/python3 (3.9), outside uv, so it imports only the standard
library and uses no syntax newer than 3.9.

THE TWO ACCEPTED SHAPES. The first:

    open <document ID>

- The verb is exactly `open`, followed by exactly one word, a Google Docs
  document ID that matches GOOGLE_DOC_ID_PATTERN in full. This program builds the
  link itself, GOOGLE_DOC_URL_START + ID + /edit, so ned-box chooses nothing else in it.
- OPEN_PROGRAM gets an argument list, with no shell, and opens the link in BROWSER,
  which isn't the Mac's default browser. When it exits 0, stdout carries `OPEN_ACK <ID>`.

The second:

    wake nn-leader

- It starts the launchd job OPEN_NN_LEADER_JOB, always the same and with nothing from the
  request, which opens nn-leader if it is closed (nn_leader_start_on_message.py). This
  program waits for the answer that the job adds to its file. When nn-leader is
  open, stdout carries that answer, a JSON line, and then OPEN_NN_LEADER_ACK.

So the most this program can do is start that one job, and show any Google Doc, whoever wrote it, in the
browser where the user is signed in, which may come to the front.

Every request, accepted or refused, is appended to REQUEST_LOG_PATH, so the
user can see what ned-box asked his Mac to do. An accepted request is logged
before anything is done, and a request that cannot be logged does
nothing.

Output is plain text and the exit status below, not NN's usual JSON and 0/1/2
(NN Tool Writing__runbook §3): this runs under sshd on the Mac's Python 3.9,
and its callers, open_nn_leader_on_mac and open_doc_on_mac in nn.identity_and_security.mac_requests, are the JSON CLIs.

Exit status: 0 opened or already open; 2 refused (even when the refusal could not be logged,
which stderr then says); 3 the request could not be logged, so nothing was done; 7 the doc could not be opened; 8 nn-leader is not known to be open.
"""

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

PROGRAM = "mac-request-from-ned-box-forced-command"
REQUEST_LOG_PATH = Path.home() / ".claude" / "mac-window-opened-for-ned-box.log"
OPEN_VERB = "open"
GOOGLE_DOC_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{20,100}")
GOOGLE_DOC_URL_START = "https://docs.google.com/document/d/"
OPEN_PROGRAM = "/usr/bin/open"
BROWSER = "Brave Browser"
OPEN_TIMEOUT_SECONDS = 30
OPEN_ACK = "nn-open-ack"
OPEN_NN_LEADER_REQUEST = "wake nn-leader"
OPEN_NN_LEADER_ACK = "nn-leader-open-ack"
OPEN_NN_LEADER_JOB = "com.nedsnodes.nn-leader-open"
OPEN_NN_LEADER_ANSWERS_UNDER_HOME = Path(".local") / "state" / "nn-agents" / "nn-leader-open.jsonl"
OPEN_NN_LEADER_TIMEOUT_SECONDS = 125
OPEN_NN_LEADER_LOOK_SECONDS = 0.5
LAUNCHCTL_PROGRAM = "/bin/launchctl"

EXIT_REFUSED = 2
EXIT_LOG_UNUSABLE = 3
EXIT_OPEN_FAILED = 7
EXIT_NN_LEADER_NOT_OPEN = 8


class RequestRefused(Exception):
    pass


def utc_stamp():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def google_doc_id(request):
    """The document ID an open request names; raises RequestRefused. Checks the text alone, so ned-box can run it before sending."""
    verb, _, doc_id = request.partition(" ")
    if verb != OPEN_VERB:
        raise RequestRefused(
            f"the request is neither {OPEN_NN_LEADER_REQUEST!r} nor {OPEN_VERB!r} with a Google Docs document ID, all that this key may ask for"
        )
    if not GOOGLE_DOC_ID_PATTERN.fullmatch(doc_id):
        raise RequestRefused(f"{OPEN_VERB} takes exactly one Google Docs document ID: 20 to 100 letters, digits, - and _")
    return doc_id


def append_to_request_log(outcome, request):
    """Append one line; return the OSError's text when the line was not written, else None."""
    try:
        REQUEST_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with REQUEST_LOG_PATH.open("a") as log:
            log.write(f"{utc_stamp()} {outcome} {request!r}\n")
    except OSError as error:
        return str(error)
    return None


def open_google_doc(request, doc_id):
    """Open a checked, logged document in BROWSER; return the exit status."""
    url = f"{GOOGLE_DOC_URL_START}{doc_id}/edit"
    try:
        done = subprocess.run(
            [OPEN_PROGRAM, "-a", BROWSER, url], check=False, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=OPEN_TIMEOUT_SECONDS
        )
        failure = None if done.returncode == 0 else f"{OPEN_PROGRAM} exited {done.returncode}: {done.stderr.strip()}"
    except (OSError, subprocess.TimeoutExpired) as error:
        failure = str(error)
    log_error = append_to_request_log("open-failed" if failure else "opened", request)
    if failure:
        print(f"{PROGRAM}: {url} may not have opened on the Mac: {failure}", file=sys.stderr)
        print("Give the user the link, so they can open it themselves.", file=sys.stderr)
    else:
        print(f"{OPEN_ACK} {doc_id}")
    if log_error:
        print(f"{PROGRAM}: the outcome could not be added to the request log {REQUEST_LOG_PATH}: {log_error}. Tell the user this error.", file=sys.stderr)
    return EXIT_OPEN_FAILED if failure else 0


def read_nn_leader_answer(asked_at):
    """The newest answer of the job, or None if it was given before asked_at or isn't whole yet."""
    try:
        last = (Path.home() / OPEN_NN_LEADER_ANSWERS_UNDER_HOME).read_text(errors="replace").splitlines()[-1]
        answer = json.loads(last)
        # Both times are UTC with microseconds, so their first 26 characters sort as text.
        return answer if answer["time"][:26] > asked_at[:26] else None
    except (OSError, ValueError, LookupError, TypeError):
        return None


def open_nn_leader(request):
    """Have launchd's job open nn-leader, wait for its answer, and return the exit status."""
    asked_at = utc_stamp()
    deadline = time.monotonic() + OPEN_NN_LEADER_TIMEOUT_SECONDS
    answer = None
    failure = f"the job {OPEN_NN_LEADER_JOB} gave no answer within {OPEN_NN_LEADER_TIMEOUT_SECONDS} seconds; nn-leader may still open"
    try:
        done = subprocess.run(
            [LAUNCHCTL_PROGRAM, "kickstart", f"gui/{os.getuid()}/{OPEN_NN_LEADER_JOB}"],
            check=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=OPEN_TIMEOUT_SECONDS,
        )
        if done.returncode != 0:
            failure = f"launchctl couldn't start the job {OPEN_NN_LEADER_JOB} (exit {done.returncode}: {done.stderr.strip()})"
            deadline = 0
    except (OSError, subprocess.TimeoutExpired) as error:
        failure = str(error)
        deadline = 0
    while answer is None and time.monotonic() < deadline:
        time.sleep(OPEN_NN_LEADER_LOOK_SECONDS)
        answer = read_nn_leader_answer(asked_at)
    state = answer.get("output_state") if answer else None
    is_open = state in ("opened", "already_open")
    if answer and not is_open:
        failure = "; ".join(str(reason) for reason in answer.get("reasons", []))
    log_error = append_to_request_log(state.replace("_", "-") if is_open else "open-failed", request)
    if is_open:
        print(json.dumps(answer))
        print(OPEN_NN_LEADER_ACK)
    else:
        print(f"{PROGRAM}: nn-leader isn't known to be open: {failure}.", file=sys.stderr)
    if log_error:
        print(f"{PROGRAM}: the outcome could not be added to the request log {REQUEST_LOG_PATH}: {log_error}. Tell the user this error.", file=sys.stderr)
    return 0 if is_open else EXIT_NN_LEADER_NOT_OPEN


def main():
    # sshd passes a forced command no arguments, so only a person running it by hand reaches this.
    if sys.argv[1:] in (["--help"], ["-h"]):
        print(__doc__)
        return 0
    request = os.environ.get("SSH_ORIGINAL_COMMAND")
    doc_id = None
    try:
        if request is None:
            raise RequestRefused("no request: SSH_ORIGINAL_COMMAND is unset, so this login asked for an interactive shell, which this key is not allowed")
        if request != OPEN_NN_LEADER_REQUEST:
            doc_id = google_doc_id(request)
    except RequestRefused as refusal:
        log_error = append_to_request_log("refused", request)
        print(f"{PROGRAM}: nothing was done, because {refusal}.", file=sys.stderr)
        print(
            f"Send exactly: {OPEN_NN_LEADER_REQUEST}, or {OPEN_VERB} <Google Docs document ID>; "
            "on ned-box, open_nn_leader_on_mac and open_doc_on_mac in nn.identity_and_security.mac_requests send them.",
            file=sys.stderr,
        )
        if log_error:
            print(f"The refusal could not be added to the request log {REQUEST_LOG_PATH} either: {log_error}", file=sys.stderr)
        return EXIT_REFUSED
    log_error = append_to_request_log("accepted", request)
    if log_error:
        print(f"{PROGRAM}: nothing was done, because the request could not be added to the request log {REQUEST_LOG_PATH}: {log_error}.", file=sys.stderr)
        print("Every request ned-box makes of the Mac is logged first. Tell the user this error.", file=sys.stderr)
        return EXIT_LOG_UNUSABLE
    if doc_id:
        return open_google_doc(request, doc_id)
    return open_nn_leader(request)


if __name__ == "__main__":
    sys.exit(main())
