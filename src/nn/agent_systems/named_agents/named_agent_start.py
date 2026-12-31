"""Start a named NN agent in Claude Code with no typing.

Usage (from any folder):
    uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT

It checks that the agent's worktree (~/NN-worktrees/NAME), its instructions
(~/.config/nn-agents/NAME__instructions.md) and the account's GitHub token
(~/.config/nedsnodes/GITHUB_ACCOUNT.token) exist, sets the worktree's own git
author to GITHUB_ACCOUNT (named_agent_worktree_git_author_write.py), pre-answers
Claude Code's start-up screens in ~/.claude.json, exports the agent's instructions doc to
the instructions file (named_agent_instructions_export.py; if that fails, the file stays as it is and warnings says why),
builds the agent's standing text from it (named_agent_standing_text.py),
moves the worktree to origin/main if that loses nothing (named_agent_worktree_refresh.py), and
starts a detached tmux session named NAME in the worktree. Inside it, this module runs again with --inside-tmux (named_agent_start_inside_tmux.py): it
leaves GitHub to gh's saved sign-in if that is GITHUB_ACCOUNT's, and otherwise reads the token into GH_TOKEN, sets
IS_DEMO=1, NN_GDOCS_ACCOUNT=claude, AGENT_STATE (NAME's folder in ~/.local/state/nn-agents) and CLAUDE_CODE_TMPDIR (a folder
of NAME's own on disk, because ned-box keeps /tmp in memory), and replaces itself with

    claude --remote-control=NAME --name=NAME --remote-control-session-name-prefix=NAME
           --append-system-prompt-file STANDING-TEXT --autocompact=832500 --session-id ID "FIRST PROMPT"

and --effort=high for a coder, a test_coder or nn-leader. --settings turns off what the agent doesn't use, because the lists of tools and skills fill about 23,000 tokens at
every start: the plugins and skills that the user's claude.ai account syncs to Claude Code, unless claude_ai_plugins_agents in nn-agents.json names
the agent; and, for every agent but nn-leader, the claude.ai connectors, workflows, most of Claude Code's bundled skills, the tools ReportFindings and
ScheduleWakeup, the subagents Plan and statusline-setup, and, unless claude_ai_artifacts_agents names the agent, the tools for claude.ai artifacts.
For every agent it also turns off idle compaction, in which Claude Code compacts a large session that has been idle for a while,
and has Claude Code write summaries of the agent's thinking to the transcript.

If NAME's last session ended without named_agent_park (a crash or a kill), it resumes that session instead, with
--resume ID and the standing text as it is now, and leaves the worktree where it is (named_agent_session_record.py). --fresh starts a new session anyway.
It also resumes the session that a coder parked with room left in its context or in the middle of a job, and then moves the worktree as for a
new session. Such a session parks by itself: this tool also starts the waiting park helper, NAME-automatic-park (named_agent_park_helper.py),
unless the config says "park_quiet_wait_s": 0. Every start first ends a park helper of NAME that still waits.
But a session that belongs to another Claude account than the one signed in now would stop at Claude Code's question about that, so a new one
starts in its place, as with --previous_transcript (named_agent_session_account.py).

The first prompt of a new session holds the previous session's handoff note, a file that the old session wrote
(named_agent_session_handoff_note.py), and tells the agent to read that session's talk with the user, from a file that this tool writes if there was any
(named_agent_session_dialog.py). If the old session left a note, the prompt also names a file with the beginnings of the last messages between NAME and
other agents, which Claude Code then attaches (named_agent_last_agent_messages.py). The previous session is the last one in NAME's session list. --previous_transcript PATH
names another one by its transcript, and implies --fresh. If start_docs_agents in nn-agents.json names the agent, the prompt also names copies of the
pages that agent_start_files.json lists for its kind, which Claude Code then attaches (named_agent_start_docs.py).

--resume_without_prompt is for a program that ended an idle session on purpose, such as a restart of ned-box. It resumes that session
without a first prompt, so no turn starts and the agent waits for a message. It never starts a new session: if NAME parked, the session
belongs to another Claude account, or there is none to resume, it changes nothing and says so.

--first_prompt_only starts nothing. It writes the first prompt of a new session to ~/.local/state/nn-agents/NAME/first_prompt.md, and the
previous dialog, the last messages with other agents and the start docs beside it, for a session that is already open, such as nn-leader's in the Claude desktop app. Such a session isn't in the
session list, so the previous one is then the newest transcript of the worktree, other than the running session's own.

The first prompt is claude's positional argument, so the agent starts work at
once. The token is read only inside the tmux session, so it never appears on a
command line or in tmux's environment. The inner run uses the same Python as
the outer one (the ~/NN checkout's), never the worktree's code, which may be
on a branch without this module.

Watch the agent: tmux attach -t NAME (detach: Ctrl-b d), or open NAME in
claude.ai Remote Control.

Output is one JSON object on stdout: output_state "started" (with name,
account, worktree, the session ID and whether it was resumed, whether the git author, the presets and the instructions file and the standing text were written and whether the worktree moved), "first_prompt_written"
(--first_prompt_only; with first_prompt_file and previous_transcript), "already_running"
(NAME's tmux session exists; nothing changed), "nothing_to_resume" (--resume_without_prompt; nothing changed) or "error" (with the reasons).
Exit 0 for started and first_prompt_written, 1 for already_running and nothing_to_resume, 2 for error; each failure is also
summarized in one line on stderr. --dry-run checks the inputs and the running
session, reports whether it would write the git author or the presets and the
tmux command it would run, and writes and starts nothing. Its plan names the worktree move with its condition, unchecked. The --inside-tmux run prints nothing.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import os
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from nn.agent_systems.named_agents.claude_json_folder_trust_and_onboarding_presets_write import (
    ClaudeJsonNotAJsonObjectError,
    write_claude_json_folder_trust_and_onboarding_presets,
)
from nn.agent_systems.named_agents.named_agent_advisor_trial import find_advisor_trial_half, read_is_advisor_trial_on
from nn.agent_systems.named_agents.named_agent_github_app import NamedAgentGitHubAppError, named_agent_github_app_role, prepare_named_agent_github_app
from nn.agent_systems.named_agents.named_agent_instructions_export import InstructionsExportError, export_named_agent_instructions
from nn.agent_systems.named_agents.named_agent_park_helper_start import (
    NamedAgentParkError,
    build_named_agent_park_helper_command,
    end_waiting_park_helpers,
    read_automatic_park_quiet_wait_s,
    start_named_agent_park_helper,
)
from nn.agent_systems.named_agents.named_agent_session_account import belongs_to_another_account
from nn.agent_systems.named_agents.named_agent_session_handoff_note import (
    add_session_list_line,
    find_last_session_transcript,
    would_write_last_agent_messages,
    would_write_previous_dialog,
)
from nn.agent_systems.named_agents.named_agent_session_record import (
    NothingToResumeError,
    SessionPlan,
    find_newest_session_transcript,
    find_session_transcript,
    plan_resume_without_prompt,
    plan_session,
    write_session_record,
)
from nn.agent_systems.named_agents.named_agent_start_context import Runner
from nn.agent_systems.named_agents.named_agent_start_docs import read_gets_start_docs
from nn.agent_systems.named_agents.named_agent_start_inputs import (
    NAMED_AGENT_START_COMMAND,
    NAMED_AGENT_START_MODULE,
    NAMED_AGENT_START_TOOL_NAME,
    NamedAgentAlreadyRunningError,
    NamedAgentStartChanges,
    NamedAgentStartError,
    NamedAgentStartPaths,
    build_argparse_type,
    check_named_agent_can_start,
    check_named_agent_start_argument,
    print_named_agent_start_note,
)
from nn.agent_systems.named_agents.named_agent_start_inside_tmux import (
    NAMED_AGENT_START_INSIDE_TMUX_FLAG,
    build_named_agent_claude_settings,
    build_named_agent_first_prompt,
    build_named_agent_github_environment,
    exec_named_agent_claude,
    read_inside_tmux_arguments,
    write_named_agent_standing_text,
)
from nn.agent_systems.named_agents.named_agent_transcript_links import link_transcripts
from nn.agent_systems.named_agents.named_agent_worktree_git_author_write import NamedAgentWorktreeGitAuthorError, write_named_agent_worktree_git_author
from nn.agent_systems.named_agents.named_agent_worktree_refresh import refresh_named_agent_worktree
from nn.agent_systems.named_agents.send_named_agent_alert import ALERTS_LOG_NAME, start_named_agent_alert
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.trial_share__common import find_trial_number, read_trial_percentages

NAMED_AGENT_START_EXIT_CODES = {"started": 0, "first_prompt_written": 0, "already_running": 1, "nothing_to_resume": 1}
TMUX_WINDOW_WIDTH = "200"
TMUX_WINDOW_HEIGHT = "50"


@dataclass(kw_only=True)
class NamedAgentStartResult(NamedAgentStartChanges):
    """What start_named_agent did or, with dry_run, would do."""

    session: SessionPlan
    tmux_command: list[str]
    github_app_role: str | None  # set when the agent is switched to its App
    automatic_park_wait_s: int = 0  # above 0 if a park helper waits to park the reopened session again
    gets_start_docs: bool = False  # the new session's first prompt names its start docs
    warnings: list[str] = field(default_factory=list)  # for the caller to act on; the agent started


def start_named_agent(
    name: str,
    account: str,
    paths: NamedAgentStartPaths,
    run: Runner = subprocess.run,
    python: str = sys.executable,
    *,
    dry_run: bool = False,
    fresh: bool = False,
    previous_transcript: Path | None = None,
    resume_without_prompt: bool = False,
) -> NamedAgentStartResult:
    """Check the inputs, set the worktree's git author, write the Claude Code presets, move the worktree to main, and start NAME's tmux session.

    If NAME's last session crashed, resume it and leave the worktree alone, unless fresh. previous_transcript is the
    transcript of the session that the new one follows, if it isn't the last one in NAME's session list; with it, the session is always new.
    With resume_without_prompt, resume the last session with no first prompt, or raise NothingToResumeError before anything is written.
    A session of another Claude account isn't resumed, because it would stop at Claude Code's question about that: a new one follows it.

    With dry_run, make the same checks and report what a real run would write
    and run, without writing or starting anything.
    """
    check_named_agent_can_start(name, account, paths, run)
    if resume_without_prompt:
        session = plan_resume_without_prompt(paths.session_record(name), paths.claude_projects_folder)
    else:
        session = plan_session(paths.session_record(name), paths.claude_projects_folder, fresh=fresh or previous_transcript is not None)
    account_warnings = []
    transcript = find_session_transcript(session.session_id, paths.claude_projects_folder) if session.is_resume else None
    if transcript and belongs_to_another_account(transcript, paths.claude_json):
        reason = (
            f"session {session.session_id} belongs to another Claude account than the one signed in now, and would stop at Claude Code's question about that"
        )
        if resume_without_prompt:
            raise NothingToResumeError(reason)
        account_warnings = [f"{name}'s last session wasn't resumed: {reason}. A new one takes its place, and is told to read the old one's note and dialog"]
        previous_transcript = transcript
        session = plan_session(paths.session_record(name), paths.claude_projects_folder, fresh=True)
    role, git_author_written = set_named_agent_git_author(name, account, paths, run, python, dry_run=dry_run)
    try:
        presets_written = write_claude_json_folder_trust_and_onboarding_presets(paths.claude_json, paths.worktree(name), dry_run=dry_run)
    except ClaudeJsonNotAJsonObjectError as error:
        raise NamedAgentStartError(
            f"{error}. It holds the Claude Code login, so it was left unchanged and no agent "
            "was started. Ask the user to restore it from the newest good copy in ~/.claude/backups/.",
            NamedAgentStartChanges(git_author_written=git_author_written),
        ) from error
    except OSError as error:
        raise NamedAgentStartError(
            f"could not write {paths.claude_json} ({error}); it was left unchanged and no agent "
            "was started. Make the file and its folder writable, or free disk space.",
            NamedAgentStartChanges(git_author_written=git_author_written),
        ) from error

    if not session.is_resume:
        previous_transcript = previous_transcript or find_last_session_transcript(paths.session_list(name), paths.claude_projects_folder)
        session = dataclasses.replace(session, previous_transcript=previous_transcript)
    result = NamedAgentStartResult(
        session=session,
        tmux_command=build_named_agent_tmux_command(name, account, paths, python, session),
        github_app_role=role,
        git_author_written=git_author_written,
        presets_written=presets_written,
    )
    gets_start_docs, start_docs_warning = read_gets_start_docs(name, paths.nn_agents_config)
    result.gets_start_docs = gets_start_docs and not session.is_resume
    _, claude_settings_warnings = build_named_agent_claude_settings(name, paths.nn_agents_config)
    _, advisor_trial_warning = read_is_advisor_trial_on(paths.nn_agents_config)
    _, trial_warnings = read_trial_percentages(paths.nn_agents_config)
    result.warnings += filter(None, [*account_warnings, start_docs_warning, *claude_settings_warnings, advisor_trial_warning, *trial_warnings])
    try:
        result.automatic_park_wait_s = read_automatic_park_quiet_wait_s(name, session, paths.nn_agents_config)
    except NamedAgentParkError as error:
        result.warnings.append(f"{name}'s reopened session won't park by itself, and named_agent_park won't work either, until this is corrected: {error}")
    if dry_run:
        return result

    try:
        result.instructions_written = export_named_agent_instructions(name, paths.instructions(name), paths.nn_gdocs_program, run)
    except InstructionsExportError as error:
        result.warnings.append(f"could not export {name}'s instructions doc, so {name} starts with {paths.instructions(name)} as it was: {error}")
    try:
        result.standing_text_written = write_named_agent_standing_text(name, paths, session.session_id)
    except (OSError, ValueError) as error:
        result.warnings.append(
            f"could not write {paths.standing_text(name)}, so {name} starts with {paths.instructions(name)} as its whole instructions: {error}"
        )
    if should_refresh_worktree(session):
        result.worktree_refreshed = refresh_named_agent_worktree(paths.worktree(name), run)
    with contextlib.suppress(NamedAgentParkError):  # if tmux can't be used, the next command says so
        end_waiting_park_helpers(name, run)  # one that outlived its session would end the new one
    started = run(result.tmux_command, capture_output=True, text=True)
    if started.returncode != 0:
        raise NamedAgentStartError(f"tmux could not start session {name}: {started.stderr.strip()}", result)

    result.warnings += record_named_agent_session(name, session, paths)
    if result.automatic_park_wait_s:
        result.warnings += start_automatic_park(name, account, result.automatic_park_wait_s, paths, run, python)
    try:
        link_transcripts([paths.claude_projects_folder, paths.state_folder / "mac-transcripts"], paths.transcript_links_folder)
    except OSError as error:  # such as a transcript that Claude Code deleted meanwhile; the next start links the rest
        result.warnings.append(f"could not link every transcript into {paths.transcript_links_folder}: {error}. The next start of any agent links the rest")
    return result


def set_named_agent_git_author(name: str, account: str, paths: NamedAgentStartPaths, run: Runner, python: str, *, dry_run: bool) -> tuple[str | None, bool]:
    """(NAME's GitHub App role if it is switched to its App, whether anything was or, with dry_run, would be written)."""
    try:
        role = named_agent_github_app_role(name, paths.nn_agents_config, paths.github_app_folder)
        if role:  # the session's environment sets git's author and credentials (named_agent_github_app.py)
            return role, prepare_named_agent_github_app(name, role, python, paths.github_app_state_folder, paths.github_app_folder, run=run, dry_run=dry_run)
        token = paths.github_token(account).read_text(encoding="utf-8").strip()
        return None, write_named_agent_worktree_git_author(paths.worktree(name), account, token, run=run, dry_run=dry_run)
    except NamedAgentWorktreeGitAuthorError as error:
        raise NamedAgentStartError(f"{error} Nothing else was written and no agent was started.") from error
    except NamedAgentGitHubAppError as error:
        raise NamedAgentStartError(f"{error} No shim, bot user or preset was written (at most a cached token) and no agent was started.") from error


def build_named_agent_tmux_command(name: str, account: str, paths: NamedAgentStartPaths, python: str, session: SessionPlan) -> list[str]:
    inside_tmux = [python, "-m", NAMED_AGENT_START_MODULE, NAMED_AGENT_START_INSIDE_TMUX_FLAG, name, account, *session.launch_arguments()]
    window = ["-x", TMUX_WINDOW_WIDTH, "-y", TMUX_WINDOW_HEIGHT]
    return ["tmux", "new-session", "-d", "-s", name, "-c", str(paths.worktree(name)), *window, *inside_tmux]


def should_refresh_worktree(session: SessionPlan) -> bool:
    """A session that crashed is in the middle of something, so its files stay as they were."""
    return not session.is_resume or session.was_parked


def record_named_agent_session(name: str, session: SessionPlan, paths: NamedAgentStartPaths) -> list[str]:
    """Record the session that now runs. If that fails, return the warning: NAME runs, and only a resume after a crash is lost."""
    try:
        write_session_record(paths.session_record(name), session)
        previous_session_id = session.previous_transcript.stem if session.previous_transcript else None
        half = None if session.is_resume else find_advisor_trial_half(name, session.session_id, paths.nn_agents_config, paths.instructions(name))
        percentages, _ = read_trial_percentages(paths.nn_agents_config)
        trials = {
            trial: {"percentage": percentage, "is_in": find_trial_number(trial, session.session_id) < percentage} for trial, percentage in percentages.items()
        }
        add_session_list_line(
            paths.session_list(name),
            "start",
            session_id=session.session_id,
            resumed=session.is_resume,
            previous_session_id=previous_session_id,
            **({"advisor_trial_half": half} if half else {}),
            **({"trials": trials} if trials else {}),
        )
    except OSError as error:
        warning = (
            f"could not record {name}'s session, so after a crash the next start won't resume it: {error}. "
            f"Delete {paths.session_record(name)} if it exists: it names an older session"
        )
        return [warning]
    return []


def start_automatic_park(name: str, account: str, quiet_wait_s: int, paths: NamedAgentStartPaths, run: Runner, python: str) -> list[str]:
    """Start the helper that parks NAME's reopened session again. If that fails, alert a manager and return the warning: NAME runs all the same."""
    config = paths.nn_agents_config
    command = build_named_agent_park_helper_command(name, account, hand_off=False, quiet_wait_s=quiet_wait_s, config=config, python=python, automatic=True)
    try:
        start_named_agent_park_helper(command, run)
    except NamedAgentParkError as error:
        warning = f"{name}'s reopened session runs, but won't park by itself, though its first prompt says so: {error}"
        start_named_agent_alert(
            f"{name}-park",
            f"{warning}. Tell {name} to run named_agent_park when it has no work left.",
            config,
            print_named_agent_start_note,
            about=name,
            run=run,
            log_file=paths.state_folder / ALERTS_LOG_NAME,
        )
        return [warning]
    return []


def write_named_agent_first_prompt(
    name: str,
    account: str,
    paths: NamedAgentStartPaths,
    run: Runner = subprocess.run,
    *,
    dry_run: bool = False,
    previous_transcript: Path | None = None,
) -> Path | None:
    """For --first_prompt_only: write the first prompt of a new session and the files that it names, and start nothing.

    Return the previous session's transcript: previous_transcript, or else the newest one in the worktree that isn't the running session's own.
    """
    check_named_agent_can_start(name, account, paths, run)
    previous_transcript = previous_transcript or find_newest_session_transcript(
        paths.claude_projects_folder, paths.worktree(name), except_session_id=os.environ.get("CLAUDE_CODE_SESSION_ID")
    )
    if not dry_run:
        # The look-ups use account's sign-in, but the open session keeps its own, which on the Mac can be the user's.
        environment = build_named_agent_github_environment(name, account, paths, os.environ, run)
        session = SessionPlan("", previous_transcript=previous_transcript)
        prompt = build_named_agent_first_prompt(name, account, paths, session, environment, run, open_session_environment=os.environ)
        write_file_atomically(paths.first_prompt(name), prompt, 0o600)
    return previous_transcript


def build_named_agent_start_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=NAMED_AGENT_START_TOOL_NAME,
        prog=NAMED_AGENT_START_COMMAND,
        description=(
            "Exit 0 if the named agent started (with --dry-run: if it would start), 1 if its tmux "
            "session is already running or, with --resume_without_prompt, there is no session to resume, 2 if it could not start it. Starts a named NN agent in "
            "Claude Code in a detached tmux session, with no typing. When it reopens the parked session of a "
            "coder or test_coder, it leaves a second tmux session running, NAME-automatic-park, which parks NAME "
            "again once it is quiet, unless park_quiet_wait_s in nn-agents.json is 0. With --first_prompt_only, exit 0 "
            "if the first prompt was written, 1 and 2 as above."
        ),
    )
    plain_word = build_argparse_type(check_named_agent_start_argument)
    parser.add_argument("name", metavar="NAME", type=plain_word, help="the agent's name, for example nn-leader")
    parser.add_argument("account", metavar="GITHUB_ACCOUNT", type=plain_word, help="the agent's GitHub account, for example nn-claude")
    parser.add_argument("--dry-run", action="store_true", help="check everything and report what it would do; write and start nothing")
    parser.add_argument("--fresh", action="store_true", help="start a new session even if the last one crashed, instead of resuming it")
    parser.add_argument(
        "--previous_transcript",
        type=lambda argument: Path(argument).expanduser().absolute(),  # the new session runs in another folder
        metavar="PATH",
        help="start a new session, as --fresh does, that first reads the dialog of the session with this transcript, as after a hand-off",
    )
    parser.add_argument(
        "--first_prompt_only",
        action="store_true",
        help="start nothing: write a new session's first prompt to a file, whose path the output gives, for a session that is already open, such as one in "
        "the Claude desktop app. It follows the newest session in NAME's worktree, other than the one that runs this; previous_transcript in the output "
        "names its transcript. If that is the wrong session, run this again with --previous_transcript",
    )
    parser.add_argument(
        "--resume_without_prompt",
        action="store_true",
        help="resume the session that ended without named_agent_park, but give it no prompt, so that it does nothing until somebody writes to it: for a "
        "program that ended an idle session on purpose. Never starts a new session. Not with --fresh, --previous_transcript or --first_prompt_only",
    )
    return parser


