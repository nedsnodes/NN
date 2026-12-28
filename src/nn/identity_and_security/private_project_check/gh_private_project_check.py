#!/usr/bin/env python3
"""gh, but a call that would publish text of one of the user's private projects is refused.

Installed as ~/.local/bin/gh, a link to ~/NN's copy of this file, so a branch can't change its own check:
    ln -s ~/NN/src/nn/identity_and_security/private_project_check/gh_private_project_check.py ~/.local/bin/gh
~/.local/bin must come before the folder of the real gh on PATH. An agent with a GitHub App of its own has a gh shim that names the gh to run in
full, so after making the link, have every such shim written again (write_named_agent_gh_shim in named_agent_github_app.py; agent_systems_manager
does it). Until then those agents, and any that they start, aren't checked.

On a machine without a list of private projects (private_project_check.py says
where it is), and for a call that only reads, it runs the real gh at once. Any call that it doesn't know as reading counts as writing: then it
checks every argument, every file that an argument names, and stdin where an argument says to read it. If it finds something, or can't check,
it runs nothing, says why on stderr, and exits 1. Otherwise the real gh runs in its place, with the same arguments and the same stdin.

A call that writes only to a project's own repo on GitHub, which the list names in "repos", isn't checked either.

The tools that merge and post reviews run as another Unix user, with a PATH of their own, and don't come through here.
It is stdlib only and runs on the Mac's own python3 (3.9).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from private_project_check import PRIVATE_PROJECTS_FILE, PrivateProjectCheckError, PrivateProjects, blob_id  # beside this file, which runs as a script

READING_COMMANDS = {"auth", "browse", "completion", "config", "help", "search", "status", "version", "--help", "--version"}
READING_VERBS = {"checkout", "checks", "clone", "diff", "download", "list", "status", "view", "watch"}
COMMANDS_FOR_ONE_REPO = {"issue", "label", "pr", "release", "run", "workflow"}
REPO_ON_GITHUB = re.compile(r"(?:https?://|ssh://)?(?:[^@/\s]+@)?github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?(?:/.*)?")  # in a link or a remote's URL
REPO_IN_API_PATH = re.compile(r"/?repos/([\w.-]+/[\w.-]+)(?:/.*)?")
WRITING_API_OPTION = re.compile(r"-i*[XfF]|--(?:method|raw-field|field|input)\b")  # also joined, as in -XPOST, -iXPOST and --input=FILE


def only_reads(arguments: list[str]) -> bool:
    if not arguments or arguments[0] in READING_COMMANDS:
        return True
    if arguments[0] == "api":
        return not any(map(WRITING_API_OPTION.match, arguments))
    return arguments[1:2] != [] and arguments[1] in READING_VERBS


def find_real_gh() -> str | None:
    """The first gh on PATH that is neither this file nor an agent's shim (named_agent_github_app.py), which would run this file again."""
    shims = Path.home() / ".local" / "state"
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if shims in Path(folder).parents:
            continue
        gh = Path(folder or ".") / "gh"
        if gh.is_file() and os.access(gh, os.X_OK) and gh.resolve() != Path(__file__).resolve():
            return str(gh.absolute())
    return None


def read_own_repos() -> set[str]:
    """The private projects' own repos, OWNER/REPO in lower case. Empty if the list is damaged: then the check itself says so."""
    try:
        projects = json.loads((Path.home() / PRIVATE_PROJECTS_FILE).read_text(encoding="utf-8"))["projects"]
        return {repo.lower() for project in projects for repo in project.get("repos", [])}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return set()


def folder_repos() -> list[str]:
    """What the Git remotes of the current folder point to, all of them, because gh may use any."""
    remotes = subprocess.run(["git", "remote", "-v"], capture_output=True, text=True, check=False).stdout.splitlines()
    urls = [line.split()[1] for line in remotes]
    return [match[1] if (match := REPO_ON_GITHUB.fullmatch(url)) else url for url in urls]


