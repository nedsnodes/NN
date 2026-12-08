"""Start a named NN agent in Claude Code with no typing.

Usage (from any folder):
    uv run --project ~/NN python -m nn.named_agents.named_agent_start NAME GITHUB_ACCOUNT

It checks that the agent's worktree (~/NN-worktrees/NAME), its instructions
(~/.config/nn-agents/NAME__instructions.md) and the account's GitHub token
(~/.config/nedsnodes/GITHUB_ACCOUNT.token) exist, pre-answers Claude Code's
start-up screens in ~/.claude.json, and starts a detached tmux session named
NAME in the worktree. Inside it, this module runs again with --inside-tmux: it
reads the token into GH_TOKEN, sets IS_DEMO=1, and replaces itself with

    claude --remote-control=NAME --name=NAME --remote-control-session-name-prefix=NAME
           --append-system-prompt-file INSTRUCTIONS "FIRST PROMPT"

The first prompt is claude's positional argument, so the agent starts work at
once. The token is read only inside the tmux session, so it never appears on a
command line or in tmux's environment. The inner run uses the same Python as
the outer one (the ~/NN checkout's), never the worktree's code, which may be
on a branch without this module.

Watch the agent: tmux attach -t NAME (detach: Ctrl-b d), or open NAME in
claude.ai Remote Control.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from nn.named_agents.claude_json_folder_trust_and_onboarding_presets_write import (
    ClaudeJsonNotAJsonObjectError,
    write_claude_json_folder_trust_and_onboarding_presets,
)

NAMED_AGENT_START_MODULE = "nn.named_agents.named_agent_start"
NAMED_AGENT_START_INSIDE_TMUX_FLAG = "--inside-tmux"
NAMED_AGENT_START_USAGE = (
    "usage: uv run --project ~/NN python -m nn.named_agents.named_agent_start NAME GITHUB_ACCOUNT"
)
NAMED_AGENT_FIRST_PROMPT_TEMPLATE = (
    "Start up as {name}.\n"
    "\n"
    "The text above this line came from named_agent_start's launch command; Ned did not type it."
)
# Names and accounts become file names and a tmux target, where ":" and "." mean window and pane.
NAMED_AGENT_START_ARGUMENT_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
TMUX_WINDOW_WIDTH = "200"
TMUX_WINDOW_HEIGHT = "50"


@dataclass(frozen=True)
class NamedAgentStartPaths:
    """Where named_agent_start looks for each input; tests point these at a temporary folder."""

    worktrees_folder: Path = field(default_factory=lambda: Path.home() / "NN-worktrees")
    instructions_folder: Path = field(default_factory=lambda: Path.home() / ".config" / "nn-agents")
    github_token_folder: Path = field(default_factory=lambda: Path.home() / ".config" / "nedsnodes")
    claude_json: Path = field(default_factory=lambda: Path.home() / ".claude.json")

    def worktree(self, name: str) -> Path:
        return self.worktrees_folder / name

    def instructions(self, name: str) -> Path:
        return self.instructions_folder / f"{name}__instructions.md"

    def github_token(self, account: str) -> Path:
        return self.github_token_folder / f"{account}.token"


class NamedAgentStartError(Exception):
    """A launch input is missing or already in use; the message says which and what to do."""


def build_named_agent_first_prompt(name: str) -> str:
    return NAMED_AGENT_FIRST_PROMPT_TEMPLATE.format(name=name)


def build_named_agent_claude_command(name: str, instructions: Path) -> list[str]:
    return [
        "claude",
        f"--remote-control={name}",
        f"--name={name}",
        f"--remote-control-session-name-prefix={name}",
        "--append-system-prompt-file",
        str(instructions),
        build_named_agent_first_prompt(name),
    ]


def check_named_agent_start_inputs(name: str, account: str, paths: NamedAgentStartPaths) -> None:
    for argument in (name, account):
        if not NAMED_AGENT_START_ARGUMENT_PATTERN.fullmatch(argument):
            raise NamedAgentStartError(
                f"{argument!r} isn't a valid NAME or GITHUB_ACCOUNT: use letters, digits, '-' and '_', "
                f"starting with a letter or digit.\n{NAMED_AGENT_START_USAGE}"
            )
    if not paths.worktree(name).is_dir():
        raise NamedAgentStartError(
            f"no worktree {paths.worktree(name)}: create it first (NN Named Agents Lifecycle)."
        )
    for label, path in (("instructions", paths.instructions(name)), ("token", paths.github_token(account))):
        if not path.is_file() or not path.read_text(encoding="utf-8").strip():
            raise NamedAgentStartError(f"no {label} file {path}, or it is blank.")


def start_named_agent(
    name: str,
    account: str,
    paths: NamedAgentStartPaths,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    python: str = sys.executable,
) -> None:
    """Check the inputs, write the Claude Code presets, and start NAME's tmux session."""
    check_named_agent_start_inputs(name, account, paths)
    # "=NAME" asks tmux for an exact match, so "nn" doesn't match a session "nn-leader".
    if run(["tmux", "has-session", "-t", f"={name}"], capture_output=True).returncode == 0:
        raise NamedAgentStartError(f"tmux session {name} is already running: tmux attach -t {name}")
    try:
        write_claude_json_folder_trust_and_onboarding_presets(paths.claude_json, paths.worktree(name))
    except ClaudeJsonNotAJsonObjectError as error:
        raise NamedAgentStartError(
            f"{error}. It holds the Claude Code login, so it was left unchanged and no agent "
            "was started. Ask Ned to restore it from the newest good copy in ~/.claude/backups/."
        ) from error
    except OSError as error:
        raise NamedAgentStartError(
            f"could not write {paths.claude_json} ({error}); it was left unchanged and no agent "
            "was started. Make the file and its folder writable, or free disk space."
        ) from error
    started = run(
        [
            "tmux", "new-session", "-d", "-s", name, "-c", str(paths.worktree(name)),
            "-x", TMUX_WINDOW_WIDTH, "-y", TMUX_WINDOW_HEIGHT,
            python, "-m", NAMED_AGENT_START_MODULE, NAMED_AGENT_START_INSIDE_TMUX_FLAG, name, account,
        ],
        capture_output=True,
        text=True,
    )
    if started.returncode != 0:
        raise NamedAgentStartError(f"tmux could not start session {name}: {started.stderr.strip()}")