def main(arguments: Sequence[str], paths: NamedAgentStartPaths | None = None, run: Runner = subprocess.run) -> int:
    paths = paths or NamedAgentStartPaths()
    if arguments and arguments[0] == NAMED_AGENT_START_INSIDE_TMUX_FLAG:
        name, account, session = read_inside_tmux_arguments(arguments[1:])
        exec_named_agent_claude(name, account, paths, session=session)
        return 0
    # argparse's own exits pass through: 0 with help on stdout, 2 with usage on stderr.
    parser = build_named_agent_start_parser()
    args = parser.parse_args(arguments)
    if args.resume_without_prompt and (args.fresh or args.previous_transcript or args.first_prompt_only):
        parser.error("--resume_without_prompt can't be used with --fresh, --previous_transcript or --first_prompt_only")
    output = {
        "output_state": "error",
        "name": args.name,
        "account": args.account,
        "worktree": str(paths.worktree(args.name)),
        "dry_run": args.dry_run,
        "changed": False,
        "reasons": [],
        "warnings": [],
    }
    try:
        if args.first_prompt_only:
            write_first_prompt_and_report(args, paths, run, output)
        else:
            start_and_report(args, paths, run, output)
    except NamedAgentAlreadyRunningError as error:
        output.update(output_state="already_running", reasons=[str(error)])
    except NothingToResumeError as error:
        output.update(output_state="nothing_to_resume", reasons=[f"{error}. No session was started"])
    except NamedAgentStartError as error:
        output.update(error.changes, changed=any(error.changes.values()), reasons=[str(error)])
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        if args.dry_run:
            hint = "This was a dry run, so nothing was written or started"
        elif args.first_prompt_only:
            hint = "No agent was started, and running this again is safe"
        else:
            hint = f"Before running this again, check whether the session started: tmux has-session -t ={args.name}"
        changed_or_unknown = False if args.dry_run else None
        output.update(
            output_state="error",
            changed=changed_or_unknown,
            presets_written=changed_or_unknown,
            git_author_written=changed_or_unknown,
            reasons=[f"unexpected {type(error).__name__}: {error}. {hint}"],
        )
    return print_tool_output(NAMED_AGENT_START_TOOL_NAME, output, NAMED_AGENT_START_EXIT_CODES)


