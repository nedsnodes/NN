"""Open nn-leader on the user's Mac if it is closed, and say how to reach it.

Usage, on ned-box: uv run --project ~/NN python -m nn.identity_and_security.mac_requests.open_nn_leader_on_mac

It takes no arguments and sends no text: the request is always `wake nn-leader`. The Mac's forced command has a launchd
job open nn-leader (nn_leader_open_job.py), unless it is open already, in tmux or in the desktop app. A message for
nn-leader goes separately, with SendMessage, to "bridge:" and the bridge_session_id.

It prints one JSON object with output_state, bridge_session_id (nn-leader's Remote Control session, or "" if it has none)
and reasons. output_state is opened or already_open (exit 0), refused (exit 1: ned-box or the Mac refused the request), or
not_opened or error (exit 2). not_opened means "not confirmed". Asking again is safe, since an open nn-leader is never
opened twice.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from typing import TextIO

from nn.identity_and_security.mac_requests import mac_request_from_ned_box_forced_command as forced_command
from nn.identity_and_security.mac_requests.mac_agent_wake import send_checked_request

PROGRAM = "open_nn_leader_on_mac"
TIMEOUT_SECONDS = 115.0  # longer than the forced command waits for the Mac's job
_EXIT_BY_STATE = {"opened": 0, "already_open": 0, "refused": 1, "not_opened": 2, "error": 2}


def open_nn_leader() -> dict[str, object]:
    sent = send_checked_request(
        {"output_state": "not_opened", "bridge_session_id": "", "request": forced_command.OPEN_NN_LEADER_REQUEST, "reasons": []},
        "opened",
        ack=forced_command.OPEN_NN_LEADER_ACK,
        not_done="nn-leader was not opened",
        maybe_not_done="nn-leader may not have opened",
        timeout=TIMEOUT_SECONDS,
    )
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
        sent.update(output_state=state, bridge_session_id=bridge, reasons=reasons)
    return sent


def main(argv: Sequence[str] | None = None, *, out: TextIO = sys.stdout, err: TextIO = sys.stderr) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments in (["--help"], ["-h"]):
        print(__doc__, file=out)
        return 0
    if arguments:
        print(f"{PROGRAM}: usage: {PROGRAM}, with no arguments", file=err)
        return 2
    try:
        result = open_nn_leader()
    except Exception as exc:  # noqa: BLE001 - top-level CLI boundary
        result = {"output_state": "error", "bridge_session_id": "", "reasons": [f"unexpected error ({type(exc).__name__}): {exc}"]}
    exit_code = _EXIT_BY_STATE[str(result["output_state"])]
    if exit_code:
        print(f"{PROGRAM}: {result['output_state']}: {' '.join(str(reason) for reason in result['reasons'])}", file=err)
    print(json.dumps(result), file=out)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
