"""What nn-gdocs knows of a doc apart from its text: its owner, its last full review, the user's approval, and which agents hear about the user's edits.

They are in Drive's file properties, which stay with the doc and aren't shown in it. Until every header has been shortened, a value that
Drive doesn't have is taken from the doc's header. doc_drive_values_change.py writes them.

A fingerprint is a short code worked out from the text below the header. It says whether that text is still the one that was reviewed or approved.
Only this module works one out, so that no two programs can disagree.
"""

from __future__ import annotations

import hashlib
import re
import sys
from dataclasses import dataclass, field
from typing import Any

from nn_gdocs.cold_read_check import cold_read_text, first_tab_header_text
from nn_gdocs.doc_header_edit import doc_owner, notified_agents
from nn_gdocs.nn_agents_config import is_same_agent
from nn_gdocs.pages_kept_elsewhere import with_text_of_file

FAST_REVIEW = "fast_review"  # only in headers
OWNER, OWNER_IS_CHOSEN, FULL_REVIEW, USER_APPROVAL = "nn_owner", "nn_owner_is_chosen", "nn_last_full_review", "nn_user_approval"
NOTIFIED_PREFIX = "nn_notified_"  # and the agent's name: one property for each, because a property holds only 124 bytes

TIME_PATTERN = r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}Z)?"
FINGERPRINT_PATTERN = r"v1:[0-9a-f]{16}"
_EVENT_RE = re.compile(rf"(?P<time>{TIME_PATTERN})(?: (?P<fingerprint>\S+))?")
# The dated tag that holds each value in a header that hasn't been shortened yet.
HEADER_TAG_RES = {
    name: re.compile(rf"(?<![\w-])#last[-_]{words}:[ \t]*(?P<value>{TIME_PATTERN}|pending)(?![\w:-])")
    for name, words in ((FAST_REVIEW, "fast[-_]review"), (FULL_REVIEW, "full[-_]review"), (USER_APPROVAL, "user[-_]approval"))
}


@dataclass(frozen=True)
class DatedValue:
    """A review or an approval: its UTC time, to the minute or only the day, and the fingerprint of the text, or None if only the time is known."""

    time: str
    fingerprint: str | None = None

    def as_property(self) -> str:
        return f"{self.time} {self.fingerprint}" if self.fingerprint else self.time

    def as_JSON(self) -> dict[str, Any]:
        return {"time": self.time, "fingerprint": self.fingerprint}


@dataclass(frozen=True)
class DriveValues:
    """What a doc's Drive properties hold. A property that can't be read counts as missing."""

    owner: str | None = None
    owner_is_chosen: bool = False
    last_full_review: DatedValue | None = None
    user_approval: DatedValue | None = None
    # The agents, besides the owner, that hear what the user decides and writes in the doc, each with the time of its last suggestion or question.
    notified_agent_times: dict[str, str] = field(default_factory=dict)

    def as_JSON(self) -> dict[str, Any]:
        return {
            "owner": self.owner,
            "owner_is_chosen": self.owner_is_chosen,
            "last_full_review": self.last_full_review and self.last_full_review.as_JSON(),
            "user_approval": self.user_approval and self.user_approval.as_JSON(),
            "notified_agent_times": self.notified_agent_times,
        }

    def as_properties(self) -> dict[str, str | None]:
        """The properties for these values; None takes a property away."""
        return {
            OWNER: self.owner,
            OWNER_IS_CHOSEN: "yes" if self.owner_is_chosen else None,
            FULL_REVIEW: self.last_full_review and self.last_full_review.as_property(),
            USER_APPROVAL: self.user_approval and self.user_approval.as_property(),
            **{NOTIFIED_PREFIX + agent: time for agent, time in self.notified_agent_times.items()},
        }


