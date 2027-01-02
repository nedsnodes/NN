"""The session handoff note: a file that a named agent writes when it parks or hands off, for its next new session.

named_agent_park tells the agent the file's path, which holds the session's ID. If the session wrote none, as after a crash,
its last message stands in for the note. A coder's session that was opened again parks by itself, without a new note, so its note can be outdated:
the next session then gets the whole dialog too, as if there were no note. The first prompt of the agent's next new session holds the note, the path of the old session's talk with the user,
the path of the last messages with other agents (named_agent_last_agent_messages.py), and what this module looks up: the worktree's state,
NAME's open pull requests and NAME's open rows in agent_tasks__list.

NAME/session_list.jsonl lists the sessions of every agent. named_agent_start adds a
"start" line and named_agent_park an "end" line, so a start with no end after it is a session that crashed or still runs.

It is a helper of named_agent_start and named_agent_park, not a command.
"""

from __future__ import annotations

import bisect
import json
import sys
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path

from nn.agent_systems.agent_tasks.agent_tasks_table__common import (
    AGENT_TASK_CLOSED_STATES,
    find_open_blockers,
    read_agent_tasks_doc_id,
    read_agent_tasks_table,
)
from nn.agent_systems.named_agents.named_agent_context_handoff_hook import AUTOMATIC_PARK_SESSION_SUFFIX
from nn.agent_systems.named_agents.named_agent_last_agent_messages import (
    build_last_agent_messages,
    read_messages_that_could_wait,
    read_session_starts,
    write_last_agent_messages,
)
from nn.agent_systems.named_agents.named_agent_park_helper_start import NamedAgentParkError, read_automatic_park_quiet_wait_s
from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC, format_previous_dialog, read_session_dialog, write_previous_dialog
from nn.agent_systems.named_agents.named_agent_session_record import SessionPlan, find_session_transcript, read_recorded_session_id
from nn.agent_systems.named_agents.named_agent_start_context import (
    Runner,
    cut_to_utf8_bytes,
    describe_named_agent_start_identities,
    run_named_agent_start_context_command,
    run_named_agent_start_context_nn_gdocs,
)
from nn.agent_systems.named_agents.named_agent_start_inputs import NamedAgentStartPaths
from nn.common.json_file__common import append_json_line
from nn.common.prompt_file__common import read_prompt_file

RESUMED_PROMPT_FILE = Path(__file__).with_name("named_agent_start_context_resumed__prompt.md")
CRASHED_AGAIN_PROMPT_FILE = Path(__file__).with_name("named_agent_start_context_crashed_again__prompt.md")
SESSION_HANDOFF_NOTE_PROMPT_FILE = Path(__file__).with_name("named_agent_session_handoff_note__prompt.md")
SESSION_HANDOFF_NOTE_PREVIOUS_DIALOG_PROMPT_FILE = Path(__file__).with_name("named_agent_session_handoff_note_previous_dialog__prompt.md")
SESSION_HANDOFF_NOTE_REOPENED_PROMPT_FILE = Path(__file__).with_name("named_agent_session_handoff_note_reopened__prompt.md")
FIRST_PROMPT_MAX_BYTES = 47_999
# Four such sections fit in it.
SESSION_HANDOFF_NOTE_SECTION_MAX_BYTES = 10_000
NEXT_STEP_CUT_MARK = " (Cut here: read the rest in agent_tasks__list.)"
SESSION_HANDOFF_NOTE_REPOSITORY = "nedsnodes/NN"
READ_DIALOG_STEP = "Before you start work, read the old session's dialog, {dialog} ({characters} characters), in full, in parts if it is long; its first lines say what it holds."
NO_DIALOG_STEP = "The user typed nothing in that session, and it left no unread message, so there is no dialog to read."


def add_session_list_line(session_list: Path, event: str, **fields: object) -> None:
    append_json_line(session_list, {"event": event, "at": datetime.now(PACIFIC).isoformat(timespec="seconds"), **fields})


def find_last_session_transcript(session_record: Path, session_list: Path, claude_projects_folder: Path) -> Path | None:
    """The transcript of the session that the record names or, without a usable record, as after a park, the list's last line; None if neither names one.

    The record comes first, because only it has the new ID that a session gets after /clear."""
    session_id = read_recorded_session_id(session_record)
    if not session_id:
        try:
            session_id = json.loads(session_list.read_text(encoding="utf-8").splitlines()[-1])["session_id"]
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            return None
    if not session_id:
        return None
    # A deleted transcript keeps its path here, so that the first prompt says it couldn't be read.
    return find_session_transcript(session_id, claude_projects_folder) or claude_projects_folder / f"{session_id}.jsonl"