def write_first_prompt_and_report(args: argparse.Namespace, paths: NamedAgentStartPaths, run: Runner, output: dict[str, object]) -> None:
    """Do what --first_prompt_only asks for, and put it into output."""
    name = args.name
    previous = write_named_agent_first_prompt(name, args.account, paths, run=run, dry_run=args.dry_run, previous_transcript=args.previous_transcript)
    gets_start_docs, start_docs_warning = read_gets_start_docs(name, paths.nn_agents_config)
    _, claude_settings_warnings = build_named_agent_claude_settings(name, paths.nn_agents_config)
    _, trial_warnings = read_trial_percentages(paths.nn_agents_config)
    output.update(
        output_state="first_prompt_written",
        changed=True,
        warnings=list(filter(None, [start_docs_warning, *claude_settings_warnings, *trial_warnings])),
        first_prompt_file=str(paths.first_prompt(name)),
        previous_transcript=str(previous) if previous else None,
    )
    if args.dry_run:
        actions = [f"write {paths.first_prompt(name)}"]
        if previous and would_write_previous_dialog(previous, paths.session_handoff_note(name, previous.stem)):
            actions.append(f"write {paths.previous_dialog(name)}")
        if previous and would_write_last_agent_messages(name, previous, paths):
            actions.append(f"write {paths.last_agent_messages(name)}")
        if gets_start_docs:
            actions.append(f"write {paths.start_docs(name)}/")
        output["planned_actions"] = actions


