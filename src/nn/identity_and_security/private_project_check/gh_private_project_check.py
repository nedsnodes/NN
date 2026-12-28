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

The tools that merge and post reviews run as another Unix user, with a PATH of their own, and don't come through here.
It is stdlib only and runs on the Mac's own python3 (3.9).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

from private_project_check import PRIVATE_PROJECTS_FILE, PrivateProjectCheckError, PrivateProjects, blob_id  # beside this file, which runs as a script

READING_COMMANDS = {"auth", "browse", "completion", "config", "help", "search", "status", "version", "--help", "--version"}
READING_VERBS = {"checkout", "checks", "clone", "diff", "download", "list", "status", "view", "watch"}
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
    if only_reads(arguments) or not (Path.home() / PRIVATE_PROJECTS_FILE).exists():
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
