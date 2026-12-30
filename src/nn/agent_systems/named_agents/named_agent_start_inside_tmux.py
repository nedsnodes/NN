"""What named_agent_start does inside NAME's new tmux session: set the environment, build the first prompt, and become claude.

It is a helper of named_agent_start, not a command: tmux runs named_agent_start with --inside-tmux.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_context_handoff_hook import is_coder
from nn.agent_systems.named_agents.named_agent_github_app import (
    NAMED_AGENT_GITHUB_APP_VARIABLE,
    NamedAgentGitHubAppError,
    build_named_agent_github_app_environment,
    named_agent_github_app_role,
    read_named_agent_github_app_identity,
)
from nn.agent_systems.named_agents.named_agent_session_handoff_note import (
    build_session_handoff_note_fallback_prompt,
    build_session_handoff_note_first_prompt,
)
from nn.agent_systems.named_agents.named_agent_session_record import SessionPlan
from nn.agent_systems.named_agents.named_agent_standing_text import read_at_the_start_part, write_standing_text
from nn.agent_systems.named_agents.named_agent_standing_text_trials__common import find_trial_texts
from nn.agent_systems.named_agents.named_agent_start_context import Runner
from nn.agent_systems.named_agents.named_agent_start_docs import build_start_docs_section, read_gets_start_docs
from nn.agent_systems.named_agents.named_agent_start_inputs import (
    NAMED_AGENT_START_COMMAND,
    NAMED_AGENT_START_TOOL_NAME,
    NamedAgentStartPaths,
    print_named_agent_start_note,
    read_is_agent_in_config_list,
    read_named_agent_first_prompt_lines,
)
from nn.agent_systems.named_agents.waiting_messages__common import NN_LEADER
from nn.common.command_frame__common import ToolArgumentParser
from nn.common.nn_agents_config__common import NnAgentsConfigError, read_nn_agents_config
from nn.identity_and_security.github_tokens__common import GITHUB_CREDENTIAL_VARIABLES

NAMED_AGENT_START_INSIDE_TMUX_FLAG = "--inside-tmux"
GH_CONFIG_TIMEOUT_S = 10
# With CLAUDE_AUTOCOMPACT_PCT_OVERRIDE=80 in ~/.claude/settings.json, Claude Code compacts at 80% of what is left of this after 20,000: 650,000 tokens.
AUTOCOMPACT_WINDOW_TOKENS = 832_500
CLAUDE_AI_PLUGINS_AGENTS_KEY = "claude_ai_plugins_agents"
CLAUDE_AI_ARTIFACTS_AGENTS_KEY = "claude_ai_artifacts_agents"
# What the user's claude.ai account syncs to Claude Code. NN's own skills load all the same.
CLAUDE_AI_PLUGINS_OFF_SETTINGS = {"syncClaudeAiPlugins": False, "syncClaudeAiSkills": False}
# Tools, skills and kinds of subagent of Claude Code that no agent but nn-leader uses.
# disableClaudeAiConnectors turns off the claude.ai connectors, such as Gmail.
UNUSED_CLAUDE_TOOLS_OFF_SETTINGS = {
    "disableClaudeAiConnectors": True,
    "disableWorkflows": True,
    "disableBundledSkills": True,
    "permissions": {"deny": ["ReportFindings", "ScheduleWakeup", "Agent(Plan)", "Agent(statusline-setup)"]},
}
CLAUDE_AI_ARTIFACTS_OFF_SETTINGS = {"disableArtifact": True}
# Else Claude Code compacts a session with more than 200,000 tokens that has been idle for almost an hour.
IDLE_COMPACTION_OFF_SETTINGS = {"idleCompaction": False}
# Else most thinking blocks in the transcript are empty, and nobody can see later why an agent did something.
THINKING_SUMMARIES_ON_SETTINGS = {"showThinkingSummaries": True}


def read_inside_tmux_arguments(arguments: Sequence[str]) -> tuple[str, str, SessionPlan]:
    """NAME, GITHUB_ACCOUNT and the session that SessionPlan.launch_arguments wrote on the command line."""
    parser = ToolArgumentParser(tool_name=NAMED_AGENT_START_TOOL_NAME, prog=f"{NAMED_AGENT_START_COMMAND} {NAMED_AGENT_START_INSIDE_TMUX_FLAG}")
    parser.add_argument("name")
    parser.add_argument("account")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--session-id")
    which.add_argument("--resume")
    parser.add_argument("--was_parked", action="store_true")
    parser.add_argument("--without_prompt", action="store_true")
    parser.add_argument("--crashed_transcript", type=Path)
    parser.add_argument("--previous_transcript", type=Path)
    args = parser.parse_args(arguments)
    session = SessionPlan(
        args.resume or args.session_id,
        is_resume=args.resume is not None,
        crashed_transcript=args.crashed_transcript,
        previous_transcript=args.previous_transcript,
        was_parked=args.was_parked,
        is_without_prompt=args.without_prompt,
    )
    return args.name, args.account, session


def exec_named_agent_claude(
    name: str,
    account: str,
    paths: NamedAgentStartPaths,
    environment: Mapping[str, str] = os.environ,
    execvpe: Callable[[str, Sequence[str], Mapping[str, str]], None] = os.execvpe,
    run: Runner = subprocess.run,
    session: SessionPlan | None = None,
) -> None:
    """Inside the tmux session: set GH_TOKEN if gh isn't signed in as account, NN_AGENT_NAME, NN_GDOCS_ACCOUNT, AGENT_STATE, IS_DEMO, nn-gdocs on PATH and the
    default Drive folder, build the first prompt (named_agent_session_handoff_note), then become claude."""
    child_environment = build_named_agent_github_environment(name, account, paths, environment, run)
    child_environment["NN_AGENT_NAME"] = name  # most agents share one Google account, so tools record the agent from this
    child_environment["NN_GDOCS_ACCOUNT"] = "claude"  # this and AGENT_STATE make the commands that agents type shorter
    child_environment["AGENT_STATE"] = str((paths.state_folder / name).absolute())
    child_environment["IS_DEMO"] = "1"  # skips Claude Code's first-run onboarding screens
    set_claude_temporary_folder(child_environment, paths.claude_temporary_folder(name))
    if paths.nn_gdocs_bin_folder.is_dir():  # so instructions can say plain `nn-gdocs`; the CLI lives in its own venv
        child_environment["PATH"] = os.pathsep.join([str(paths.nn_gdocs_bin_folder), *filter(None, [child_environment.get("PATH")])])
    folder_id = read_nn_agents_folder_id(paths)
    if folder_id:  # so a bare `nn-gdocs list-folder` works; without the config, the agent passes the folder ID itself
        child_environment["NN_GDOCS_DEFAULT_FOLDER"] = folder_id
    if session and session.is_without_prompt:
        first_prompt = None
    else:  # without a session, claude makes a new one with an ID of its own
        first_prompt = build_named_agent_first_prompt(name, account, paths, session or SessionPlan(""), child_environment, run)
    system_prompt_addition = paths.standing_text(name)
    try:
        write_named_agent_standing_text(name, paths, session.session_id if session else "")
    except (OSError, ValueError) as error:  # start_named_agent has warned its caller
        print_named_agent_start_note(f"standing text not written: {type(error).__name__}: {error}")
        system_prompt_addition = paths.instructions(name)
    settings, _ = build_named_agent_claude_settings(name, paths.nn_agents_config)  # start_named_agent has warned its caller
    command = build_named_agent_claude_command(name, system_prompt_addition, first_prompt, session, settings)
    execvpe(command[0], command, child_environment)


def build_named_agent_github_environment(name: str, account: str, paths: NamedAgentStartPaths, environment: Mapping[str, str], run: Runner) -> dict[str, str]:
    """environment with NAME's sign-in to GitHub: its own App's, gh's saved one if that is account's, or otherwise account's token in GH_TOKEN."""
    try:
        role = named_agent_github_app_role(name, paths.nn_agents_config, paths.github_app_folder)
    except NamedAgentGitHubAppError as error:
        print_named_agent_start_note(f"{error} This session uses {account}'s token.")
        role = None
    bot_user_id = read_named_agent_github_app_identity(name, role, paths.github_app_state_folder) if role else None
    if role and bot_user_id is not None:
        return build_named_agent_github_app_environment(name, role, bot_user_id, sys.executable, environment, paths.github_app_state_folder)
    if role:
        print_named_agent_start_note(f"{name}'s App {role} has no recorded bot user, so this session uses {account}'s token")
    github_environment = {key: value for key, value in environment.items() if key not in (*GITHUB_CREDENTIAL_VARIABLES, NAMED_AGENT_GITHUB_APP_VARIABLE)}
    if not is_gh_signed_in_as(account, github_environment, run):
        github_environment["GH_TOKEN"] = paths.github_token(account).read_text(encoding="utf-8").strip()
    return github_environment