def target_repos(arguments: list[str]) -> list[str]:
    """Every repo that this call may write to, OWNER/REPO. Empty if that can't be told."""
    if arguments[0] == "api":
        return [match[1] for argument in arguments[1:] if (match := REPO_IN_API_PATH.fullmatch(argument))]
    if arguments[0] not in COMMANDS_FOR_ONE_REPO or "transfer" in arguments:  # gh issue transfer names a second repo
        return []
    named = []
    for argument, following in zip(arguments, [*arguments[1:], ""]):
        if match := re.fullmatch(r"(?:--repo|-[A-Za-z]*?R)=?(.*)", argument):  # -dR REPO too; a value that only looks so makes the call checked
            named.append(match[1] or following)
    named = [match[1] if (match := REPO_ON_GITHUB.fullmatch(repo)) else repo for repo in named]
    if not named:
        named = [os.environ["GH_REPO"]] if os.environ.get("GH_REPO") else folder_repos()
    linked = [match[1] for argument in arguments if (match := REPO_ON_GITHUB.fullmatch(argument))]
    return named and named + linked  # a link may be the target, but also only the text of --body, so it never replaces the others


def writes_only_to_own_repo(arguments: list[str]) -> bool:
    own = read_own_repos()
    targets = target_repos(arguments) if own else []
    return bool(targets) and all(repo.lower() in own for repo in targets)


def named_inputs(argument: str) -> list[str]:
    """What an argument may name as a file to read: FILE, --option=FILE, -FFILE, KEY=@FILE. "-" is stdin."""
    value = argument.partition("=")[2]
    short = argument[2:] if argument.startswith("-") and not argument.startswith("--") else ""
    return [text.removeprefix("@") for text in (argument, value, short) if text]


def refusal(arguments: list[str], stdin: bytes | None) -> str | None:
    """Why this call must not run, or None."""
    projects = PrivateProjects(Path.home())
    inputs = [("stdin", stdin)] if stdin is not None else []
    for name in dict.fromkeys(name for argument in arguments for name in named_inputs(argument)):
        try:
            if Path(name).is_file():
                inputs.append((f"the file {name}", Path(name).read_bytes()))
        except (OSError, ValueError):  # a long text is no path
            continue
    lines = [(f"argument {number}", line) for number, argument in enumerate(arguments, 1) for line in argument.splitlines()]
    for place, content in inputs:
        lines += [(f"{place}, line {number}", line) for number, line in enumerate(content.decode(errors="replace").splitlines(), 1)]
    findings = projects.find(lines, [(place, blob_id(content)) for place, content in inputs])
    return projects.build_refusal(findings) if findings else None


def main() -> int:
    arguments = sys.argv[1:]
    real_gh = find_real_gh()
    if real_gh is None:
        sys.stderr.write("gh_private_project_check: the real gh isn't on PATH. Install the GitHub CLI.\n")
        return 127
    if only_reads(arguments) or not (Path.home() / PRIVATE_PROJECTS_FILE).exists() or writes_only_to_own_repo(arguments):
        os.execv(real_gh, [real_gh, *arguments])
    stdin = sys.stdin.buffer.read() if any("-" in named_inputs(argument) for argument in arguments) else None
    try:
        reason = refusal(arguments, stdin)
    except Exception as error:  # noqa: BLE001 - fail closed: what was published can't be taken back
        reason = (
            str(error) if isinstance(error, PrivateProjectCheckError) else f"the check failed ({type(error).__name__}). Tell identity_and_security_manager."
        )
        reason = f"the search for text of private projects didn't finish: {reason}"
    if reason:
        sys.stderr.write(f"gh_private_project_check: refused, and gh was not run: {reason}\n")
        return 1
    if stdin is None:
        os.execv(real_gh, [real_gh, *arguments])
    return subprocess.run([real_gh, *arguments], input=stdin, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
