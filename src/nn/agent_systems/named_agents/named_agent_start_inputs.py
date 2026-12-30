"""What named_agent_start and the programs around it share: where each input is, the checks before a launch, and how a launch fails.

It is a helper of named_agent_start, not a command.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field, fields
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_context_handoff_hook import find_session_handoff_note, find_session_record
from nn.agent_systems.named_agents.named_agent_github_app import NAMED_AGENT_GITHUB_APP_STATE_FOLDER
from nn.agent_systems.named_agents.named_agent_start_context import Runner
from nn.common.nn_agents_config__common import NN_AGENTS_CONFIG_FILE_NAME, NnAgentsConfigError, read_nn_agents_config
from nn.common.prompt_file__common import PromptFileError, read_prompt_file
from nn.identity_and_security.github_token_mint.github_token_mint import GITHUB_APP_FOLDER

NAMED_AGENT_START_TOOL_NAME = "named_agent_start"
NAMED_AGENT_START_MODULE = "nn.agent_systems.named_agents.named_agent_start"
NAMED_AGENT_START_COMMAND = f"uv run --project ~/NN python -m {NAMED_AGENT_START_MODULE}"
# The first prompt's opening line and its last line, which says the launch wrote it; masters in NN Agent Instructions.
NAMED_AGENT_FIRST_PROMPT_OPENING_FILE = Path(__file__).with_name("named_agent_start_opening__prompt.md")
NAMED_AGENT_FIRST_PROMPT_PROVENANCE_FILE = Path(__file__).with_name("named_agent_start_provenance__prompt.md")
# Names and accounts become file names and a tmux target, where ":" and "." mean window and pane.
NAMED_AGENT_START_ARGUMENT_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")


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
    reader_report_settings: Path = field(default_factory=lambda: Path.home() / ".config" / "nn-agents" / "reader_report_trial.json")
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

    def last_agent_messages(self, name: str) -> Path:
        return self.state_folder / name / "last_agent_messages.md"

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

    @property
    def nn_agents_config(self) -> Path:
        return self.instructions_folder / NN_AGENTS_CONFIG_FILE_NAME


@dataclass(kw_only=True)
class NamedAgentStartChanges:
    """What a start wrote or, with dry_run, would write. The JSON output has these fields, in this order."""

    presets_written: bool = False
    git_author_written: bool = False  # for an agent switched to its GitHub App: its gh shim and bot user (named_agent_github_app.py)
    instructions_written: bool = False
    standing_text_written: bool = False
    worktree_refreshed: bool = False

    def changes(self) -> dict[str, bool]:
        return {change.name: getattr(self, change.name) for change in fields(NamedAgentStartChanges)}


class NamedAgentStartError(Exception):
    """A launch input is missing or unusable, or tmux failed; the message says which and what to do."""

    def __init__(self, message: str, made: NamedAgentStartChanges | None = None) -> None:
        super().__init__(message)
        self.changes = (made or NamedAgentStartChanges()).changes()


class NamedAgentAlreadyRunningError(NamedAgentStartError):
    """NAME's tmux session is already running, so the launch was refused on purpose."""


def check_named_agent_start_argument(argument: str) -> str:
    """Return argument if it is a plain word fit for a file name and a tmux target; raise ValueError if not."""
    if not NAMED_AGENT_START_ARGUMENT_PATTERN.fullmatch(argument):
        raise ValueError(f"{argument!r} isn't a valid NAME or GITHUB_ACCOUNT: use letters, digits, '-' and '_', starting with a letter or digit.")
    return argument


def build_argparse_type(check: Callable[[str], str]) -> Callable[[str], str]:
    """Wrap a check raising ValueError so argparse reports its message as the usage error."""

    def checked(argument: str) -> str:
        try:
            return check(argument)
        except ValueError as error:
            raise argparse.ArgumentTypeError(str(error)) from error

    return checked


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


def read_named_agent_first_prompt_lines(name: str) -> tuple[str, str]:
    """(opening, provenance) of the first prompt, from their prompt files; NamedAgentStartError if either is unusable."""
    try:
        return read_prompt_file(NAMED_AGENT_FIRST_PROMPT_OPENING_FILE, name=name), read_prompt_file(NAMED_AGENT_FIRST_PROMPT_PROVENANCE_FILE)
    except PromptFileError as error:
        raise NamedAgentStartError(str(error)) from error


def check_named_agent_is_not_running(name: str, run: Runner) -> None:
    # "=NAME" asks tmux for an exact match, so "nn" doesn't match a session "nn-leader".
    try:
        has_session = run(["tmux", "has-session", "-t", f"={name}"], capture_output=True)
    except FileNotFoundError as error:
        raise NamedAgentStartError("tmux is not on PATH, so nothing was written or started. Install it (brew install tmux) and run this again.") from error
    if has_session.returncode == 0:
        raise NamedAgentAlreadyRunningError(
            f"{name} is already running, so nothing was started. To reach it, use SendMessage. (A person can attach: tmux attach -t {name}.)"
        )


def check_named_agent_can_start(name: str, account: str, paths: NamedAgentStartPaths, run: Runner) -> None:
    check_named_agent_start_inputs(name, account, paths)
    read_named_agent_first_prompt_lines(name)  # a broken prompt file stops the launch here, before anything is written
    check_named_agent_is_not_running(name, run)


def print_named_agent_start_note(note: str) -> None:
    print(f"{NAMED_AGENT_START_TOOL_NAME}: {note}", file=sys.stderr)


def read_is_agent_in_config_list(name: str, config: Path, key: str, nobody: str) -> tuple[bool, str]:
    """(whether key in the config is "all" or a list with NAME, a warning that begins with nobody if the config is wrong, so that no agent counts)."""
    if not config.exists():
        return False, ""
    try:
        agents = read_nn_agents_config(config).get(key, [])
    except NnAgentsConfigError as error:
        return False, f"{nobody} until this is corrected: {error}"
    if agents == "all":
        return True, ""
    if isinstance(agents, list) and all(isinstance(agent, str) for agent in agents):
        return name in agents, ""
    return False, f'{nobody}, because {key} in {config} is {agents!r}. Make it "all" or a list of agents\' names'


def read_is_trial_on(config: Path, key: str, trial: str) -> tuple[bool, str]:
    """(whether key in the config is true, a warning that begins with trial if it counts as false because the config is wrong)."""
    if not config.exists():
        return False, ""
    try:
        is_on = read_nn_agents_config(config).get(key, False)
    except NnAgentsConfigError as error:
        return False, f"{trial} is off until this is corrected: {error}"
    if isinstance(is_on, bool):
        return is_on, ""
    return False, f"{trial} is off, because {key} in {config} is {is_on!r}. Make it true or false"


if __name__ == "__main__":
    print_named_agent_start_note(f"this module is a helper; run the tool instead: {NAMED_AGENT_START_COMMAND} NAME GITHUB_ACCOUNT")
    sys.exit(2)
