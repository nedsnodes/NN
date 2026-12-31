"""The trial long_park_wait: half of the managers' parked sessions stay open until 55 minutes after their last request to the model.

The next message then still finds the prompt cache, which lives for an hour, and what the agent knows. named_agent_park's helper calls this at
each quiet wait of a park that a manager or test_manager asked for; it is no command. It runs while trial_percentages in nn-agents.json has an
entry long_park_wait, and logs each wait that counts, in both halves, to long_park_wait.jsonl. The rules are in agent_systems__contract,
section 23. Nothing here may stop, fail or cancel a park.
"""

from __future__ import annotations

import math
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from nn import log_unusual_event
from nn.agent_systems.named_agents.named_agent_context_handoff_hook import find_last_request
from nn.agent_systems.named_agents.named_agent_message_wake_hook import find_live_session
from nn.agent_systems.named_agents.named_agent_park_helper_start import NAMED_AGENT_PARK_COMMAND
from nn.agent_systems.named_agents.named_agent_session_account import belongs_to_another_account
from nn.agent_systems.named_agents.named_agent_session_record import find_session_transcript
from nn.common.json_file__common import append_json_line
from nn.common.nn_agents_config__common import NnAgentsConfigError, read_nn_agents_config
from nn.common.trial_share__common import is_session_in_trial, read_trial_percentages

if TYPE_CHECKING:  # named_agent_park_helper imports this module
    from nn.agent_systems.named_agents.named_agent_park_helper import NamedAgentParkPaths

TRIAL = "long_park_wait"
MANAGER_NAME_PATTERN = re.compile(r".*_manager(?:_\d+)?")  # a test_manager too
SECONDS_AFTER_LAST_REQUEST = 3300
# With more, going on in the old session would cost more than a fresh one.
CONTEXT_LIMIT_TOKENS = 200_000
# The promise is once a minute, and each second of waiting takes a little longer than a second.
SECONDS_BETWEEN_ACCOUNT_CHECKS = 30


@dataclass
class LongParkWait:
    """One quiet wait that counts for the trial, from its start to its end."""

    name: str
    paths: NamedAgentParkPaths
    log: Callable[[str], None]
    session_id: str
    transcript: Path
    context_tokens: int
    last_request_at: datetime
    is_in: bool  # whether it gets the longer wait
    extra_s: int  # how much longer than the usual wait this one is; 0 if it isn't in

    def stays_quiet_longer(self, stays_quiet: Callable[[int], bool]) -> bool:
        """Call it when the usual wait is over: wait the rest of the longer one, or until the session belongs to another account. False if the quiet was broken."""
        left_s = self.extra_s
        while left_s and not belongs_to_another_account(self.transcript, self.paths.claude_json):
            step_s = min(left_s, SECONDS_BETWEEN_ACCOUNT_CHECKS)
            if not stays_quiet(step_s):
                return False
            left_s -= step_s
        return True

    def log_end(self, ended_by: str, quiet_s: int, now_ts: float) -> None:
        record = {
            "at": datetime.fromtimestamp(now_ts, UTC).isoformat(),
            "agent": self.name,
            "session_id": self.session_id,
            "context_tokens": self.context_tokens,
            "last_request_at": self.last_request_at.isoformat(),
            "quiet_s": quiet_s,
            "is_in": self.is_in,
            "ended_by": ended_by,
        }
        try:
            append_json_line(self.paths.state_folder / f"{TRIAL}.jsonl", record)
        except OSError as error:
            self.log(f"warning: a wait of the trial {TRIAL} couldn't be logged: {type(error).__name__}: {error}")
            log_unusual_event(
                "8f9e4d7d4a048741b3cb952ed76bd9b9", "file_unusable", "The log of the trial long_park_wait can't be written", error, agent=self.name
            )

    def log_close(self, quiet_s: int, now_ts: float) -> None:
        """The helper goes on to end the session."""
        if find_live_session(self.name, self.paths.sessions_folder, self.paths.worktrees_folder) is None:
            ended_by = "session_ended"
        elif belongs_to_another_account(self.transcript, self.paths.claude_json):
            ended_by = "account_changed"
        else:
            ended_by = "closed"
        self.log_end(ended_by, quiet_s, now_ts)


def start_long_park_wait(name: str, usual_wait_s: int, paths: NamedAgentParkPaths, log: Callable[[str], None], now_ts: float) -> LongParkWait | None:
    """The quiet wait that begins at now_ts, if it counts for the trial; None if not, or, with a line in the log, if that can't be told."""
    if not MANAGER_NAME_PATTERN.fullmatch(name) or not paths.config.exists():
        return None
    try:
        read_nn_agents_config(paths.config)  # raises where read_trial_percentages only warns
        if TRIAL not in read_trial_percentages(paths.config)[0]:
            return None
        return find_wait_that_counts(name, usual_wait_s, paths, log, now_ts)
    except Exception as error:  # noqa: BLE001 - the park goes on without the trial
        log(f"warning: this wait goes on without the trial {TRIAL}: {' '.join(f'{type(error).__name__}: {error}'.split())}")
        if isinstance(error, OSError | NnAgentsConfigError):
            log_unusual_event(
                "204112e0c3a6999d1c63cc89fbf3f58c",
                "file_unusable",
                "A file that the trial long_park_wait needs can't be used, so a quiet wait went on without it",
                error,
                agent=name,
            )
        else:
            log_unusual_event(
                "419c0ee8296f3a613ac2cb8bc131535d", "data_in_wrong_form", "A quiet wait went on without the trial long_park_wait", error, agent=name
            )
        return None


def find_wait_that_counts(name: str, usual_wait_s: int, paths: NamedAgentParkPaths, log: Callable[[str], None], now_ts: float) -> LongParkWait | None:
    """None if the wait doesn't count. Raises if the session's transcript or its last request can't be read."""
    session = find_live_session(name, paths.sessions_folder, paths.worktrees_folder)
    if session is None:
        return None
    session_id = str(session["sessionId"])
    transcript = find_session_transcript(session_id, paths.claude_projects_folder)
    if transcript is None:
        raise FileNotFoundError(f"session {session_id} has no transcript")
    request = find_last_request(transcript)
    if request is None:
        raise ValueError(f"{transcript} has no request that says how large the context is")
    last_request_at = datetime.fromisoformat(request.entry["timestamp"]).astimezone(UTC)
    longer_wait_s = math.floor(SECONDS_AFTER_LAST_REQUEST - (now_ts - last_request_at.timestamp()))
    if request.context_tokens >= CONTEXT_LIMIT_TOKENS or longer_wait_s <= usual_wait_s or belongs_to_another_account(transcript, paths.claude_json):
        return None
    is_in = is_session_in_trial(TRIAL, session_id, paths.config)
    extra_s = longer_wait_s - usual_wait_s if is_in else 0
    return LongParkWait(name, paths, log, session_id, transcript, request.context_tokens, last_request_at, is_in, extra_s)


if __name__ == "__main__":
    print(f"named_agent_long_park_wait_trial: this module is a helper; run the tool instead: {NAMED_AGENT_PARK_COMMAND} NAME GITHUB_ACCOUNT", file=sys.stderr)
    sys.exit(2)
