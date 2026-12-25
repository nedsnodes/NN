"""Install NN's Git hooks in a machine's ~/NN, for every worktree of it.

Usage: uv run python -m nn.design_to_main.git_and_github.git_hooks_install [--repo ~/NN] [--dry-run]

Run it once on each machine, after ~/NN has git_hook_check.py on main. It writes pre-commit, pre-merge-commit and
pre-push in the repo's shared .git/hooks. Each is a short script that runs the main checkout's git_hook_check.py, so
a git pull there updates the check and the hooks never need reinstalling. While that file is missing they do nothing.
It never replaces a hook it didn't write. To uninstall, delete the three files.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from nn.design_to_main.git_and_github.git_hooks_install.git_hook_check import REFUSED

TOOL_NAME = "git_hooks_install"
HOOK_NAMES = ("pre-commit", "pre-merge-commit", "pre-push")
HOOK_MARKER = "Written by nn.design_to_main.git_and_github.git_hooks_install"
CHECK_PATH_IN_REPO = "src/nn/design_to_main/git_and_github/git_hooks_install/git_hook_check.py"


def hook_text(hook: str) -> str:
    return f"""#!/bin/sh
# {HOOK_MARKER}; run that again rather than edit this.
common_dir=$(git rev-parse --path-format=absolute --git-common-dir) || exit 0
check="$(dirname "$common_dir")/{CHECK_PATH_IN_REPO}"
[ -f "$check" ] && command -v python3 >/dev/null || exit 0
python3 "$check" {hook} "$@"
[ $? -ne {REFUSED} ]
"""


def git(repo: Path, *arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *arguments], capture_output=True, text=True, check=False)


def write_executable_atomically(path: Path, text: str) -> None:
    with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=f".{path.name}.", delete=False, encoding="utf-8") as new_file:
        new_file.write(text)
    os.chmod(new_file.name, 0o755)
    os.replace(new_file.name, path)


def install_git_hooks(repo: Path, *, dry_run: bool) -> dict:
    result: dict = {"output_state": "installed", "changed": False, "dry_run": dry_run, "written": [], "reasons": []}
    common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common.returncode != 0:
        return {**result, "output_state": "error", "reasons": [f"{repo} is not a Git checkout: {common.stderr.strip()}"]}
    hooks_path = git(repo, "config", "--get", "core.hooksPath").stdout.strip()
    if hooks_path:
        reason = f"core.hooksPath is {hooks_path}, so git ignores .git/hooks. Find out who set it, and unset it before running this again."
        return {**result, "output_state": "blocked", "reasons": [reason]}
    folder = Path(common.stdout.strip()) / "hooks"
    texts = {folder / hook: hook_text(hook) for hook in HOOK_NAMES}
    current = {path: path.read_text(encoding="utf-8", errors="replace") if path.exists() else None for path in texts}
    foreign = [str(path) for path, text in current.items() if text is not None and HOOK_MARKER not in text]
    if foreign:
        reason = (
            f"another program's hooks are in the way, and nothing was written: {', '.join(foreign)}. Move them away if nothing needs them, then run this again."
        )
        return {**result, "output_state": "blocked", "reasons": [reason]}
    for path, text in texts.items():
        if current[path] == text and os.access(path, os.X_OK):
            continue
        result["changed"] = True
        result["written"].append(str(path))
        if not dry_run:
            folder.mkdir(exist_ok=True)
            write_executable_atomically(path, text)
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
