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
starts a detached tmux session named NAME in the worktree. Inside it, this module runs again with --inside-tmux: it
leaves GitHub to gh's saved sign-in if that is GITHUB_ACCOUNT's, and otherwise reads the token into GH_TOKEN, sets
IS_DEMO=1 and CLAUDE_CODE_TMPDIR (a folder of NAME's own on disk, because ned-box keeps /tmp in memory), and replaces
itself with

    claude --remote-control=NAME --name=NAME --remote-control-session-name-prefix=NAME
           --append-system-prompt-file STANDING-TEXT --autocompact=645000 --session-id ID "FIRST PROMPT"

and --effort=high for a coder or test_coder.

If NAME's last session ended without named_agent_park (a crash or a kill), it resumes that session instead, with
--resume ID and the standing text as it is now, and leaves the worktree where it is (named_agent_session_record.py). --fresh starts a new session anyway.
It also resumes the session that a coder parked with room left in its context or in the middle of a job, and then moves the worktree as for a
new session. Such a session parks by itself: this tool also starts the waiting park helper, NAME-automatic-park (named_agent_park.py),
unless the config says "park_quiet_wait_s": 0. Every start first ends a park helper of NAME that still waits.

The first prompt of a new session holds the previous session's handoff note, a file that the old session wrote
(named_agent_session_handoff_note.py), and tells the agent to read that session's talk with the user, from a file that this tool writes if there was any
(named_agent_session_dialog.py). The previous session is the last one in NAME's session list. --previous_transcript PATH
names another one by its transcript, and implies --fresh. If start_docs_agents in nn-agents.json names the agent, the prompt also names copies of the
pages that agent_start_files.json lists for its kind, which Claude Code then attaches (named_agent_start_docs.py).

--first_prompt_only starts nothing. It writes the first prompt of a new session to ~/.local/state/nn-agents/NAME/first_prompt.md, and the
previous dialog and the start docs beside it, for a session that is already open, such as nn-leader's in the Claude desktop app. Such a session isn't in the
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
(NAME's tmux session exists; nothing changed) or "error" (with the reasons).
Exit 0 for started and first_prompt_written, 1 for already_running, 2 for error; each failure is also
summarized in one line on stderr. --dry-run checks the inputs and the running
session, reports whether it would write the git author or the presets and the
tmux command it would run, and writes and starts nothing. Its plan names the worktree move with its condition, unchecked. The --inside-tmux run prints nothing.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from nn.agent_systems.named_agents.claude_json_folder_trust_and_onboarding_presets_write import (
    ClaudeJsonNotAJsonObjectError,
    write_claude_json_folder_trust_and_onboarding_presets,
)
from nn.agent_systems.named_agents.named_agent_context_handoff_hook import find_session_handoff_note, find_session_record, is_coder
from nn.agent_systems.named_agents.named_agent_github_app import (
    NAMED_AGENT_GITHUB_APP_STATE_FOLDER,
    NAMED_AGENT_GITHUB_APP_VARIABLE,
    NamedAgentGitHubAppError,
    build_named_agent_github_app_environment,
    named_agent_github_app_role,
    prepare_named_agent_github_app,
    read_named_agent_github_app_identity,
)
from nn.agent_systems.named_agents.named_agent_instructions_export import InstructionsExportError, export_named_agent_instructions
from nn.agent_systems.named_agents.named_agent_park_helper_start import (
    NamedAgentParkError,
    build_named_agent_park_helper_command,
    end_waiting_park_helpers,
    read_automatic_park_quiet_wait_s,
    start_named_agent_park_helper,
)
from nn.agent_systems.named_agents.named_agent_session_dialog import replace_private_file
from nn.agent_systems.named_agents.named_agent_session_handoff_note import (
    add_session_list_line,
    build_session_handoff_note_fallback_prompt,
    build_session_handoff_note_first_prompt,
    find_last_session_transcript,
    would_write_previous_dialog,
)
from nn.agent_systems.named_agents.named_agent_session_record import SessionPlan, find_newest_session_transcript, plan_session, write_session_record
from nn.agent_systems.named_agents.named_agent_standing_text import read_at_the_start_part, write_standing_text
from nn.agent_systems.named_agents.named_agent_start_docs import build_start_docs_section, read_gets_start_docs
from nn.agent_systems.named_agents.named_agent_transcript_links import link_transcripts
from nn.agent_systems.named_agents.named_agent_worktree_git_author_write import (
    NamedAgentWorktreeGitAuthorError,
    write_named_agent_worktree_git_author,
)
from nn.agent_systems.named_agents.named_agent_worktree_refresh import refresh_named_agent_worktree
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.nn_agents_config__common import NN_AGENTS_CONFIG_FILE_NAME, NnAgentsConfigError, read_nn_agents_config
from nn.common.prompt_file__common import PromptFileError, read_prompt_file
from nn.identity_and_security.github_token_mint.github_token_mint import GITHUB_APP_FOLDER
from nn.identity_and_security.github_tokens__common import GITHUB_CREDENTIAL_VARIABLES

NAMED_AGENT_START_TOOL_NAME = "named_agent_start"
NAMED_AGENT_START_MODULE = "nn.agent_systems.named_agents.named_agent_start"
NAMED_AGENT_START_COMMAND = f"uv run --project ~/NN python -m {NAMED_AGENT_START_MODULE}"
NAMED_AGENT_START_INSIDE_TMUX_FLAG = "--inside-tmux"
NAMED_AGENT_START_EXIT_CODES = {"started": 0, "first_prompt_written": 0, "already_running": 1}
# The first prompt's opening line and its last line, which says the launch wrote it; masters in NN Agent Instructions.
NAMED_AGENT_FIRST_PROMPT_OPENING_FILE = Path(__file__).with_name("named_agent_start_opening__prompt.md")
NAMED_AGENT_FIRST_PROMPT_PROVENANCE_FILE = Path(__file__).with_name("named_agent_start_provenance__prompt.md")
# Names and accounts become file names and a tmux target, where ":" and "." mean window and pane.
NAMED_AGENT_START_ARGUMENT_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
GH_CONFIG_TIMEOUT_S = 10
TMUX_WINDOW_WIDTH = "200"
TMUX_WINDOW_HEIGHT = "50"


@dataclass(frozen=True)
class NamedAgentStartPaths:
    """Where named_agent_start looks for each input; tests point these at a temporary folder."""

    worktrees_folder: Path = field(default_factory=lambda: Path.home() / "NN-worktrees")
    instructions_folder: Path = field(default_factory=lambda: Path.home() / ".config" / "nn-agents")
    github_token_folder: Path = field(default_factory=lambda: Path.home() / ".config" / "nedsnodes")
    claude_json: Path = field(default_factory=lambda: Path.home() / ".claude.json")
    nn_gdocs_bin_folder: Path = field(default_factory=lambda: Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin")
    state_folder: Path = field(default_factory=lambda: Path.home() / ".local" / "state" / "nn-agents")
    claude_projects_folder: Path = field(default_factory=lambda: Path.home() / ".claude" / "projects")  # Claude Code's transcripts
    transcript_links_folder: Path = field(default_factory=lambda: Path.home() / ".local" / "state" / "NN_logs" / "agent_systems" / "session_records")
    shared_texts: Path = Path(__file__).parents[1] / "agent_instructions"  # what the standing texts of several agents share
    github_app_folder: Path = GITHUB_APP_FOLDER
    github_app_state_folder: Path = NAMED_AGENT_GITHUB_APP_STATE_FOLDER

    def worktree(self, name: str) -> Path:
        return self.worktrees_folder / name

    def instructions(self, name: str) -> Path:
        return self.instructions_folder / f"{name}__instructions.md"

    def standing_text(self, name: str) -> Path:
        return self.state_folder / name / "standing_text.md"

    def github_token(self, account: str) -> Path:
        return self.github_token_folder / f"{account}.token"

    def session_record(self, name: str) -> Path:
        return find_session_record(self.state_folder, name)

    def session_list(self, name: str) -> Path:
        return self.state_folder / name / "session_list.jsonl"

    def previous_dialog(self, name: str) -> Path:
        return self.state_folder / name / "previous_dialog.md"

    def first_prompt(self, name: str) -> Path:
        return self.state_folder / name / "first_prompt.md"

    def start_docs(self, name: str) -> Path:
        return self.state_folder / name / "start_docs"

    def session_handoff_note(self, name: str, session_id: str) -> Path:
        return find_session_handoff_note(self.state_folder, name, session_id)

    def claude_temporary_folder(self, name: str) -> Path:
        """NAME's CLAUDE_CODE_TMPDIR. Keep it short: a Unix socket's path in it may have at most 107 bytes."""
        return self.state_folder / "claude_tmp" / name

    @property
    def nn_gdocs_program(self) -> Path:
        return self.nn_gdocs_bin_folder / "nn-gdocs"


class NamedAgentStartError(Exception):
    """A launch input is missing or unusable, or tmux failed; the message says which and what to do."""

    def __init__(
        self,
        message: str,
        *,
        presets_written: bool = False,
        git_author_written: bool = False,
        instructions_written: bool = False,
        standing_text_written: bool = False,
        worktree_refreshed: bool = False,
    ) -> None:
        super().__init__(message)
        self.instructions_written = instructions_written
        self.standing_text_written = standing_text_written
        self.presets_written = presets_written
        self.git_author_written = git_author_written
        self.worktree_refreshed = worktree_refreshed


class NamedAgentAlreadyRunningError(NamedAgentStartError):
    """NAME's tmux session is already running, so the launch was refused on purpose."""


@dataclass
class NamedAgentStartResult:
    """What start_named_agent did or, with dry_run, would do."""

    presets_written: bool
    tmux_command: list[str]
    session: SessionPlan
    git_author_written: bool = False
    instructions_written: bool = False
    standing_text_written: bool = False
    worktree_refreshed: bool = False
    automatic_park_wait_s: int = 0  # above 0 if a park helper waits to park the reopened session again
    gets_start_docs: bool = False  # the new session's first prompt names its start docs
    github_app_role: str | None = None  # set when the agent is switched to its App: git_author_written then means its shim and bot user
    warnings: list[str] = field(default_factory=list)  # for the caller to act on; the agent started


def read_named_agent_first_prompt_lines(name: str) -> tuple[str, str]:
    """(opening, provenance) of the first prompt, from their prompt files; NamedAgentStartError if either is unusable."""
    try:
        return read_prompt_file(NAMED_AGENT_FIRST_PROMPT_OPENING_FILE, name=name), read_prompt_file(NAMED_AGENT_FIRST_PROMPT_PROVENANCE_FILE)
    except PromptFileError as error:
        raise NamedAgentStartError(str(error)) from error


# With CLAUDE_AUTOCOMPACT_PCT_OVERRIDE=80 in ~/.claude/settings.json, Claude Code compacts at 80% of this less 20,000: about 500,000 tokens.
AUTOCOMPACT_WINDOW_TOKENS = 645_000


def build_named_agent_claude_command(name: str, system_prompt_addition: Path, first_prompt: str, session: SessionPlan | None = None) -> list[str]:
    return [
        "claude",
        f"--remote-control={name}",
        f"--name={name}",
        f"--remote-control-session-name-prefix={name}",
        "--append-system-prompt-file",
        str(system_prompt_addition),
        f"--autocompact={AUTOCOMPACT_WINDOW_TOKENS}",
        *(["--effort=high"] if is_coder(name) else []),
        *(session.claude_arguments(will_be_reopened=is_coder(name)) if session else []),
        first_prompt,
    ]


def check_named_agent_start_argument(argument: str) -> str:
    """Return argument if it is a plain word fit for a file name and a tmux target; raise ValueError if not."""
    if not NAMED_AGENT_START_ARGUMENT_PATTERN.fullmatch(argument):
        raise ValueError(f"{argument!r} isn't a valid NAME or GITHUB_ACCOUNT: use letters, digits, '-' and '_', starting with a letter or digit.")
    return argument


def check_named_agent_start_inputs(name: str, account: str, paths: NamedAgentStartPaths) -> None:
    for argument in (name, account):
        try:
            check_named_agent_start_argument(argument)
        except ValueError as error:
            raise NamedAgentStartError(str(error)) from error
    if not paths.worktree(name).is_dir():
        raise NamedAgentStartError(f"no worktree {paths.worktree(name)}: create it first (NN Named Agents Lifecycle).")
    for label, path in (("instructions", paths.instructions(name)), ("token", paths.github_token(account))):
        if not path.is_file() or not path.read_text(encoding="utf-8").strip():
            raise NamedAgentStartError(f"no {label} file {path}, or it is blank.")


def check_named_agent_is_not_running(name: str, run: Callable[..., subprocess.CompletedProcess]) -> None:
    # "=NAME" asks tmux for an exact match, so "nn" doesn't match a session "nn-leader".
    try:
        has_session = run(["tmux", "has-session", "-t", f"={name}"], capture_output=True)
    except FileNotFoundError as error:
        raise NamedAgentStartError("tmux is not on PATH, so nothing was written or started. Install it (brew install tmux) and run this again.") from error
    if has_session.returncode == 0:
        raise NamedAgentAlreadyRunningError(
            f"{name} is already running, so nothing was started. To reach it, use SendMessage. (A person can attach: tmux attach -t {name}.)"
        )


def build_named_agent_tmux_command(name: str, account: str, paths: NamedAgentStartPaths, python: str, session: SessionPlan) -> list[str]:
    return [
        "tmux",
        "new-session",
        "-d",
        "-s",
        name,
        "-c",
        str(paths.worktree(name)),
        "-x",
        TMUX_WINDOW_WIDTH,
        "-y",
        TMUX_WINDOW_HEIGHT,
        python,
        "-m",
        NAMED_AGENT_START_MODULE,
        NAMED_AGENT_START_INSIDE_TMUX_FLAG,
        name,
        account,
        *session.launch_arguments(),
    ]


def start_named_agent(
    name: str,
    account: str,
    paths: NamedAgentStartPaths,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    python: str = sys.executable,
    *,
    dry_run: bool = False,
    fresh: bool = False,
    previous_transcript: Path | None = None,
) -> NamedAgentStartResult:
    """Check the inputs, set the worktree's git author, write the Claude Code presets, move the worktree to main, and start NAME's tmux session.

    If NAME's last session crashed, resume it and leave the worktree alone, unless fresh. previous_transcript is the
    transcript of the session that the new one follows, if it isn't the last one in NAME's session list; with it, the session is always new.

    With dry_run, make the same checks and report what a real run would write
    and run, without writing or starting anything.
    """
    check_named_agent_start_inputs(name, account, paths)
    # A broken prompt file stops the launch here, before anything is written.
    read_named_agent_first_prompt_lines(name)
    check_named_agent_is_not_running(name, run)
    try:
        role = named_agent_github_app_role(name, paths.instructions_folder / NN_AGENTS_CONFIG_FILE_NAME, paths.github_app_folder)
        if role:  # the session's environment sets git's author and credentials (named_agent_github_app.py)
            git_author_written = prepare_named_agent_github_app(
                name, role, python, paths.github_app_state_folder, paths.github_app_folder, run=run, dry_run=dry_run
            )
        else:
            token = paths.github_token(account).read_text(encoding="utf-8").strip()
            git_author_written = write_named_agent_worktree_git_author(paths.worktree(name), account, token, run=run, dry_run=dry_run)
    except NamedAgentWorktreeGitAuthorError as error:
        raise NamedAgentStartError(f"{error} Nothing else was written and no agent was started.") from error
    except NamedAgentGitHubAppError as error:
        raise NamedAgentStartError(f"{error} No shim, bot user or preset was written (at most a cached token) and no agent was started.") from error
    try:
        presets_written = write_claude_json_folder_trust_and_onboarding_presets(paths.claude_json, paths.worktree(name), dry_run=dry_run)
    except ClaudeJsonNotAJsonObjectError as error:
        raise NamedAgentStartError(
            f"{error}. It holds the Claude Code login, so it was left unchanged and no agent "
            "was started. Ask the user to restore it from the newest good copy in ~/.claude/backups/.",
            git_author_written=git_author_written,
        ) from error
    except OSError as error:
        raise NamedAgentStartError(
            f"could not write {paths.claude_json} ({error}); it was left unchanged and no agent "
            "was started. Make the file and its folder writable, or free disk space.",
            git_author_written=git_author_written,
        ) from error
    session = plan_session(paths.session_record(name), paths.claude_projects_folder, fresh=fresh or previous_transcript is not None)
    if not session.is_resume and previous_transcript is None:
        previous_transcript = find_last_session_transcript(paths.session_list(name), paths.claude_projects_folder)
    if previous_transcript:
        session = dataclasses.replace(session, previous_transcript=previous_transcript)
    tmux_command = build_named_agent_tmux_command(name, account, paths, python, session)
    instructions_written = standing_text_written = worktree_refreshed = False
    gets_start_docs, start_docs_warning = read_gets_start_docs(name, paths.instructions_folder / NN_AGENTS_CONFIG_FILE_NAME)
    warnings = [start_docs_warning] if start_docs_warning else []
    automatic_park_wait_s = 0
    try:
        automatic_park_wait_s = read_automatic_park_quiet_wait_s(name, session, paths.instructions_folder / NN_AGENTS_CONFIG_FILE_NAME)
    except NamedAgentParkError as error:
        warnings.append(f"{name}'s reopened session won't park by itself, and named_agent_park won't work either, until this is corrected: {error}")
    if not dry_run:
        try:
            instructions_written = export_named_agent_instructions(name, paths.instructions(name), paths.nn_gdocs_program, run)
        except InstructionsExportError as error:
            warnings.append(f"could not export {name}'s instructions doc, so {name} starts with {paths.instructions(name)} as it was: {error}")
        try:
            standing_text_written = write_named_agent_standing_text(name, paths)
        except (OSError, ValueError) as error:
            warnings.append(f"could not write {paths.standing_text(name)}, so {name} starts with {paths.instructions(name)} as its whole instructions: {error}")
        if not session.is_resume or session.was_parked:  # a session that crashed is in the middle of something, so its files stay as they were
            worktree_refreshed = refresh_named_agent_worktree(paths.worktree(name), run)
        with contextlib.suppress(NamedAgentParkError):  # if tmux can't be used, the next command says so
            end_waiting_park_helpers(name, run)  # one that outlived its session would end the new one
        started = run(tmux_command, capture_output=True, text=True)
        if started.returncode != 0:
            raise NamedAgentStartError(
                f"tmux could not start session {name}: {started.stderr.strip()}",
                presets_written=presets_written,
                git_author_written=git_author_written,
                instructions_written=instructions_written,
                standing_text_written=standing_text_written,
                worktree_refreshed=worktree_refreshed,
            )
        try:
            write_session_record(paths.session_record(name), session)
            previous_session_id = previous_transcript.stem if previous_transcript else None
            add_session_list_line(
                paths.session_list(name), "start", session_id=session.session_id, resumed=session.is_resume, previous_session_id=previous_session_id
            )
        except OSError as error:  # NAME runs; only a resume after a crash is lost
            warnings.append(
                f"could not record {name}'s session, so after a crash the next start won't resume it: {error}. "
                f"Delete {paths.session_record(name)} if it exists: it names an older session"
            )
        if automatic_park_wait_s:
            warnings += start_automatic_park(name, account, automatic_park_wait_s, paths, run, python)
        try:
            link_transcripts([paths.claude_projects_folder, paths.state_folder / "mac-transcripts"], paths.transcript_links_folder)
        except OSError as error:  # such as a transcript that Claude Code deleted meanwhile; the next start links the rest
            warnings.append(f"could not link every transcript into {paths.transcript_links_folder}: {error}. The next start of any agent links the rest")
    return NamedAgentStartResult(
        presets_written=presets_written,
        tmux_command=tmux_command,
        session=session,
        git_author_written=git_author_written,
        instructions_written=instructions_written,
        standing_text_written=standing_text_written,
        worktree_refreshed=worktree_refreshed,
        automatic_park_wait_s=automatic_park_wait_s,
        gets_start_docs=gets_start_docs and not session.is_resume,
        github_app_role=role,
        warnings=warnings,
    )


def start_automatic_park(
    name: str, account: str, quiet_wait_s: int, paths: NamedAgentStartPaths, run: Callable[..., subprocess.CompletedProcess], python: str
) -> list[str]:
    """Start the helper that parks NAME's reopened session again. If that fails, alert a manager and return the warning: NAME runs all the same."""
    # Imported here because it imports this module.
    from nn.agent_systems.named_agents.send_named_agent_alert import ALERTS_LOG_NAME, start_named_agent_alert

    config = paths.instructions_folder / NN_AGENTS_CONFIG_FILE_NAME
    command = build_named_agent_park_helper_command(name, account, hand_off=False, quiet_wait_s=quiet_wait_s, config=config, python=python, automatic=True)
    try:
        start_named_agent_park_helper(command, run)
    except NamedAgentParkError as error:
        warning = f"{name}'s reopened session runs, but won't park by itself, though its first prompt says so: {error}"
        start_named_agent_alert(
            f"{name}-park",
            f"{warning}. Tell {name} to run named_agent_park when it has no work left.",
            config,
            lambda line: print(f"{NAMED_AGENT_START_TOOL_NAME}: {line}", file=sys.stderr),
            about=name,
            run=run,
            log_file=paths.state_folder / ALERTS_LOG_NAME,
        )
        return [warning]
    return []


def write_named_agent_standing_text(name: str, paths: NamedAgentStartPaths) -> bool:
    return write_standing_text(name, paths.instructions(name), paths.shared_texts, paths.standing_text(name))


def read_nn_agents_folder_id(paths: NamedAgentStartPaths) -> str | None:
    """The NN Drive folder ID from ~/.config/nn-agents/nn-agents.json; None, with one line on stderr unless the file is just missing, otherwise."""
    config = paths.instructions_folder / NN_AGENTS_CONFIG_FILE_NAME
    if not config.exists():
        return None
    try:
        folder_id = read_nn_agents_config(config).get("folder_id")
    except NnAgentsConfigError as error:
        folder_id = error
    if isinstance(folder_id, str) and folder_id:
        return folder_id
    print(f"{NAMED_AGENT_START_TOOL_NAME}: {config} has no usable folder_id ({folder_id!r}); NN_GDOCS_DEFAULT_FOLDER not set", file=sys.stderr)
    return None


def set_claude_temporary_folder(environment: dict[str, str], folder: Path) -> None:
    """Point CLAUDE_CODE_TMPDIR at folder, making it if needed; if that fails, remove the variable, so claude uses /tmp."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)  # claude puts its messaging socket here
    except OSError as error:
        print(f"{NAMED_AGENT_START_TOOL_NAME}: can't use {folder} ({error}), so this session's temporary files go to /tmp", file=sys.stderr)
        environment.pop("CLAUDE_CODE_TMPDIR", None)
        return
    environment["CLAUDE_CODE_TMPDIR"] = str(folder)


def is_gh_signed_in_as(account: str, environment: Mapping[str, str], run: Callable[..., subprocess.CompletedProcess]) -> bool:
    """Whether account is the active one in gh's saved sign-in; False if gh can't tell. environment must hold no GitHub token."""
    try:
        done = run(["gh", "config", "get", "--host", "github.com", "user"], capture_output=True, text=True, timeout=GH_CONFIG_TIMEOUT_S, env=environment)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0 and done.stdout.strip() == account


def build_named_agent_github_environment(
    name: str, account: str, paths: NamedAgentStartPaths, environment: Mapping[str, str], run: Callable[..., subprocess.CompletedProcess]
) -> dict[str, str]:
    """environment with NAME's sign-in to GitHub: its own App's, gh's saved one if that is account's, or otherwise account's token in GH_TOKEN."""
    try:
        role = named_agent_github_app_role(name, paths.instructions_folder / NN_AGENTS_CONFIG_FILE_NAME, paths.github_app_folder)
    except NamedAgentGitHubAppError as error:
        print(f"{NAMED_AGENT_START_TOOL_NAME}: {error} This session uses {account}'s token.", file=sys.stderr)
        role = None
    bot_user_id = read_named_agent_github_app_identity(name, role, paths.github_app_state_folder) if role else None
    if role and bot_user_id is not None:
        return build_named_agent_github_app_environment(name, role, bot_user_id, sys.executable, environment, paths.github_app_state_folder)
    if role:
        print(f"{NAMED_AGENT_START_TOOL_NAME}: {name}'s App {role} has no recorded bot user, so this session uses {account}'s token", file=sys.stderr)
    github_environment = {key: value for key, value in environment.items() if key not in (*GITHUB_CREDENTIAL_VARIABLES, NAMED_AGENT_GITHUB_APP_VARIABLE)}
    if not is_gh_signed_in_as(account, github_environment, run):
        github_environment["GH_TOKEN"] = paths.github_token(account).read_text(encoding="utf-8").strip()
    return github_environment


def build_named_agent_first_prompt(
    name: str,
    account: str,
    paths: NamedAgentStartPaths,
    session: SessionPlan,
    environment: Mapping[str, str],
    run: Callable[..., subprocess.CompletedProcess],
    open_session_environment: Mapping[str, str] | None = None,
) -> str:
    """The session's first prompt (named_agent_session_handoff_note). For a new session it also writes the previous session's dialog and the start docs."""
    opening, provenance = read_named_agent_first_prompt_lines(name)
    at_the_start = read_at_the_start_part(paths.instructions(name))
    note_file = paths.session_handoff_note(name, session.previous_transcript.stem) if session.previous_transcript else None
    start_docs = ""
    if not session.is_resume and read_gets_start_docs(name, paths.instructions_folder / NN_AGENTS_CONFIG_FILE_NAME)[0]:
        start_docs = build_start_docs_section(name, paths.worktree(name), paths.start_docs(name), run, environment)
    try:
        return build_session_handoff_note_first_prompt(
            name,
            account,
            session=session,
            worktree=paths.worktree(name),
            note_file=note_file,
            dialog_file=paths.previous_dialog(name),
            config=paths.instructions_folder / NN_AGENTS_CONFIG_FILE_NAME,
            nn_gdocs=paths.nn_gdocs_program,
            environment=environment,
            opening=opening,
            at_the_start=at_the_start,
            instructions=paths.instructions(name),
            provenance=provenance,
            run=run,
            open_session_environment=open_session_environment,
            token_file=paths.github_token(account) if open_session_environment is not None else None,
            start_docs=start_docs,
        )
    except Exception as error:  # noqa: BLE001 - the agent must start all the same
        print(f"{NAMED_AGENT_START_TOOL_NAME}: first prompt not built: {type(error).__name__}: {error}", file=sys.stderr)
        return build_session_handoff_note_fallback_prompt(name, session, note_file, opening, at_the_start, paths.instructions(name), provenance)


def write_named_agent_first_prompt(
    name: str,
    account: str,
    paths: NamedAgentStartPaths,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    *,
    dry_run: bool = False,
    previous_transcript: Path | None = None,
) -> Path | None:
    """For --first_prompt_only: write the first prompt of a new session, the previous dialog and the start docs, and start nothing.

    Return the previous session's transcript: previous_transcript, or else the newest one in the worktree that isn't the running session's own.
    """
    check_named_agent_start_inputs(name, account, paths)
    read_named_agent_first_prompt_lines(name)
    check_named_agent_is_not_running(name, run)
    previous_transcript = previous_transcript or find_newest_session_transcript(
        paths.claude_projects_folder, paths.worktree(name), except_session_id=os.environ.get("CLAUDE_CODE_SESSION_ID")
    )
    if not dry_run:
        # The look-ups use account's sign-in, but the open session keeps its own, which on the Mac can be the user's.
        environment = build_named_agent_github_environment(name, account, paths, os.environ, run)
        session = SessionPlan("", previous_transcript=previous_transcript)
        prompt = build_named_agent_first_prompt(name, account, paths, session, environment, run, open_session_environment=os.environ)
        replace_private_file(paths.first_prompt(name), prompt)
    return previous_transcript


def exec_named_agent_claude(
    name: str,
    account: str,
    paths: NamedAgentStartPaths,
    environment: Mapping[str, str] = os.environ,
    execvpe: Callable[[str, Sequence[str], Mapping[str, str]], None] = os.execvpe,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    session: SessionPlan | None = None,
) -> None:
    """Inside the tmux session: set GH_TOKEN if gh isn't signed in as account, NN_AGENT_NAME, IS_DEMO, nn-gdocs on PATH and the default Drive folder, build the
    first prompt (named_agent_session_handoff_note), then become claude."""
    child_environment = build_named_agent_github_environment(name, account, paths, environment, run)
    child_environment["NN_AGENT_NAME"] = name  # most agents share one Google account, so tools record the agent from this
    child_environment["IS_DEMO"] = "1"  # skips Claude Code's first-run onboarding screens
    set_claude_temporary_folder(child_environment, paths.claude_temporary_folder(name))
    if paths.nn_gdocs_bin_folder.is_dir():  # so instructions can say plain `nn-gdocs`; the CLI lives in its own venv
        child_environment["PATH"] = os.pathsep.join([str(paths.nn_gdocs_bin_folder), *filter(None, [child_environment.get("PATH")])])
    folder_id = read_nn_agents_folder_id(paths)
    if folder_id:  # so a bare `nn-gdocs list-folder` works; without the config, the agent passes the folder ID itself
        child_environment["NN_GDOCS_DEFAULT_FOLDER"] = folder_id
    # Without a session, claude makes a new one with an ID of its own.
    first_prompt = build_named_agent_first_prompt(name, account, paths, session or SessionPlan(""), child_environment, run)
    system_prompt_addition = paths.standing_text(name)
    try:
        write_named_agent_standing_text(name, paths)
    except (OSError, ValueError) as error:  # start_named_agent has warned its caller
        print(f"{NAMED_AGENT_START_TOOL_NAME}: standing text not written: {type(error).__name__}: {error}", file=sys.stderr)
        system_prompt_addition = paths.instructions(name)
    command = build_named_agent_claude_command(name, system_prompt_addition, first_prompt, session)
    execvpe(command[0], command, child_environment)


def build_named_agent_start_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=NAMED_AGENT_START_TOOL_NAME,
        prog=NAMED_AGENT_START_COMMAND,
        description=(
            "Exit 0 if the named agent started (with --dry-run: if it would start), 1 if its tmux "
            "session is already running, 2 if it could not start it. Starts a named NN agent in "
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
    return parser


def build_named_agent_start_inside_tmux_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(tool_name=NAMED_AGENT_START_TOOL_NAME, prog=f"{NAMED_AGENT_START_COMMAND} {NAMED_AGENT_START_INSIDE_TMUX_FLAG}")
    parser.add_argument("name")
    parser.add_argument("account")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--session-id")
    which.add_argument("--resume")
    parser.add_argument("--was_parked", action="store_true")
    parser.add_argument("--crashed_transcript", type=Path)
    parser.add_argument("--previous_transcript", type=Path)
    return parser


def build_argparse_type(check: Callable[[str], str]) -> Callable[[str], str]:
    """Wrap a check raising ValueError so argparse reports its message as the usage error."""

    def checked(argument: str) -> str:
        try:
            return check(argument)
        except ValueError as error:
            raise argparse.ArgumentTypeError(str(error)) from error

    return checked


def main(
    arguments: Sequence[str],
    paths: NamedAgentStartPaths | None = None,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> int:
    paths = paths or NamedAgentStartPaths()
    if arguments and arguments[0] == NAMED_AGENT_START_INSIDE_TMUX_FLAG:
        inside = build_named_agent_start_inside_tmux_parser().parse_args(arguments[1:])
        session = SessionPlan(
            inside.resume or inside.session_id,
            is_resume=inside.resume is not None,
            crashed_transcript=inside.crashed_transcript,
            previous_transcript=inside.previous_transcript,
            was_parked=inside.was_parked,
        )
        exec_named_agent_claude(inside.name, inside.account, paths, session=session)
        return 0
    # argparse's own exits pass through: 0 with help on stdout, 2 with usage on stderr.
    args = build_named_agent_start_parser().parse_args(arguments)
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
        try:
            if args.first_prompt_only:
                previous = write_named_agent_first_prompt(
                    args.name, args.account, paths, run=run, dry_run=args.dry_run, previous_transcript=args.previous_transcript
                )
                gets_start_docs, start_docs_warning = read_gets_start_docs(args.name, paths.instructions_folder / NN_AGENTS_CONFIG_FILE_NAME)
                output.update(
                    output_state="first_prompt_written",
                    changed=True,
                    warnings=[start_docs_warning] if start_docs_warning else [],
                    first_prompt_file=str(paths.first_prompt(args.name)),
                    previous_transcript=str(previous) if previous else None,
                )
                if args.dry_run:
                    writes_dialog = previous is not None and would_write_previous_dialog(previous, paths.session_handoff_note(args.name, previous.stem))
                    files = [paths.first_prompt(args.name), *([paths.previous_dialog(args.name)] if writes_dialog else [])]
                    output["planned_actions"] = [f"write {file}" for file in files] + ([f"write {paths.start_docs(args.name)}/"] if gets_start_docs else [])
                return print_tool_output(NAMED_AGENT_START_TOOL_NAME, output, NAMED_AGENT_START_EXIT_CODES)
            result = start_named_agent(
                args.name,
                args.account,
                paths,
                run=run,
                dry_run=args.dry_run,
                fresh=args.fresh,
                previous_transcript=args.previous_transcript,
            )
        except NamedAgentAlreadyRunningError as error:
            output.update(output_state="already_running", reasons=[str(error)])
            return print_tool_output(NAMED_AGENT_START_TOOL_NAME, output, NAMED_AGENT_START_EXIT_CODES)
        except NamedAgentStartError as error:
            output.update(
                changed=error.presets_written
                or error.git_author_written
                or error.instructions_written
                or error.standing_text_written
                or error.worktree_refreshed,
                presets_written=error.presets_written,
                git_author_written=error.git_author_written,
                instructions_written=error.instructions_written,
                standing_text_written=error.standing_text_written,
                worktree_refreshed=error.worktree_refreshed,
                reasons=[str(error)],
            )
            return print_tool_output(NAMED_AGENT_START_TOOL_NAME, output, NAMED_AGENT_START_EXIT_CODES)
        # For an agent switched to its GitHub App, git_author_* means its gh shim and bot user (named_agent_github_app.py).
        output.update(
            output_state="started",
            changed=True,
            tmux_command=result.tmux_command,
            github_app_role=result.github_app_role,
            session_id=result.session.session_id,
            resumed=result.session.is_resume,
            warnings=result.warnings,
        )
        if not args.dry_run:
            output.update(
                presets_written=result.presets_written,
                git_author_written=result.git_author_written,
                instructions_written=result.instructions_written,
                standing_text_written=result.standing_text_written,
                worktree_refreshed=result.worktree_refreshed,
                watch=f"tmux attach -t {args.name} (detach Ctrl-b d), or open {args.name} in claude.ai Remote Control",
            )
        else:
            output.update(
                presets_written=False,
                presets_needed=result.presets_written,
                git_author_written=False,
                git_author_needed=result.git_author_written,
            )
            output["planned_actions"] = (
                (
                    [
                        f"write {args.name}'s gh shim and record {result.github_app_role}'s bot user"
                        if result.github_app_role
                        else f"set the git author of {paths.worktree(args.name)} to {args.account}"
                    ]
                    if result.git_author_written
                    else []
                )
                + [
                    f"export {args.name}'s instructions doc to {paths.instructions(args.name)}",
                    f"build {paths.standing_text(args.name)} from it",
                ]
                + ([f"write the folder-trust and onboarding presets into {paths.claude_json}"] if result.presets_written else [])
                + (
                    []
                    if result.session.is_resume and not result.session.was_parked
                    else [f"move {paths.worktree(args.name)} to origin/main if it is clean and all its commits were merged"]
                )
                + [f"end a park helper of {args.name} that still waits, if there is one"]
                + ([f"write {paths.start_docs(args.name)}/"] if result.gets_start_docs else [])
                + [
                    f"start tmux session {args.name} running claude in {paths.worktree(args.name)}"
                    + (
                        f", resuming {'parked' if result.session.was_parked else 'crashed'} session {result.session.session_id}"
                        if result.session.is_resume
                        else ""
                    )
                ]
                + (
                    [f"start a park helper, which parks {args.name} again once it has been quiet for at least {result.automatic_park_wait_s}s"]
                    if result.automatic_park_wait_s
                    else []
                )
            )
        return print_tool_output(NAMED_AGENT_START_TOOL_NAME, output, NAMED_AGENT_START_EXIT_CODES)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        hint = (
            "This was a dry run, so nothing was written or started"
            if args.dry_run
            else "No agent was started, and running this again is safe"
            if args.first_prompt_only
            else f"Before running this again, check whether the session started: tmux has-session -t ={args.name}"
        )
        reason = f"unexpected {type(error).__name__}: {error}. {hint}"
        changed_or_unknown = False if args.dry_run else None
        output.update(
            output_state="error",
            changed=changed_or_unknown,
            presets_written=changed_or_unknown,
            git_author_written=changed_or_unknown,
            reasons=[reason],
        )
        return print_tool_output(NAMED_AGENT_START_TOOL_NAME, output, NAMED_AGENT_START_EXIT_CODES)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
