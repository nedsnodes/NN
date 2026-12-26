#!/usr/bin/env python3
"""Wake agy, open nn-leader, or open a Google Doc in the browser on this Mac, at ned-box's request.

Usage: SSH_ORIGINAL_COMMAND='<request>' /usr/bin/python3 -I ~/NN/src/nn/identity_and_security/mac_requests/mac_request_from_ned_box_forced_command.py

This program is the forced command of one line in the Mac's
~/.ssh/authorized_keys, the line that admits ned-box's key. That line also
carries `restrict` (no forwarding, no pty) and `from=`. sshd runs it in
place of whatever ned-box asked to run, and puts ned-box's request in
SSH_ORIGINAL_COMMAND. The request is never handed to a shell. sshd runs it with
the Mac's /usr/bin/python3 (3.9), outside uv, so it imports only the standard
library and uses no syntax newer than 3.9.

THE THREE ACCEPTED SHAPES. The first:

    wake agy

- The verb is exactly `wake`, followed by exactly one word. Any name but agy's, in
  WAKE_AGENT_NAMES, and nn-leader's (the third shape) is refused.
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

    open <document ID>

- The verb is exactly `open`, followed by exactly one word, a Google Docs
  document ID that matches GOOGLE_DOC_ID_PATTERN in full. This program builds the
  link itself, GOOGLE_DOC_URL_START + ID + /edit, so ned-box chooses nothing else in it.
- OPEN_PROGRAM gets an argument list, with no shell, and opens the link in BROWSER,
  which isn't the Mac's default browser. When it exits 0, stdout carries `OPEN_ACK <ID>`.
- After MAXIMUM_OPENS_PER_HOUR accepted opens within an hour, counted in the
  request log, further ones are refused, so a looping agent can't fill the screen.

The third:

    wake nn-leader

- It starts the launchd job OPEN_NN_LEADER_JOB, always the same and with nothing from the
  request, which opens nn-leader if it is closed (nn_leader_open_job.py). This
  program waits for the answer that the job adds to its file. When nn-leader is
  open, stdout carries that answer, a JSON line, and then OPEN_NN_LEADER_ACK.

So the most this program can do is rewrite one fixed file under the
Mac's home with the time, start that one job, and show any Google Doc, whoever wrote it, in the
browser where the user is signed in, which may come to the front.

Every request, accepted or refused, is appended to REQUEST_LOG_PATH, so the
user can see what ned-box asked his Mac to do. An accepted request is logged
before anything is done, and a request that cannot be logged does
nothing.

Output is plain text and the exit status below, not NN's usual JSON and 0/1/2
(NN Tool Writing__runbook §3): this runs under sshd on the Mac's Python 3.9,
and its callers, mac_agent_wake, open_nn_leader_on_mac and open_doc_on_mac in nn.identity_and_security.mac_requests, are the JSON CLIs.

Exit status: 0 woken, opened or already open; 2 refused (even when the refusal could not be logged,
which stderr then says); 3 the request could not be logged, or the log could not be read to
count the opens, so nothing was done; 6 the wake file could not be written; 7 the doc could not be opened; 8 nn-leader is not known to be open.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROGRAM = "mac-request-from-ned-box-forced-command"
REQUEST_LOG_PATH = Path.home() / ".claude" / "mac-window-opened-for-ned-box.log"
WAKE_VERB = "wake"
WAKE_AGENT_NAMES = ("agy",)
WAKE_DIRECTORY_UNDER_HOME = Path(".local") / "state" / "nn-agents" / "wake"
WAKE_ACK = "nn-wake-ack"
OPEN_VERB = "open"
GOOGLE_DOC_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{20,100}")
GOOGLE_DOC_URL_START = "https://docs.google.com/document/d/"
MAXIMUM_OPENS_PER_HOUR = 10
OPEN_PROGRAM = "/usr/bin/open"
BROWSER = "Brave Browser"
OPEN_TIMEOUT_SECONDS = 30
OPEN_ACK = "nn-open-ack"
OPEN_NN_LEADER_REQUEST = "wake nn-leader"
OPEN_NN_LEADER_ACK = "nn-leader-open-ack"
OPEN_NN_LEADER_JOB = "com.nedsnodes.nn-leader-open"
OPEN_NN_LEADER_ANSWERS_UNDER_HOME = Path(".local") / "state" / "nn-agents" / "nn-leader-open.jsonl"
OPEN_NN_LEADER_TIMEOUT_SECONDS = 125
LAUNCHCTL_PROGRAM = "/bin/launchctl"
UTC_STAMP_PATTERN = re.compile(r"[0-9]{4}(-[0-9]{2}){2}T([0-9]{2}:){2}[0-9]{2}\.[0-9]{6}Z")  # the form utc_stamp writes

EXIT_WOKEN = 0
EXIT_REFUSED = 2
EXIT_LOG_UNUSABLE = 3
EXIT_WAKE_FAILED = 6
EXIT_OPEN_FAILED = 7
EXIT_NN_LEADER_NOT_OPEN = 8


class RequestRefused(Exception):
    pass


class RequestLogUnreadable(Exception):
    pass


def utc_stamp(age=timedelta(0)):
    # Microseconds, so two wakes within one second still change a wake file's content.
    return (datetime.now(timezone.utc) - age).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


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


def google_doc_id(request):
    """The document ID an open request names; raises RequestRefused. Checks the text alone, so ned-box can run it before sending."""
    verb, _, doc_id = request.partition(" ")
    if verb != OPEN_VERB or not GOOGLE_DOC_ID_PATTERN.fullmatch(doc_id):
        raise RequestRefused(f"{OPEN_VERB} takes exactly one Google Docs document ID: 20 to 100 letters, digits, - and _")
    return doc_id


def refuse_open_over_hourly_limit():
    """Raise RequestRefused when the request log holds MAXIMUM_OPENS_PER_HOUR opens accepted within the last hour.

    Raise RequestLogUnreadable when the log can't be read, since the opens can't be counted then."""
    try:
        lines = REQUEST_LOG_PATH.read_text(errors="replace").splitlines()
    except FileNotFoundError:
        return
    except OSError as error:
        raise RequestLogUnreadable(str(error))
    # append_to_request_log writes STAMP OUTCOME REQUEST; the stamps sort as text.
    entries = [line.split(" ", 2) for line in lines]
    hour_ago = utc_stamp(timedelta(hours=1))
    opens = [
        e for e in entries if len(e) == 3 and UTC_STAMP_PATTERN.fullmatch(e[0]) and e[0] > hour_ago and e[1] == "accepted" and e[2].startswith(f"'{OPEN_VERB} ")
    ]
    if len(opens) >= MAXIMUM_OPENS_PER_HOUR:
        raise RequestRefused(
            f"{len(opens)} open requests were accepted within the last hour, and the limit is {MAXIMUM_OPENS_PER_HOUR}; don't send it again within the hour, but give the user the link"
        )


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
        time.sleep(0.5)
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
    doc_id = agent = None
    try:
        if request is not None and request.split(" ")[0] == OPEN_VERB:
            doc_id = google_doc_id(request)
            refuse_open_over_hourly_limit()
        elif request != OPEN_NN_LEADER_REQUEST:
            agent = wake_agent_name(request)
    except RequestRefused as refusal:
        log_error = append_to_request_log("refused", request)
        print(f"{PROGRAM}: nothing was done, because {refusal}.", file=sys.stderr)
        if doc_id is None:  # else the request was well formed, and only the hourly limit refused it
            print(
                f"Send exactly: {WAKE_VERB} <agent>, naming one of {', '.join(WAKE_AGENT_NAMES)}, {OPEN_NN_LEADER_REQUEST}, or {OPEN_VERB} <Google Docs document ID>; "
                "on ned-box, mac_agent_wake, open_nn_leader_on_mac and open_doc_on_mac in nn.identity_and_security.mac_requests send them.",
                file=sys.stderr,
            )
        if log_error:
            print(f"The refusal could not be added to the request log {REQUEST_LOG_PATH} either: {log_error}", file=sys.stderr)
        return EXIT_REFUSED
    except RequestLogUnreadable as error:
        print(
            f"{PROGRAM}: nothing was done, because the request log {REQUEST_LOG_PATH}, which limits how often a doc opens, could not be read: {error}.",
            file=sys.stderr,
        )
        print("Tell the user this error, and give them the link.", file=sys.stderr)
        return EXIT_LOG_UNUSABLE
    log_error = append_to_request_log("accepted", request)
    if log_error:
        print(f"{PROGRAM}: nothing was done, because the request could not be added to the request log {REQUEST_LOG_PATH}: {log_error}.", file=sys.stderr)
        print("Every request ned-box makes of the Mac is logged first. Tell the user this error.", file=sys.stderr)
        return EXIT_LOG_UNUSABLE
    if doc_id:
        return open_google_doc(request, doc_id)
    if request == OPEN_NN_LEADER_REQUEST:
        return open_nn_leader(request)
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
