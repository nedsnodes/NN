"""Session notes: what a named agent's next session gets instead of a handoff doc.

Every agent uses them, unless ~/.config/nn-agents/nn-agents.json has "session_note": false in its entry under "agents".
Coders and test_coders use them even then. So:
  - named_agent_park reads and changes no handoff doc and doesn't read the scratchpad, and tells the agent to end with its
    session note: the last message of the session, so nothing has to store it;
  - the first prompt of its next new session holds that note, the path of the old session's dialog, and what this module
    looks up: the worktree's state, NAME's open pull requests and NAME's open rows in agent_tasks__list.

NAME_sessions.jsonl lists the sessions of every agent, whether it uses session notes or not. named_agent_start adds a
"start" line and named_agent_park an "end" line, so a start with no end after it is a session that crashed or still runs.

It is a helper of named_agent_start and named_agent_park, not a command.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path

from nn.agent_systems.agent_tasks.agent_tasks_next_unblocked_find.agent_tasks_next_unblocked_find import (
    AGENT_TASK_CLOSED_STATES,
    find_open_blockers,
    parse_agent_tasks_table,
    read_agent_tasks_doc_id,
)
from nn.agent_systems.named_agents.named_agent_context_handoff_hook import is_coder
from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC, write_previous_dialog
from nn.agent_systems.named_agents.named_agent_session_record import SessionPlan, find_session_transcript
from nn.agent_systems.named_agents.named_agent_start_context import (
    NAMED_AGENT_START_CONTEXT_CRASHED_AGAIN_FILE,
    NAMED_AGENT_START_CONTEXT_RESUMED_FILE,
    Runner,
    add_scratchpad_entries,
    cut_to_utf8_bytes,
    describe_named_agent_start_identities,
    run_named_agent_start_context_command,
    run_named_agent_start_context_nn_gdocs,
)
from nn.common.prompt_file__common import read_prompt_file

SESSION_NOTE_PROMPT_FILE = Path(__file__).with_name("named_agent_session_note__prompt.md")
SESSION_NOTE_PREVIOUS_DIALOG_PROMPT_FILE = Path(__file__).with_name("named_agent_session_note__previous_dialog__prompt.md")
SESSION_NOTE_REOPENED_PROMPT_FILE = Path(__file__).with_name("named_agent_session_note__reopened__prompt.md")
# Four such sections fit in the 48,000 bytes that a first prompt may have.
SESSION_NOTE_SECTION_MAX_BYTES = 10_000
SESSION_NOTE_REPOSITORIES = ("nedsnodes/NN", "nedsnodes/nn-gdocs")
SESSION_NOTE_NO_SCRATCHPAD = "Not read: coordination_manager sends you agy's entries as messages."


def does_agent_use_session_notes(name: str, config: Path) -> bool:
    if is_coder(name):
        return True
    try:
        return json.loads(config.read_text(encoding="utf-8"))["agents"][name].get("session_note") is not False
    except (OSError, ValueError, KeyError, TypeError, AttributeError):  # such as a new agent, which isn't in the config yet
        return True


def add_session_list_line(session_list: Path, event: str, **fields: object) -> None:
    session_list.parent.mkdir(parents=True, exist_ok=True)
    line = {"event": event, "at": datetime.now(PACIFIC).isoformat(timespec="seconds"), **fields}
    with session_list.open("a", encoding="utf-8") as file:
        file.write(json.dumps(line) + "\n")


def find_last_session_transcript(session_list: Path, claude_projects_folder: Path) -> Path | None:
    """The transcript of the session that the list's last line names, or None if it names none."""
    try:
        session_id = json.loads(session_list.read_text(encoding="utf-8").splitlines()[-1])["session_id"]
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None
    if not session_id:
        return None
    # A deleted transcript keeps its path here, so that the first prompt says it couldn't be read.
    return find_session_transcript(session_id, claude_projects_folder) or claude_projects_folder / f"{session_id}.jsonl"