def start_and_report(args: argparse.Namespace, paths: NamedAgentStartPaths, run: Runner, output: dict[str, object]) -> None:
    """Start the agent or, with --dry-run, plan it, and put that into output."""
    name = args.name
    result = start_named_agent(
        name,
        args.account,
        paths,
        run=run,
        dry_run=args.dry_run,
        fresh=args.fresh,
        previous_transcript=args.previous_transcript,
        resume_without_prompt=args.resume_without_prompt,
    )
    output.update(
        output_state="started",
        changed=True,
        tmux_command=result.tmux_command,
        github_app_role=result.github_app_role,
        session_id=result.session.session_id,
        resumed=result.session.is_resume,
        warnings=result.warnings,
    )
    if args.dry_run:
        output.update(
            presets_written=False,
            presets_needed=result.presets_written,
            git_author_written=False,
            git_author_needed=result.git_author_written,
            planned_actions=plan_start_actions(name, args.account, paths, result),
        )
    else:
        output.update(result.changes(), watch=f"tmux attach -t {name} (detach Ctrl-b d), or open {name} in claude.ai Remote Control")


def plan_start_actions(name: str, account: str, paths: NamedAgentStartPaths, result: NamedAgentStartResult) -> list[str]:
    """What a real run would do, in order, from the result of a dry run."""
    session, worktree = result.session, paths.worktree(name)
    actions = []
    if result.git_author_written and result.github_app_role:
        actions.append(f"write {name}'s gh shim and record {result.github_app_role}'s bot user")
    elif result.git_author_written:
        actions.append(f"set the git author of {worktree} to {account}")
    actions.append(f"export {name}'s instructions doc to {paths.instructions(name)}")
    actions.append(f"build {paths.standing_text(name)} from it")
    if result.presets_written:
        actions.append(f"write the folder-trust and onboarding presets into {paths.claude_json}")
    if should_refresh_worktree(session):
        actions.append(f"move {worktree} to origin/main if it is clean and all its commits were merged")
    actions.append(f"end a park helper of {name} that still waits, if there is one")
    if result.gets_start_docs:
        actions.append(f"write {paths.start_docs(name)}/")
    resuming = (
        f", resuming {'parked' if session.was_parked else 'crashed'} session {session.session_id}{' without a prompt' if session.is_without_prompt else ''}"
        if session.is_resume
        else ""
    )
    actions.append(f"start tmux session {name} running claude in {worktree}{resuming}")
    if result.automatic_park_wait_s:
        actions.append(f"start a park helper, which parks {name} again once it has been quiet for at least {result.automatic_park_wait_s}s")
    return actions


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
