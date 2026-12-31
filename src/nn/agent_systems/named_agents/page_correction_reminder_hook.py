"""Claude Code PostToolUse hook for Bash: remind an agent, about every 50,000 new tokens, to correct wrong pages of NN at once.

It is a trial, which runs while trial_percentages in nn-agents.json has an entry page_correction_reminder. The reminder comes with the result of
the call that just ended, so it starts no turn of its own. In the sessions that the trial leaves out, the same is counted and logged, but nothing
is shown. nn-leader always gets the reminder. The rules are in agent_systems__contract, section 22.

.claude/settings.json runs ~/NN's copy after every Bash call of every session, but starts Python only if nn-agents.json names the trial and the
agent isn't a coder. It isn't a command for agents.
"""

from __future__ import annotations

import fcntl
import json
import os
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from nn import log_unusual_event
from nn.agent_systems.named_agents.named_agent_context_handoff_hook import context_tokens_or_none, is_coder, is_own_session
from nn.agent_systems.named_agents.named_agent_message_wake_hook import NN_LEADER, PROGRAM_ENTRYPOINT
from nn.agent_systems.named_agents.named_agent_park_helper import NAMED_AGENT_PARK_TOOL_NAME, NamedAgentParkPaths
from nn.common.json_file__common import append_json_line
from nn.common.prompt_file__common import read_prompt_file
from nn.common.trial_share__common import is_session_in_trial, read_trial_percentages

TRIAL = "page_correction_reminder"
REMINDER_FILE = Path(__file__).with_name("page_correction_reminder__prompt.md")
TOKENS_BETWEEN_REMINDERS = 50_000
# What an agent reads at its start doesn't count.
START_LASTS_S = 600


@dataclass(frozen=True)
class PageCorrectionReminderPaths(NamedAgentParkPaths):
    home: Path = field(default_factory=Path.home)  # nn-leader's folder, NN-worktrees/nn-leader, is in it

    def mark(self, name: str, session_id: str) -> Path:
        """The file that holds how large the session's context was at its last reminder."""
        return self.state_folder / name / "page_correction_marks" / session_id

    @property
    def reminders_log(self) -> Path:
        return self.state_folder / "page_correction_reminders.jsonl"


def find_agent(hook_input: Mapping[str, Any], environment: Mapping[str, str], paths: PageCorrectionReminderPaths) -> str | None:
    """The named agent whose own session this is, if it gets reminders."""
    # By its folder, because its session in the desktop app has no NN_AGENT_NAME.
    if Path(environment.get("CLAUDE_PROJECT_DIR") or hook_input.get("cwd") or "") == paths.home / "NN-worktrees" / NN_LEADER:
        return None if environment.get("CLAUDE_CODE_ENTRYPOINT") == PROGRAM_ENTRYPOINT else NN_LEADER
    name = environment.get("NN_AGENT_NAME")
    if not name or name == NN_LEADER or is_coder(name) or not is_own_session(hook_input["session_id"], paths.session_record(name)):
        return None
    return name


def read_first_timestamp(transcript: Path) -> float | None:
    """In Unix seconds."""
    with transcript.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if '"timestamp"' in line and (timestamp := json.loads(line).get("timestamp")):
                return datetime.fromisoformat(timestamp).timestamp()
    return None


def count_tokens_since_mark(mark_file: Path, transcript: Path, now: float) -> tuple[int, int] | None:
    """The context in use and how far it is above the mark, if a reminder is due; None if not. Moves the mark where that is needed.

    The lock lets only one of several calls that end together find a reminder due."""
    mark_file.parent.mkdir(parents=True, exist_ok=True)
    with mark_file.open("a+", encoding="utf-8") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        file.seek(0)
        mark = int(file.read() or 0)  # 0: not set yet
        if not mark:
            started = read_first_timestamp(transcript)
            if started is None or now - started < START_LASTS_S:
                return None
        tokens = context_tokens_or_none(transcript)
        if tokens is None:
            return None
        is_due = mark > 0 and tokens - mark >= TOKENS_BETWEEN_REMINDERS
        if is_due or not mark or tokens < mark:
            file.seek(0)
            file.truncate()
            file.write(str(tokens))
        return (tokens, tokens - mark) if is_due else None


def run_page_correction_reminder_hook(
    hook_input: Mapping[str, Any], environment: Mapping[str, str], paths: PageCorrectionReminderPaths, now: float | None = None
) -> str | None:
    """The text to print, or None for nothing. now is in Unix seconds; None means the real time."""
    if hook_input.get("agent_id") or NAMED_AGENT_PARK_TOOL_NAME in hook_input["tool_input"]["command"]:
        return None
    name = find_agent(hook_input, environment, paths)
    if not name or TRIAL not in read_trial_percentages(paths.config)[0]:
        return None
    now = time.time() if now is None else now
    session_id, transcript = hook_input["session_id"], Path(hook_input["transcript_path"])
    transcript.stat()  # raises if it is missing, which context_tokens_or_none takes for a session without an answer yet
    counted = count_tokens_since_mark(paths.mark(name, session_id), transcript, now)
    if not counted:
        return None
    tokens, tokens_since_mark = counted
    is_shown = name == NN_LEADER or is_session_in_trial(TRIAL, session_id, paths.config)
    record = {"at": datetime.fromtimestamp(now, UTC).isoformat(), "agent": name, "session_id": session_id}
    append_json_line(paths.reminders_log, record | {"context_tokens": tokens, "tokens_since_mark": tokens_since_mark, "shown": is_shown})
    if not is_shown:
        return None
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": read_prompt_file(REMINDER_FILE).strip()}})


def main(
    stdin: IO[str] = sys.stdin, stdout: IO[str] = sys.stdout, environ: Mapping[str, str] = os.environ, paths: PageCorrectionReminderPaths | None = None
) -> int:
    try:
        output = run_page_correction_reminder_hook(json.load(stdin), environ, paths or PageCorrectionReminderPaths())
    except Exception as error:  # noqa: BLE001 - the agent goes on without a reminder
        log_unusual_event(
            "a766cc340754b49e74cac932b240f9ff", "unexpected", "The hook that reminds agents to correct wrong pages failed, so nobody was reminded", error
        )
        return 0
    if output:
        stdout.write(output + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