def build_session_note_first_prompt(
    name: str,
    account: str,
    *,
    session: SessionPlan,
    worktree: Path,
    dialog_file: Path,
    config: Path,
    nn_gdocs: Path,
    environment: Mapping[str, str],
    opening: str,
    provenance: str,
    run: Runner,
) -> str:
    snapshot = datetime.now(PACIFIC).strftime("%Y-%m-%d %H:%M %Z")
    if session.was_parked:
        return "\n\n".join([read_prompt_file(SESSION_NOTE_REOPENED_PROMPT_FILE, name=name, snapshot=snapshot), provenance])
    if session.is_resume:
        resumed = read_prompt_file(NAMED_AGENT_START_CONTEXT_RESUMED_FILE, name=name, snapshot=snapshot)
        return add_scratchpad_entries([resumed], None, SESSION_NOTE_NO_SCRATCHPAD, provenance)

    def look_up(read: Callable[[], str]) -> str:
        try:
            return cut_section(read()) or "None."
        except Exception as error:  # noqa: BLE001 - a failed lookup must never stop an agent from starting
            return f"Not read ({type(error).__name__}: {error}). Look it up yourself."

    note, dialog_prompt = read_session_note(session.previous_transcript, dialog_file)
    crashed = session.crashed_transcript
    parts = [
        opening,
        read_prompt_file(NAMED_AGENT_START_CONTEXT_CRASHED_AGAIN_FILE, transcript=crashed) if crashed else "",
        read_prompt_file(SESSION_NOTE_PROMPT_FILE, name=name, snapshot=snapshot),
        dialog_prompt,
        "## Identities\n" + "\n".join(describe_named_agent_start_identities(account, nn_gdocs, run, environment)),
        "## Your session note: the last message of your previous session\n" + cut_section(note),
        "## Your worktree (git status)\n"
        + look_up(lambda: run_named_agent_start_context_command(["git", "-C", str(worktree), "status", "--short", "--branch"], run, environment)),
        "## Your open pull requests\n" + look_up(lambda: find_open_pull_requests(name, run, environment)),
        "## Your open rows in agent_tasks__list\n" + look_up(lambda: find_open_task_rows(name, config, nn_gdocs, run, environment)),
        provenance,
    ]
    return "\n\n".join(filter(None, parts))


def build_session_note_fallback_prompt(session: SessionPlan, opening: str, provenance: str) -> str:
    """The first prompt when build_session_note_first_prompt failed; its text is here because a broken prompt file may be the cause."""
    if session.was_parked:
        return (
            f"You had parked, and named_agent_start reopened your session. Check what changed on main meanwhile, then do what the messages ask.\n\n{provenance}"
        )
    if session.is_resume:
        return f"Your session ended without parking or handing off, and named_agent_start resumed it. Check what was done, then carry on.\n\n{provenance}"
    reads = (
        "Your start-up reads could not be preloaded, so do them yourself. You use session notes instead of a handoff doc: "
        f"your previous session's last message is in its transcript, {session.previous_transcript or 'which is not recorded'}. "
        "Read that, look up your open pull requests and your open rows in agent_tasks__list, and tell agent_systems_manager about this failure."
    )
    return f"{opening}\n\n{reads}\n\n{provenance}"


def cut_section(text: str) -> str:
    text, was_cut = cut_to_utf8_bytes(text.strip(), SESSION_NOTE_SECTION_MAX_BYTES)
    return f"{text}\n(Cut at {SESSION_NOTE_SECTION_MAX_BYTES} bytes.)" if was_cut else text


def read_session_note(transcript: Path | None, dialog_file: Path) -> tuple[str, str]:
    """(the session's last message, the prompt text that tells the new session to read the dialog)."""
    if transcript is None:
        return "None: no earlier session is recorded.", ""
    try:
        dialog, characters = write_previous_dialog(transcript, dialog_file)
        note = next((turn.text for turn in reversed(dialog.turns) if turn.speaker == "AGENT"), "None: that session wrote no message.")
        return note, read_prompt_file(SESSION_NOTE_PREVIOUS_DIALOG_PROMPT_FILE, dialog=dialog_file, characters=f"{characters:,}", transcript=transcript)
    except Exception as error:  # noqa: BLE001 - the new session must start all the same
        return f"Not read ({type(error).__name__}: {error}). Search your previous session's transcript for its last messages: {transcript}", ""


def find_open_pull_requests(name: str, run: Runner, environment: Mapping[str, str]) -> str:
    jq = f'.[] | select(.headRefName | startswith("{name}/")) | "- \\(.url) \\(.title) (\\(.headRefName))"'
    return "".join(
        run_named_agent_start_context_command(
            ["gh", "pr", "list", "--repo", repository, "--limit", "200", "--json", "url,title,headRefName", "--jq", jq], run, environment
        )
        for repository in SESSION_NOTE_REPOSITORIES
    )


def find_open_task_rows(name: str, config: Path, nn_gdocs: Path, run: Runner, environment: Mapping[str, str]) -> str:
    text = run_named_agent_start_context_nn_gdocs(nn_gdocs, ["read", read_agent_tasks_doc_id(config), "--link_addresses"], run, environment)["text"]
    tasks = parse_agent_tasks_table(text)
    by_id = {task.task_id: task for task in tasks}
    return "\n".join(
        f"- {task.task_id}: {task.title}. Blocked by: {', '.join(find_open_blockers(task, by_id)) or 'nothing'}. Next step: {task.next_step}"
        for task in tasks
        if task.owner == name and task.state not in AGENT_TASK_CLOSED_STATES
    )


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