def is_gh_signed_in_as(account: str, environment: Mapping[str, str], run: Runner) -> bool:
    """Whether account is the active one in gh's saved sign-in; False if gh can't tell. environment must hold no GitHub token."""
    try:
        done = run(["gh", "config", "get", "--host", "github.com", "user"], capture_output=True, text=True, timeout=GH_CONFIG_TIMEOUT_S, env=environment)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0 and done.stdout.strip() == account


def set_claude_temporary_folder(environment: dict[str, str], folder: Path) -> None:
    """Point CLAUDE_CODE_TMPDIR at folder, making it if needed; if that fails, remove the variable, so claude uses /tmp."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)  # claude puts its messaging socket here
    except OSError as error:
        print_named_agent_start_note(f"can't use {folder} ({error}), so this session's temporary files go to /tmp")
        environment.pop("CLAUDE_CODE_TMPDIR", None)
        return
    environment["CLAUDE_CODE_TMPDIR"] = str(folder)


def read_nn_agents_folder_id(paths: NamedAgentStartPaths) -> str | None:
    """The NN Drive folder ID from ~/.config/nn-agents/nn-agents.json; None, with one line on stderr unless the file is just missing, otherwise."""
    config = paths.nn_agents_config
    if not config.exists():
        return None
    try:
        folder_id = read_nn_agents_config(config).get("folder_id")
    except NnAgentsConfigError as error:
        folder_id = error
    if isinstance(folder_id, str) and folder_id:
        return folder_id
    print_named_agent_start_note(f"{config} has no usable folder_id ({folder_id!r}); NN_GDOCS_DEFAULT_FOLDER not set")
    return None


def build_named_agent_first_prompt(
    name: str,
    account: str,
    paths: NamedAgentStartPaths,
    session: SessionPlan,
    environment: Mapping[str, str],
    run: Runner,
    open_session_environment: Mapping[str, str] | None = None,
) -> str:
    """The session's first prompt (named_agent_session_handoff_note). For a new session it also writes the files that the prompt names."""
    opening, provenance = read_named_agent_first_prompt_lines(name)
    at_the_start = read_at_the_start_part(paths.instructions(name))
    note_file = paths.session_handoff_note(name, session.previous_transcript.stem) if session.previous_transcript else None
    start_docs = ""
    if not session.is_resume and read_gets_start_docs(name, paths.nn_agents_config)[0]:
        start_docs = build_start_docs_section(name, paths.worktree(name), paths.start_docs(name), run, environment)
    try:
        return build_session_handoff_note_first_prompt(
            name,
            account,
            paths,
            session,
            environment,
            run,
            note_file=note_file,
            opening=opening,
            at_the_start=at_the_start,
            provenance=provenance,
            start_docs=start_docs,
            open_session_environment=open_session_environment,
        )
    except Exception as error:  # noqa: BLE001 - the agent must start all the same
        print_named_agent_start_note(f"first prompt not built: {type(error).__name__}: {error}")
        return build_session_handoff_note_fallback_prompt(name, session, note_file, opening, at_the_start, paths.instructions(name), provenance)


