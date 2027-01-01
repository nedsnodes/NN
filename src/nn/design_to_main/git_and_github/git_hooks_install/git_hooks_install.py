"""Install NN's Git hooks in a machine's ~/NN, or in another project's main checkout, for every worktree of it.

Usage: uv run python -m nn.design_to_main.git_and_github.git_hooks_install [--repo ~/NN] [--dry-run]

Run it once on each machine, after ~/NN has git_hook_check.py on main. It writes pre-commit, pre-merge-commit and
pre-push in the repo's shared .git/hooks. Each is a short script that runs the main checkout's git_hook_check.py, so
a git pull there updates the check and the hooks never need reinstalling. While that file is missing they do nothing.
A repo without that file is another project's, and needs a project_settings.json at the top of its main checkout. It gets only pre-push, which runs ~/NN's git_hook_check.py.
The project's first project_settings.json has to be on its main branch before the hook is installed, because the hook refuses pushes to that branch.
The project's manager pushes it there, only if the user has said that this branch may be pushed.
It never replaces a hook it didn't write. To uninstall, delete the three files.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.project_settings__common import PROJECT_SETTINGS_FILE_NAME
from nn.design_to_main.git_and_github.git_and_github_messages__common import fill_message
from nn.design_to_main.git_and_github.git_hooks_install.git_hook_check import REFUSED

TOOL_NAME = "git_hooks_install"
HOOK_NAMES = ("pre-commit", "pre-merge-commit", "pre-push")
PROJECT_HOOK_NAMES = ("pre-push",)
HOOK_MARKER = "Written by nn.design_to_main.git_and_github.git_hooks_install"
CHECK_PATH_IN_REPO = "src/nn/design_to_main/git_and_github/git_hooks_install/git_hook_check.py"


def hook_text(hook: str, *, in_project: bool) -> str:
    if in_project:
        find_check = f'check="$HOME/NN/{CHECK_PATH_IN_REPO}"'
    else:
        find_check = f"""common_dir=$(git rev-parse --path-format=absolute --git-common-dir) || exit 0
check="$(dirname "$common_dir")/{CHECK_PATH_IN_REPO}\""""
    return f"""#!/bin/sh
# {HOOK_MARKER}; run that again rather than edit this.
{find_check}
[ -f "$check" ] && command -v python3 >/dev/null || exit 0
python3 "$check" {hook} "$@"
[ $? -ne {REFUSED} ]
"""


def git(repo: Path, *arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *arguments], capture_output=True, text=True, check=False)


def install_git_hooks(repo: Path, *, dry_run: bool) -> dict:
    result: dict = {"output_state": "installed", "changed": False, "dry_run": dry_run, "written": [], "reasons": []}
    common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common.returncode != 0:
        return {**result, "output_state": "error", "reasons": [f"{repo} is not a Git checkout: {common.stderr.strip()}"]}
    hooks_path = git(repo, "config", "--get", "core.hooksPath").stdout.strip()
    if hooks_path:
        reason = fill_message("hooks_path_is_set", path=hooks_path)
        return {**result, "output_state": "blocked", "reasons": [reason]}
    common_dir = Path(common.stdout.strip())
    main_checkout, folder = common_dir.parent, common_dir / "hooks"
    in_project = not (main_checkout / CHECK_PATH_IN_REPO).is_file()
    if in_project and not (main_checkout / PROJECT_SETTINGS_FILE_NAME).is_file():
        reason = fill_message("no_project_settings_to_install_for", checkout=main_checkout)
        return {**result, "output_state": "blocked", "reasons": [reason]}
    texts = {folder / hook: hook_text(hook, in_project=in_project) for hook in (PROJECT_HOOK_NAMES if in_project else HOOK_NAMES)}
    current = {path: path.read_text(encoding="utf-8", errors="replace") if path.exists() else None for path in texts}
    foreign = [str(path) for path, text in current.items() if text is not None and HOOK_MARKER not in text]
    if foreign:
        reason = fill_message("other_hooks_in_the_way", files=", ".join(foreign))
        return {**result, "output_state": "blocked", "reasons": [reason]}
    for path, text in texts.items():
        if current[path] == text and os.access(path, os.X_OK):
            continue
        result["changed"] = True
        result["written"].append(str(path))
        if not dry_run:
            folder.mkdir(exist_ok=True)
            write_file_atomically(path, text, 0o755)
    return result


def run_git_hooks_install_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=TOOL_NAME,
        description="Install the Git hooks that enforce NN's branch rules. Exit 0 if they are installed, 1 if something is in the way, 2 if it could not tell.",
    )
    parser.add_argument("--repo", type=Path, default=Path.home() / "NN", help="the main checkout (default ~/NN)")
    parser.add_argument("--dry-run", action="store_true", help="say what would be written, and write nothing")
    args = parser.parse_args(argv)
    try:
        result = install_git_hooks(args.repo, dry_run=args.dry_run)
    except Exception as error:  # noqa: BLE001 - the tool's one catch-all (tool_writing__runbook §3)
        result = {"output_state": "error", "reasons": [repr(error)]}
    print(json.dumps(result))
    if result["reasons"]:
        sys.stderr.write(f"{TOOL_NAME}: {result['output_state']}: {'; '.join(result['reasons'])}\n")
    return {"installed": 0, "blocked": 1}.get(result["output_state"], 2)


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: run the package instead: uv run python -m nn.design_to_main.git_and_github.git_hooks_install\n")
    sys.exit(2)