def build_session_handoff_note_first_prompt(
    name: str,
    account: str,
    paths: NamedAgentStartPaths,
    session: SessionPlan,
    environment: Mapping[str, str],
    run: Runner,
    *,
    note_file: Path | None,
    opening: str,
    at_the_start: str,
    provenance: str,
    start_docs: str,
    open_session_environment: Mapping[str, str] | None,
) -> str:
    """open_session_environment: for a session that is already open, and so doesn't get environment. Its own sign-in is checked, against account's token.
    start_docs: the part that names a new session's start docs (named_agent_start_docs.py).
    """
    config, nn_gdocs = paths.nn_agents_config, paths.nn_gdocs_program
    snapshot = datetime.now(PACIFIC).strftime("%Y-%m-%d %H:%M %Z")
    if session.was_parked:
        when_no_work = build_when_no_work_is_left(name, session, config)
        return "\n\n".join([read_prompt_file(SESSION_HANDOFF_NOTE_REOPENED_PROMPT_FILE, name=name, snapshot=snapshot, when_no_work=when_no_work), provenance])
    if session.is_resume:
        return "\n\n".join([read_prompt_file(RESUMED_PROMPT_FILE, name=name, snapshot=snapshot), provenance])

    def look_up(read: Callable[[], str]) -> str:
        try:
            return cut_section(read()) or "None."
        except Exception as error:  # noqa: BLE001 - a failed lookup must never stop an agent from starting
            return f"Not read ({type(error).__name__}: {error}). Look it up yourself."

    token_file = paths.github_token(account) if open_session_environment is not None else None
    note, note_remark, is_current = read_session_handoff_note(note_file, paths.session_list(name))
    last_message, dialog_prompt = write_dialog_and_read_last_message(name, session.previous_transcript, paths, has_note=is_current)
    agent_messages_step = write_last_agent_messages(name, session.previous_transcript, paths, has_note=is_current)
    crashed = session.crashed_transcript
    parts = [
        opening,
        start_docs,
        read_prompt_file(CRASHED_AGAIN_PROMPT_FILE, transcript=crashed) if crashed else "",
        read_prompt_file(SESSION_HANDOFF_NOTE_PROMPT_FILE, name=name, snapshot=snapshot),
        dialog_prompt,
        agent_messages_step,
        "## Identities\n" + "\n".join(describe_named_agent_start_identities(account, nn_gdocs, run, open_session_environment or environment, token_file)),
        build_session_handoff_note_section(note, note_remark, last_message),
        "## Your worktree (git status)\n"
        + look_up(lambda: run_named_agent_start_context_command(["git", "-C", str(paths.worktree(name)), "status", "--short", "--branch"], run, environment)),
        "## Your open pull requests\n" + look_up(lambda: find_open_pull_requests(name, run, environment)),
        "## Your open rows in agent_tasks__list\n" + look_up(lambda: find_open_task_rows(name, config, nn_gdocs, run, environment)),
        provenance,
    ]
    return join_first_prompt(parts, at_the_start, paths.instructions(name))


def build_when_no_work_is_left(name: str, session: SessionPlan, config: Path) -> str:
    """What a coder whose parked session was reopened does when it has no work left."""
    try:
        parks_by_itself = read_automatic_park_quiet_wait_s(name, session, config) > 0
    except NamedAgentParkError:  # start_named_agent has warned its caller
        parks_by_itself = False
    if not parks_by_itself:
        return "run named_agent_park again at once: your session stays open until it has been quiet for a while, and messages still reach it until then."
    return (
        "just end your turn: this session parks by itself once it has been quiet for a while, so don't run named_agent_park, even if your instructions say to, and write no note. "
        "If you wait for a timer or a scheduled wake-up of this session, which that park can't see, "
        f'cancel it with tmux kill-session -t "={name}{AUTOMATIC_PARK_SESSION_SUFFIX}", and run named_agent_park when you have no work left.'
    )


