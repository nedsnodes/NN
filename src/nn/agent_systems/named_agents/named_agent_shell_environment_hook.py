"""Claude Code SessionStart hook: give the shell commands of a session two variables that tmux sessions on ned-box lack.

- XDG_RUNTIME_DIR, /run/user/UID if that folder exists: systemctl --user needs it.
- TMPDIR, the session's CLAUDE_CODE_TMPDIR if that folder exists: mktemp, Python and scripts then write there, not in /tmp.

A variable that is already set stays as it is, so on the Mac, which sets TMPDIR itself, nothing changes. The hook appends export
lines to the file that Claude Code names in CLAUDE_ENV_FILE and runs before each shell command. claude itself doesn't get the
variables: with XDG_RUNTIME_DIR it would move the sockets that other agents' messages come through.

.claude/settings.json runs it; it isn't a command for agents.
"""

from __future__ import annotations

import os
import shlex
from collections.abc import Mapping
from pathlib import Path

RUNTIME_FOLDERS = Path("/run/user")


def build_shell_environment_lines(environment: Mapping[str, str], runtime_folder: Path) -> str:
    folders = {"XDG_RUNTIME_DIR": str(runtime_folder), "TMPDIR": environment.get("CLAUDE_CODE_TMPDIR", "")}
    missing = {name: folder for name, folder in folders.items() if not environment.get(name) and folder and Path(folder).is_dir()}
    return "".join(f"export {name}={shlex.quote(folder)}\n" for name, folder in missing.items())


def run_shell_environment_hook(environment: Mapping[str, str], runtime_folder: Path) -> None:
    if environment.get("CLAUDE_ENV_FILE"):
        with Path(environment["CLAUDE_ENV_FILE"]).open("a", encoding="utf-8") as env_file:
            env_file.write(build_shell_environment_lines(environment, runtime_folder))


if __name__ == "__main__":
    run_shell_environment_hook(os.environ, RUNTIME_FOLDERS / str(os.getuid()))