def write_named_agent_standing_text(name: str, paths: NamedAgentStartPaths, session_id: str) -> bool:
    trial_texts = find_trial_texts(name, session_id, paths)
    return write_standing_text(name, paths.instructions(name), paths.shared_texts, paths.standing_text(name), trial_texts)


def build_named_agent_claude_settings(name: str, config: Path) -> tuple[dict[str, object], list[str]]:
    """(the settings of NAME's sessions, a warning for each key of the config that is wrong, so that it counts for no agent).

    The settings turn off idle compaction and what NAME doesn't use, and have summaries of the thinking written to the transcript.
    """
    keeps_plugins, plugins_warning = read_is_agent_in_config_list(
        name, config, CLAUDE_AI_PLUGINS_AGENTS_KEY, "no agent loads the plugins and skills of the user's claude.ai account"
    )
    keeps_artifacts, artifacts_warning = read_is_agent_in_config_list(
        name, config, CLAUDE_AI_ARTIFACTS_AGENTS_KEY, "no agent but nn-leader keeps the tools for claude.ai artifacts"
    )
    settings: dict[str, object] = {**IDLE_COMPACTION_OFF_SETTINGS, **THINKING_SUMMARIES_ON_SETTINGS}
    if not keeps_plugins:
        settings |= CLAUDE_AI_PLUGINS_OFF_SETTINGS
    if name != NN_LEADER:
        settings |= UNUSED_CLAUDE_TOOLS_OFF_SETTINGS
        if not keeps_artifacts:
            settings |= CLAUDE_AI_ARTIFACTS_OFF_SETTINGS
    return settings, [warning for warning in (plugins_warning, artifacts_warning) if warning]


def build_named_agent_claude_command(
    name: str,
    system_prompt_addition: Path,
    first_prompt: str | None,
    session: SessionPlan | None = None,
    settings: Mapping[str, object] | None = None,
) -> list[str]:
    return [
        "claude",
        f"--remote-control={name}",
        f"--name={name}",
        f"--remote-control-session-name-prefix={name}",
        "--append-system-prompt-file",
        str(system_prompt_addition),
        f"--autocompact={AUTOCOMPACT_WINDOW_TOKENS}",
        *(["--settings", json.dumps(settings)] if settings else []),
        *(["--effort=high"] if is_coder(name) or name == NN_LEADER else []),
        *(session.claude_arguments(will_be_reopened=is_coder(name)) if session else []),
        *([] if first_prompt is None else [first_prompt]),
    ]


if __name__ == "__main__":
    print_named_agent_start_note(f"this module is a helper; run the tool instead: {NAMED_AGENT_START_COMMAND} NAME GITHUB_ACCOUNT")
    sys.exit(2)
