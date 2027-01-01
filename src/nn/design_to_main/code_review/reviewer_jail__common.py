"""The bwrap jail in which each AI reviewer of pull requests runs, so that it can read the pull request and nothing else that is private."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import CLAUDE_CACHE_TTL_VARIABLE
from nn.common.installation_settings__common import PRIVATE_PROJECTS_FOLDERS

# DNS on ned-box resolves through systemd-resolved's stub file under /run, which the reviewers' jail otherwise hides.
RESOLVER_FOLDER = Path("/run/systemd/resolve")
# Folders outside $HOME that can hold the user's files: temporary folders, /run, and mounted disks such as a backup of $HOME.
REVIEWER_JAIL_HIDDEN_FOLDERS = ("/tmp", "/var/tmp", "/run", "/mnt", "/media")
REVIEWER_JAIL_PATH = "/usr/local/bin:/usr/bin:/bin"
CLAUDE_PACK_OPTION = "--system-prompt-file"

Runner = Callable[..., subprocess.CompletedProcess]


def build_reviewer_jail(review_dir: Path, start_dir: Path, mounts: list[str], variables: dict[str, str]) -> list[str]:
    """The bwrap command, up to the reviewer's own, that keeps the machine from a reviewer: it can read the system and
    review_dir, and besides them only what mounts (bwrap arguments) adds. variables join PATH and HOME in its environment."""
    home = str(Path.home())
    jail = ["bwrap", "--ro-bind", "/", "/"]
    private = [str(folder) for folder in PRIVATE_PROJECTS_FOLDERS if folder.is_dir()]  # bwrap can't hide what isn't there
    for folder in (*REVIEWER_JAIL_HIDDEN_FOLDERS, *private, home):
        jail += ["--tmpfs", folder]
    jail += ["--dev", "/dev", "--proc", "/proc"]
    if RESOLVER_FOLDER.is_dir():
        jail += ["--ro-bind", str(RESOLVER_FOLDER), str(RESOLVER_FOLDER)]
    jail += ["--ro-bind", str(review_dir), str(review_dir), *mounts, "--chdir", str(start_dir), "--clearenv"]
    for name, value in {"PATH": REVIEWER_JAIL_PATH, "HOME": home, **variables}.items():
        jail += ["--setenv", name, value]
    # Its own process list hides the machine's other processes. It also makes a timeout work: --new-session puts the reviewer
    # outside the group run_reviewer kills, and the reviewer dies with bwrap only when bwrap owns the process list.
    return [*jail, "--unshare-pid", "--die-with-parent", "--new-session"]


def list_claude_sign_in_mounts() -> list[str]:
    """claude's own folder, without the subfolders, such as projects, which hold what earlier runs left. claude renews its sign-in there by putting
    a new file in place of the old one, under a lock in the same folder, so runs at the same time must share the folder itself and may write to it."""
    folder = Path.home() / ".claude"
    # A lock's name starts with a dot.
    hidden = [path for path in sorted(folder.iterdir()) if path.is_dir() and not path.is_symlink() and not path.name.startswith(".")]
    return ["--bind", str(folder), str(folder), *(arg for path in hidden for arg in ("--tmpfs", str(path)))]


def jail_claude(runner: Runner) -> Runner:
    """A runner for run_mini_agent_job that starts its claude in the jail, where it can read cwd, its pack and its sign-in."""

    def run(command: list[str], *, cwd: str, env: dict[str, str], **options) -> subprocess.CompletedProcess:
        claude = shutil.which(command[0], path=env.get("PATH"))
        if not claude:
            raise FileNotFoundError(f"{command[0]} isn't on PATH")
        pack_file = command[command.index(CLAUDE_PACK_OPTION) + 1]
        mounts = [*list_claude_sign_in_mounts(), *(arg for path in (claude, pack_file) for arg in ("--ro-bind", path, path))]
        variables = {name: env[name] for name in (CLAUDE_CACHE_TTL_VARIABLE,) if name in env}
        jail = build_reviewer_jail(Path(cwd), Path(cwd), mounts, variables)
        # bwrap gets none of the caller's variables, because its own environment can be read in the jail, at /proc/1/environ.
        return runner([*jail, claude, *command[1:]], cwd=cwd, env={"PATH": REVIEWER_JAIL_PATH}, **options)

    return run