def parse_drive_values(file: dict[str, Any]) -> DriveValues:
    """The values in a Drive file's ``properties``."""
    properties = file.get("properties") or {}

    def dated(name: str) -> DatedValue | None:
        found = _EVENT_RE.fullmatch(properties.get(name) or "")
        return DatedValue(found["time"], found["fingerprint"]) if found else None

    owner = properties.get(OWNER) or None
    times = {name.removeprefix(NOTIFIED_PREFIX): time for name, time in sorted(properties.items()) if name.startswith(NOTIFIED_PREFIX)}
    return DriveValues(
        owner,
        owner is not None and properties.get(OWNER_IS_CHOSEN) == "yes",
        dated(FULL_REVIEW),
        dated(USER_APPROVAL),
        {agent: time for agent, time in times.items() if re.fullmatch(TIME_PATTERN, time)},
    )


def _fingerprint_of(text: str) -> str:
    return "v1:" + hashlib.sha256(" ".join(text.split()).encode()).hexdigest()[:16]


def text_fingerprint(raw: dict[str, Any], *, suggestions_accepted: bool) -> str:
    """The fingerprint of a doc's text, in all tabs, without the header.

    A review covers the text as a cold read gets it, with all suggestions accepted. An approval covers the text without the pending suggestions,
    because one that an agent makes afterwards doesn't change what the user approved.
    """
    return _fingerprint_of(cold_read_text(raw, suggestions_accepted=suggestions_accepted))


def header_date(raw: dict[str, Any], name: str) -> str | None:
    """The time in the header's tag for this value, "pending", or None without the tag."""
    found = HEADER_TAG_RES[name].search(first_tab_header_text(raw))
    return found["value"] if found else None


def date_on_record(raw: dict[str, Any], drive: DatedValue | None, name: str) -> DatedValue | None:
    """The review or approval that is known: Drive's, or the header's, which has only its time, if Drive has none or an earlier one.

    The user may set a later time in the header by hand, to skip a review.
    """
    time = header_date(raw, name)
    is_header_later = time is not None and time != "pending" and (drive is None or time > drive.time)
    return DatedValue(time) if time and is_header_later else drive


def all_notified_agents(raw: dict[str, Any], drive: DriveValues) -> list[str]:
    """The agents, besides the owner, that hear about the user's edits: those in the header's entry, which older versions wrote, and those in Drive."""
    in_header = notified_agents(raw) or []
    return [*in_header, *(agent for agent in drive.notified_agent_times if not any(is_same_agent(agent, name) for name in in_header))]


def shown_doc_values(raw: dict[str, Any], drive: DriveValues | None, error: str | None = None) -> dict[str, Any]:
    """What a read says: each value from Drive, or from the header if Drive has none or an earlier date. Without an answer from Drive, all are None, with the error.

    For a frozen doc, the header is the one in the page's file. Only the notified agents come from Google's, because the file doesn't have them.
    """
    if drive is None:
        return {"owner": None, "owner_from": None, "last_full_review": None, "user_approval": None, "notified_agents": None, "drive_values_error": error}

    notified = all_notified_agents(raw, drive)
    owner = drive.owner or doc_owner(with_text_of_file(raw, for_owner=True))
    raw = with_text_of_file(raw)

    def shown(in_drive: DatedValue | None, name: str) -> dict[str, Any] | None:
        value = date_on_record(raw, in_drive, name)
        if value is None:
            return None
        is_known = value.fingerprint is not None and re.fullmatch(FINGERPRINT_PATTERN, value.fingerprint)
        text_changed = text_fingerprint(raw, suggestions_accepted=name == FULL_REVIEW) != value.fingerprint if is_known else None
        return {"time": value.time, "text_changed": text_changed, "from": "drive" if value is in_drive else "header"}

    return {
        "owner": owner,
        "owner_from": "drive" if drive.owner else "header" if owner else None,
        "last_full_review": shown(drive.last_full_review, FULL_REVIEW),
        "user_approval": shown(drive.user_approval, USER_APPROVAL),
        "notified_agents": notified,
    }


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