def join_first_prompt(parts: list[str], at_the_start: str, instructions: Path) -> str:
    """Join the parts, with at_the_start after the first one, cut if the prompt would be too long."""

    def join(section: str) -> str:
        return "\n\n".join(filter(None, [parts[0], section, *parts[1:]]))

    if not at_the_start:
        return join("")
    heading, cut_notice = "## At the start, from your instructions\n", f"\n(Cut here: read the rest in {instructions}.)"
    prompt = join(heading + at_the_start)
    if len(prompt.encode("utf-8")) <= FIRST_PROMPT_MAX_BYTES:
        return prompt
    room = FIRST_PROMPT_MAX_BYTES - len(join(heading + cut_notice).encode("utf-8"))
    return join(heading + cut_to_utf8_bytes(at_the_start, max(0, room))[0] + cut_notice)


def build_session_handoff_note_fallback_prompt(
    name: str, session: SessionPlan, note_file: Path | None, opening: str, at_the_start: str, instructions: Path, provenance: str
) -> str:
    """The first prompt when build_session_handoff_note_first_prompt failed; its text is here because a broken prompt file may be the cause."""
    keep_files = (
        "Put scripts, drafts and other files that you won't need later in your scratch folder: "
        "it is emptied 90 minutes after your session closes. "
        "If you will need one later, move it to your worktree's temp/ folder, which Git ignores, and name it in your session handoff note or in a task row. "
        "Commit what belongs in the repo. "
        f"Keep any other file, in your worktree or in ~/.local/state/nn-agents/{name}, only if it is a log or a result, "
        "or if a task row, your session handoff note, a doc or a program names it."
    )
    if session.was_parked:
        parts = ["You had parked, and named_agent_start reopened your session. Check what changed on main meanwhile, then do what the messages ask."]
    elif session.is_resume:
        parts = ["Your session ended without parking or handing off, and named_agent_start resumed it. Check what was done, then carry on."]
    else:
        parts = [
            opening,
            (
                "Your start-up reads could not be preloaded, so do them yourself. "
                + (
                    f"Your session handoff note is {note_file}. If that file is missing or empty, the last message in your previous session's "
                    f"transcript, {session.previous_transcript}, stands in for it. Read it, "
                    if note_file
                    else "No earlier session is recorded, so there is no session handoff note. "
                )
                + "Look up your open pull requests and your open rows in agent_tasks__list, and tell agent_systems_manager about this failure."
            ),
        ]
    return join_first_prompt([*parts, keep_files, provenance], "" if session.is_resume else at_the_start, instructions)


def cut_section(text: str) -> str:
    text, was_cut = cut_to_utf8_bytes(text.strip(), SESSION_HANDOFF_NOTE_SECTION_MAX_BYTES)
    return f"{text}\n(Cut at {SESSION_HANDOFF_NOTE_SECTION_MAX_BYTES} bytes.)" if was_cut else text


def read_session_handoff_note(note_file: Path | None, session_list: Path) -> tuple[str, str, bool]:
    """(the previous session's note, when it was written, whether it is current), or ("", why there is none, False).

    note_file is None if there was no such session. A note is outdated if its session was opened again after it was last written."""
    if note_file is None:
        return "", "", False
    try:
        note = note_file.read_text(encoding="utf-8", errors="replace").strip()
        written = datetime.fromtimestamp(note_file.stat().st_mtime, PACIFIC)
    except FileNotFoundError:
        return "", "Your previous session wrote no note.", False
    except OSError as error:
        return "", f"Your previous session's note file could not be read ({type(error).__name__}: {error}).", False
    if not note:
        return "", f"Your previous session's note file, {note_file}, is empty.", False
    remark = f"written {written:%Y-%m-%d %H:%M %Z}"
    if any(is_resumed and session_id == note_file.stem and at > written for session_id, at, is_resumed in read_session_starts(session_list)):
        return note, f"{remark}, and outdated: your previous session was opened again afterwards, and only its dialog says what it did then", False
    return note, remark, True


def build_session_handoff_note_section(note: str, remark: str, last_message: str) -> str:
    """The previous session's note with its time, or its last message if it wrote none. note and remark are the first two that read_session_handoff_note returns."""
    heading = "## Your session handoff note"
    if note:
        return f"{heading}, {remark}\n{cut_section(note)}"
    missing = f"{remark} Its last message stands in for the note:\n" if remark else ""
    return f"{heading}\n{missing}{cut_section(last_message)}"


def has_current_note(name: str, transcript: Path, paths: NamedAgentStartPaths) -> bool:
    return read_session_handoff_note(paths.session_handoff_note(name, transcript.stem), paths.session_list(name))[2]


def would_write_previous_dialog(name: str, transcript: Path, paths: NamedAgentStartPaths) -> bool:
    """Whether a start that isn't a dry run writes the previous dialog's file."""
    try:
        return bool(format_previous_dialog(read_session_dialog(transcript), transcript, has_note=has_current_note(name, transcript, paths)))
    except OSError:
        return False


