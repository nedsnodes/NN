"""The wake daemon's side of wake requests: the files in which a message's hook asks it to start a parked agent.

named_agent_message_wake_hook writes ID.request.json and deletes it once it has an answer. The daemon answers only to
refuse, with ID.reply.json; the hook sees a successful start for itself. Each request expires when its hook stops
waiting, so one left behind by a killed hook never starts an agent later.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from nn import log_unusual_event
from nn.agent_systems.named_agents.named_agent_message_wake_hook import DAEMON_PID_FILE_NAME, REPLY_SUFFIX, REQUEST_SUFFIX, write_json_atomically


@dataclass(frozen=True)
class WakeRequest:
    file: Path
    name: str
    sender: str

    @property
    def reply_file(self) -> Path:
        return self.file.with_name(self.file.name.removesuffix(REQUEST_SUFFIX) + REPLY_SUFFIX)


def open_wake_requests_folder(folder: Path) -> None:
    """Create folder and record this process as the daemon serving it."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / DAEMON_PID_FILE_NAME).write_text(f"{os.getpid()}\n", encoding="utf-8")


def read_wake_requests(folder: Path, now_ts: float) -> list[WakeRequest]:
    """The requests still waited for, oldest first. Deletes expired ones, and replies whose request is gone."""
    files = sorted(folder.glob(f"*{REQUEST_SUFFIX}"), key=_modified_at)
    requests = []
    for file in files:
        try:
            raw = json.loads(file.read_text(encoding="utf-8"))
            request = WakeRequest(file=file, name=str(raw["name"]), sender=str(raw["sender"]))
            expired = now_ts >= float(raw["expires_at"])
        except FileNotFoundError:
            continue  # its hook has just withdrawn it
        except (ValueError, KeyError, TypeError) as error:
            log_unusual_event("0e7e94fe564973bd7904db18fe1c68a3", "file_unusable", "A wake request isn't one that the hook writes", error)
            expired = True  # not written by the hook, which writes whole files
        if expired:
            file.unlink(missing_ok=True)
        else:
            requests.append(request)
    for reply in folder.glob(f"*{REPLY_SUFFIX}"):
        if not reply.with_name(reply.name.removesuffix(REPLY_SUFFIX) + REQUEST_SUFFIX).exists():
            reply.unlink(missing_ok=True)
    return requests


def refuse_wake_request(request: WakeRequest, reason: str) -> None:
    write_json_atomically(request.reply_file, {"reason": reason})


def _modified_at(file: Path) -> float:
    try:
        return file.stat().st_mtime
    except FileNotFoundError:
        return 0.0


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_wake_daemon: this module is a helper; run the tool instead: uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_wake_daemon\n"
    )
    sys.exit(2)
