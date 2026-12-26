"""Open a Google Doc in Brave on the user's Mac.

Usage, on ned-box: uv run --project ~/NN python -m nn.identity_and_security.mac_requests.open_doc_on_mac [--dry-run] URL

where URL is a Google Docs document link, quoted since the shell reads ? and #,
or a bare document ID. The doc opens at its top: a tab or heading in the link is
dropped. Use it when the user asks to see a doc, since it puts a page on their
screen. The Mac opens at most MAXIMUM_OPENS_PER_HOUR (10) an hour.

Only the document ID is sent, as `open ID`, the way mac_agent_wake sends a wake.
The Mac's ssh forced command, mac_request_from_ned_box_forced_command.py, checks
and logs it, builds the link from it and opens that. Its check of the ID runs here
first, so an ID the Mac would refuse is refused before any connection is made.

It prints one JSON object whose output_state is opened (exit 0: the Mac
acknowledged opening that doc), refused (exit 1: ned-box or the Mac refused
it), not_opened (exit 2: the Mac couldn't be reached, didn't answer in time,
couldn't open it, or failed without the forced command's own refusal) or error (exit 2), with the reasons in a reasons list.
--dry-run checks the link and ned-box's own setup, and sends nothing: its JSON has dry_run true and the
planned actions, and opened there means only that the request could be sent.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Sequence
from typing import TextIO

from nn.identity_and_security.mac_requests import mac_request_from_ned_box_forced_command as forced_command
from nn.identity_and_security.mac_requests.mac_agent_wake import send_checked_request

PROGRAM = "open_doc_on_mac"
_EXIT_BY_STATE = {"opened": 0, "refused": 1, "not_opened": 2, "error": 2}


def open_doc(url: str, dry_run: bool = False) -> dict[str, object]:
    """Send the document ID in one link; return the JSON result, whose output_state is opened, refused, not_opened or error."""
    # What follows the ID in a link is dropped; anything that isn't a Docs link is left for the check to refuse.
    doc_id = re.sub(r"^https://docs\.google\.com/document/(?:u/\d+/)?d/([^/?#]+)([/?#].*)?", r"\1", url)
    request = f"{forced_command.OPEN_VERB} {doc_id}"
    result: dict[str, object] = {"output_state": "not_opened", "url": url, "request": request, "reasons": []}
    if dry_run:
        result.update(dry_run=True, changed=False, planned_actions=[])
    try:
        forced_command.google_doc_id(request)
    except forced_command.RequestRefused as refusal:
        return {
            **result,
            "output_state": "refused",
            "reasons": [f"No request was sent, because {refusal}.", "Give the user the link instead, if it is a Google Doc."],
        }
    result = send_checked_request(
        result,
        "opened",
        ack=f"{forced_command.OPEN_ACK} {doc_id}",
        not_done="the doc was not opened",
        maybe_not_done="the doc may not have opened",
        dry_run=dry_run,
    )
    if result["output_state"] == "not_opened":
        result["reasons"] = [
            *result["reasons"],
            "Nothing retries this: give the user the link instead. If these reasons name something to fix, tell nn-leader.",
        ]
    elif result["output_state"] == "error":
        result["reasons"] = [*result["reasons"], "Tell nn-leader."]
    return result


def main(argv: Sequence[str] | None = None, *, out: TextIO = sys.stdout, err: TextIO = sys.stderr) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments in (["--help"], ["-h"]):
        print(__doc__, file=out)
        return 0
    dry_run = arguments[:1] == ["--dry-run"]
    if dry_run:
        del arguments[0]
    if len(arguments) != 1:
        print(f"{PROGRAM}: usage: {PROGRAM} [--dry-run] URL, one quoted Google Docs link", file=err)
        return 2
    try:
        result = open_doc(arguments[0], dry_run)
    except Exception as exc:  # noqa: BLE001 - top-level CLI boundary (NN Tool Writing__runbook §3)
        result = {"output_state": "error", "url": arguments[0], "reasons": [f"unexpected error ({type(exc).__name__}): {exc}"]}
    if result["output_state"] != "opened":
        print(f"{PROGRAM}: {result['output_state']}: {' '.join(str(reason) for reason in result['reasons'])}", file=err)
    print(json.dumps(result), file=out)
    return _EXIT_BY_STATE[str(result["output_state"])]


if __name__ == "__main__":
    raise SystemExit(main())