def would_write_last_agent_messages(name: str, transcript: Path, paths: NamedAgentStartPaths) -> bool:
    """Whether a start that isn't a dry run writes the file of the last messages with other agents."""
    try:
        return bool(has_current_note(name, transcript, paths) and build_last_agent_messages(name, transcript, paths))
    except (OSError, ValueError):
        return False


def write_dialog_and_read_last_message(name: str, transcript: Path | None, paths: NamedAgentStartPaths, *, has_note: bool) -> tuple[str, str]:
    """(the session's last message, the prompt text that tells the new session to read the dialog, that there is none, or why it can't)."""
    if transcript is None:
        return "None: no earlier session is recorded.", ""
    dialog_file = paths.previous_dialog(name)
    try:
        could_wait = [] if has_note else read_messages_that_could_wait(name, transcript, paths.state_folder)
        dialog, characters = write_previous_dialog(transcript, dialog_file, has_note=has_note, messages_that_could_wait=could_wait)
        dialog_step = READ_DIALOG_STEP.format(dialog=dialog_file, characters=f"{characters:,}") if characters else NO_DIALOG_STEP
        last_message = next((turn.text for turn in reversed(dialog.turns) if turn.speaker == "AGENT"), "None: that session wrote no message.")
        return last_message, read_prompt_file(SESSION_HANDOFF_NOTE_PREVIOUS_DIALOG_PROMPT_FILE, dialog_step=dialog_step, transcript=transcript)
    except Exception as error:  # noqa: BLE001 - the new session must start all the same
        failure = (
            f"Your previous session's dialog could not be written ({type(error).__name__}: {error}). Search its transcript for its last messages: {transcript}"
        )
        return "Not read.", failure


def find_open_pull_requests(name: str, run: Runner, environment: Mapping[str, str]) -> str:
    jq = f'.[] | select(.headRefName | startswith("{name}/")) | "- \\(.url) \\(.title) (\\(.headRefName))"'
    command = ["gh", "pr", "list", "--repo", SESSION_HANDOFF_NOTE_REPOSITORY, "--limit", "200", "--json", "url,title,headRefName", "--jq", jq]
    return run_named_agent_start_context_command(command, run, environment)


def find_open_task_rows(name: str, config: Path, nn_gdocs: Path, run: Runner, environment: Mapping[str, str]) -> str:
    text = run_named_agent_start_context_nn_gdocs(
        nn_gdocs, ["read", read_agent_tasks_doc_id(config), "--link_addresses", "--pending_suggestions", "mark"], run, environment
    )["text"]
    table = read_agent_tasks_table(text)
    by_id = {task.task_id: task for task in table.tasks}
    rows = [
        (f"- {task.task_id}: {task.title}. Blocked by: {', '.join(find_open_blockers(task, by_id, table.bad_ids)) or 'nothing'}. Next step: ", task.next_step)
        for task in table.tasks
        if task.owner == name and task.state not in AGENT_TASK_CLOSED_STATES
    ]
    if not table.errors:
        return fit_task_rows(rows, SESSION_HANDOFF_NOTE_SECTION_MAX_BYTES)
    bad_rows = "\n\nThese rows break a rule of the table, so they aren't listed above. If one is yours, correct it:\n" + "\n".join(
        f"- {error}" for error in table.errors
    )
    return (fit_task_rows(rows, max(0, SESSION_HANDOFF_NOTE_SECTION_MAX_BYTES - len(bad_rows.encode("utf-8")))) or "None.") + bad_rows


def fit_task_rows(rows: list[tuple[str, str]], max_bytes: int) -> str:
    """Every row, as (all but its next step, its next step), with the longest next steps cut to one length, the longest that lets all rows fit."""

    def join(length: int) -> str:
        return "\n".join(start + cut_next_step(next_step, length) for start, next_step in rows)

    too_long = bisect.bisect_right(range(max_bytes + 1), max_bytes, key=lambda length: len(join(length).encode("utf-8")))
    return join(max(0, too_long - 1))


def cut_next_step(next_step: str, length: int) -> str:
    """next_step cut to length bytes, with a mark; whole if the mark would make it no shorter."""
    if len(next_step.encode("utf-8")) <= length + len(NEXT_STEP_CUT_MARK):
        return next_step
    return cut_to_utf8_bytes(next_step, length)[0] + NEXT_STEP_CUT_MARK


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
