"""What changed_files_check says to an agent about its findings."""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

KEEP_COMMAND = "uv run --project ~/NN python -m nn.tools.changed_files_check keep_file"


def write_line(entry: dict, worktree: Path) -> str:
    """What is wrong with one file, what was done, what to do, and how to disagree, after the rule: reading it is the point."""
    path = shlex.quote(str(worktree / entry["path"]))
    ids = ", ".join(finding["id"] for finding in entry["findings"] if "id" in finding)
    about = f"\n  ID of the finding: {ids}" if ids else ""
    is_reminder = entry["action"] == "remind"
    rule = f" --rule {entry['findings'][0]['rule']}" if is_reminder else ""
    same_file = "Only if its parts belong together in one file, say why, and nobody is reminded of it again"
    disagree = same_file if is_reminder else f"To keep it at {entry['path']} instead"
    return f'{_say(entry, worktree)}{about}\n  {disagree}: {KEEP_COMMAND} {path}{rule} --reason "..."'


def _say(entry: dict, worktree: Path) -> str:
    """The line without the way to disagree.

    entry: as judge makes it. The hook adds done ("moved", "set_aside" or "told"), to, untracked and taken.
    """
    path, right = entry["path"], entry["right_path"]
    why = " ".join(finding["message"] for finding in entry["findings"])
    old, new = (shlex.quote(str(worktree / name)) for name in (path, entry.get("to") or right or path))
    if entry["action"] == "remind":
        return f"- {path}: {why}"
    if entry.get("done") == "moved":
        return f"- Moved {path} to {right}. {why} Change whatever names the old path."
    if entry.get("done") == "set_aside":
        return (
            f"- Set {path} aside: it is now {entry['to']}, where Git ignores it. {why} "
            f"Choose its right path and put it there: mkdir -p FOLDER && mv -n {new} FOLDER/NAME"
        )
    if entry.get("exported"):
        return (
            f"- {path} breaks a rule. {why} It was not moved, because it is the export of a Google Doc: "
            f"leave it here, and ask docs_manager, as the call-agent skill says, to rename the doc and its export together."
        )
    if entry.get("taken"):
        return f"- {path} should be {right}, but that file exists already. {why} Compare the two, keep what is needed of both, and overwrite neither unread."
    if right:
        move = "mv -n" if entry.get("untracked") else f"git -C {shlex.quote(str(worktree))} mv"
        return (
            f"- {path} should be {right}. {why} It was not moved. Once no command is still writing it, move it and change whatever names it: "
            f"mkdir -p {shlex.quote(str((worktree / right).parent))} && {move} {old} {new}"
        )
    if entry["other_paths"]:
        return f"- {path} breaks rules that want it in different places: {' or '.join(entry['other_paths'])}. {why} It was not moved. Ask the owners."
    return f"- {path} breaks a rule. {why} If the file is yours, choose the right path, move it there and change whatever names it."


def write_ending(entries: list[dict]) -> str:
    owners = " and ".join(sorted({finding["owner"] for entry in entries for finding in entry["findings"]}))
    has_ids = any("id" in finding for entry in entries for finding in entry["findings"])
    return (
        "Keep a file against a rule only if you know the rule and the file has a reason to break it. Give that reason in one sentence, and commit the file that keep_file then names.\n"
        "If you think that the rule, or this check of it, is wrong, don't use keep_file. Leave the file where it is now, and go on with your work; "
        "if a commit is refused because of the file, commit without it. "
        f"And tell {owners} at once, as the call-agent skill says{', with the ID of the finding' if has_ids else ''}."
    )


if __name__ == "__main__":
    sys.stderr.write("changed_files_check: run the package instead: uv run python -m nn.tools.changed_files_check --help\n")
    sys.exit(2)
