"""Open nn-leader on the user's Mac if it is closed, and say how to reach it.

Usage, on ned-box: uv run --project ~/NN python -m nn.identity_and_security.mac_requests.open_nn_leader_on_mac [--dry-run]

It sends no text: the request is always `wake nn-leader`. The Mac's forced command has a launchd
job open nn-leader (nn_leader_open_job.py), unless it is open already, in tmux or in the desktop app. A message for
nn-leader goes separately, with SendMessage, to "bridge:" and the bridge_session_id.

It prints one JSON object with output_state, bridge_session_id (nn-leader's Remote Control session, or "" if it has none)
and reasons; after a failed request also advice, which is apart from reasons because the wake hook gives its own.
output_state is opened or already_open (exit 0), refused (exit 1: ned-box or the Mac refused the request), or
not_opened or error (exit 2). not_opened means "not confirmed". Asking again is safe, since an open nn-leader is never
opened twice. --dry-run checks ned-box's own setup and sends nothing: opened then means only that the request could be sent.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from typing import TextIO

from nn.identity_and_security.mac_requests import mac_request_from_ned_box_forced_command as forced_command
from nn.identity_and_security.mac_requests.mac_agent_wake import send_checked_request

PROGRAM = "open_nn_leader_on_mac"
TIMEOUT_SECONDS = 138.0  # longer than the forced command waits for the Mac's job
# send_checked_request's own reasons speak of a wake, and may say to tell nn-leader.
FAILURE_ADVICE = "Nothing retries this: run open_nn_leader_on_mac again later. If it fails the same way, tell the user, because nn-leader may be closed."
_EXIT_BY_STATE = {"opened": 0, "already_open": 0, "refused": 1, "not_opened": 2, "error": 2}


def open_nn_leader(dry_run: bool = False) -> dict[str, object]:
    result: dict[str, object] = {"output_state": "not_opened", "bridge_session_id": "", "request": forced_command.OPEN_NN_LEADER_REQUEST, "reasons": []}
    if dry_run:
        result.update(dry_run=True, changed=False, planned_actions=[])
    sent = send_checked_request(
        result,
        "opened",
        ack=forced_command.OPEN_NN_LEADER_ACK,
        not_done="nn-leader was not opened",
        maybe_not_done="nn-leader may not have opened",
        dry_run=dry_run,
        timeout=TIMEOUT_SECONDS,
    )
    if dry_run:
        return sent
    if sent["output_state"] == "opened":  # the Mac's answer is the JSON line beside the acknowledgement
        try:
            answer = json.loads(next(line for line in sent["reasons"] if line.startswith("{")))
            state, bridge, reasons = answer["output_state"], str(answer["bridge_session_id"]), [str(reason) for reason in answer["reasons"]]
            if state not in ("opened", "already_open"):
                raise ValueError(state)
        except (StopIteration, ValueError, KeyError, TypeError):
            return {**sent, "output_state": "not_opened", "reasons": ["The Mac's answer can't be read, so nn-leader may or may not be open.", *sent["reasons"]]}
        if not bridge and not reasons:
            reasons = ["nn-leader is open on the Mac, but the Mac named no Remote Control session for it"]
        log_problems = [line for line in sent["reasons"] if line.startswith(forced_command.PROGRAM)]
        sent.update(output_state=state, bridge_session_id=bridge, reasons=[*reasons, *log_problems])
    return sent


def main(argv: Sequence[str] | None = None, *, out: TextIO = sys.stdout, err: TextIO = sys.stderr) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments in (["--help"], ["-h"]):
        print(__doc__, file=out)
        return 0
    dry_run = arguments == ["--dry-run"]
    if arguments and not dry_run:
        print(f"{PROGRAM}: usage: {PROGRAM} [--dry-run]", file=err)
        return 2
    try:
        result = open_nn_leader(dry_run)
    except Exception as exc:  # noqa: BLE001 - top-level CLI boundary
        result = {"output_state": "error", "bridge_session_id": "", "reasons": [f"unexpected error ({type(exc).__name__}): {exc}"]}
    exit_code = _EXIT_BY_STATE[str(result["output_state"])]
    if exit_code:
        if not dry_run:
            result["advice"] = FAILURE_ADVICE
        said = [*result["reasons"], *([] if dry_run else [FAILURE_ADVICE])]
        print(f"{PROGRAM}: {result['output_state']}: {' '.join(str(reason) for reason in said)}", file=err)
    print(json.dumps(result), file=out)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
