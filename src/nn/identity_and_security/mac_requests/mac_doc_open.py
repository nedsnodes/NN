"""Open a Google Doc in the default browser on the user's Mac.

Usage, on ned-box: uv run --project ~/NN python -m nn.identity_and_security.mac_requests.mac_doc_open URL

where URL is https://docs.google.com/document/d/ID, optionally with /edit, then
?tab=t.TAB, then #heading=h.HEADING. Quote it, since the shell reads ? and #.
Use it when the user asks to see a doc: it puts a tab on their screen.

The request `open URL` goes to the Mac the way mac_agent_wake's does, and the
Mac's ssh forced command, mac_request_from_ned_box_forced_command.py, checks,
logs and opens it. Its check runs here first, so a link the Mac would refuse is
refused before any connection is made.

It prints one JSON object whose output_state is opened (exit 0: the Mac
acknowledged opening that link), refused (exit 1: ned-box or the Mac refused
it), not_opened (exit 2: the Mac couldn't be reached, didn't answer in time or
couldn't open it) or error (exit 2), with the reasons in a reasons list.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from typing import TextIO

from nn.identity_and_security.mac_requests import mac_request_from_ned_box_forced_command as forced_command
from nn.identity_and_security.mac_requests.mac_agent_wake import send_checked_request

PROGRAM = "mac_doc_open"
_EXIT_BY_STATE = {"opened": 0, "refused": 1, "not_opened": 2, "error": 2}


def open_doc_on_mac(url: str) -> dict[str, object]:
    """Send one link; return the JSON result, whose output_state is opened, refused, not_opened or error."""
    request = f"{forced_command.OPEN_VERB} {url}"
    result: dict[str, object] = {"output_state": "not_opened", "url": url, "request": request, "reasons": []}
    try:
        forced_command.google_doc_url(request)
    except forced_command.RequestRefused as refusal:
        return {**result, "output_state": "refused", "reasons": [f"No request was sent, because {refusal}.", "Give the user the link instead."]}
    return send_checked_request(
        result, "opened", ack=f"{forced_command.OPEN_ACK} {url}", not_done="the doc was not opened", maybe_not_done="the doc may not have opened"
    )


def main(argv: Sequence[str] | None = None, *, out: TextIO = sys.stdout, err: TextIO = sys.stderr) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments in (["--help"], ["-h"]):
        print(__doc__, file=out)
        return 0
    if len(arguments) != 1:
        print(f"{PROGRAM}: usage: {PROGRAM} URL, one quoted Google Docs link", file=err)
        return 2
    try:
        result = open_doc_on_mac(arguments[0])
    except Exception as exc:  # noqa: BLE001 - top-level CLI boundary (NN Tool Writing__runbook §3)
        result = {"output_state": "error", "url": arguments[0], "reasons": [f"unexpected error ({type(exc).__name__}): {exc}"]}
    if result["output_state"] != "opened":
        print(f"{PROGRAM}: {result['output_state']}: {' '.join(str(reason) for reason in result['reasons'])}", file=err)
    print(json.dumps(result, ensure_ascii=False), file=out)
    return _EXIT_BY_STATE[str(result["output_state"])]


if __name__ == "__main__":
    raise SystemExit(main())
