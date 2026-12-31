"""The records of a transcript in which the user and an agent talk, for the tests of the programs that read such talks."""

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo("America/Los_Angeles")
NOON = datetime(2027, 1, 12, 12, 0, tzinfo=PACIFIC)  # minute 0 of every talk
Record = dict[str, Any]


def minute(at: float | datetime) -> datetime:
    return at if isinstance(at, datetime) else NOON + timedelta(minutes=at)


def _stamp(moment: datetime) -> str:
    return f"{moment.astimezone(UTC):%Y-%m-%dT%H:%M:%S}.000Z"


def user(text: str, at: float | datetime, **fields: Any) -> Record:
    record = {"type": "user", "entrypoint": "cli", "origin": {"kind": "human"}, "timestamp": _stamp(minute(at))}
    return record | {"message": {"role": "user", "content": text}} | fields


def agent(text: str, at: float | datetime) -> Record:
    return {
        "type": "assistant",
        "entrypoint": "cli",
        "timestamp": _stamp(minute(at)),
        "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
    }


def never_read(text: str, at: float | datetime) -> Record:
    return {"type": "queue-operation", "operation": "enqueue", "timestamp": _stamp(minute(at)), "content": text}