def exec_named_agent_claude(
    name: str,
    account: str,
    paths: NamedAgentStartPaths,
    environment: Mapping[str, str] = os.environ,
    execvpe: Callable[[str, Sequence[str], Mapping[str, str]], None] = os.execvpe,
) -> None:
    """Inside the tmux session: set GH_TOKEN and IS_DEMO, then become claude."""
    child_environment = dict(environment)
    child_environment["GH_TOKEN"] = paths.github_token(account).read_text(encoding="utf-8").strip()
    child_environment["IS_DEMO"] = "1"  # skips Claude Code's first-run onboarding screens
    command = build_named_agent_claude_command(name, paths.instructions(name))
    execvpe(command[0], command, child_environment)


def main(arguments: Sequence[str], paths: NamedAgentStartPaths | None = None) -> int:
    paths = paths or NamedAgentStartPaths()
    if len(arguments) == 3 and arguments[0] == NAMED_AGENT_START_INSIDE_TMUX_FLAG:
        exec_named_agent_claude(arguments[1], arguments[2], paths)
        return 0
    if len(arguments) != 2:
        print(NAMED_AGENT_START_USAGE, file=sys.stderr)
        return 2
    name, account = arguments
    try:
        start_named_agent(name, account, paths)
    except NamedAgentStartError as error:
        print(f"named_agent_start: {error}", file=sys.stderr)
        return 1
    print(f"started {name} in tmux. Watch: tmux attach -t {name} (detach Ctrl-b d), "
          f"or open {name} in claude.ai Remote Control.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
