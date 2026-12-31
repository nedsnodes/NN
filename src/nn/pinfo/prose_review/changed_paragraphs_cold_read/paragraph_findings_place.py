"""Where in the changed text a reader's findings stand, by their quotes."""

from __future__ import annotations

import bisect
import math
import sys
from collections.abc import Sequence
from typing import Any

from nn.pinfo.prose_review.changed_paragraphs_cold_read.paragraph_findings_join import PlacedFinding
from nn.pinfo.prose_review.changed_paragraphs_cold_read.text_change_find import Change, show_plainly
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import ANCHOR_TRIM


def find_quote(quote: str, text: str) -> str | None:
    """The quote as it stands in the text, which is in the form that show_plainly gives, or None if it doesn't."""
    whole_quote = show_plainly(quote)  # tried first, because its last dot can tell it from an earlier place
    return next((form for form in (whole_quote, whole_quote.strip(ANCHOR_TRIM)) if form and form in text), None)


def place_findings(
    findings: Sequence[dict[str, Any]], shown: Sequence[int], first_heading: str | None, change: Change
) -> list[tuple[tuple[int, float], dict[str, Any]]]:
    """A reader's findings, each with the line and the place in it where its quote starts, or a place after the reader's last line.

    shown: the numbers of the lines that the reader saw. first_heading: the section of a finding whose quote isn't in them.
    """
    text, starts = "", []
    for number in shown:
        starts.append(len(text))
        text += show_plainly(change.lines[number].text) + " "
    placed = []
    for finding in findings:
        anchor = finding["anchor"] if isinstance(finding.get("anchor"), str) else None
        quote = find_quote(anchor or "", text)
        if quote:
            index = bisect.bisect_right(starts, text.index(quote)) - 1
            where, section = (shown[index], text.index(quote) - starts[index]), change.lines[shown[index]].heading
        else:
            where, section = (shown[-1], math.inf), first_heading
        placed.append((where, {"section": section, "anchor": anchor, "problem": finding["problem"].strip(), "anchor_found": quote is not None}))
    return placed


def find_message(finding: PlacedFinding, change: Change) -> int | None:
    """The number of the message that the finding is about, or None if the page is no file of messages."""
    return next((number for number, message in enumerate(change.messages) if finding.where[0] in message), None)


if __name__ == "__main__":
    print("paragraph_findings_place: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read", file=sys.stderr)
    sys.exit(2)
