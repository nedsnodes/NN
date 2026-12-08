"""Pre-answer the Claude Code screens that would stop an unattended named agent at start.

Writes into ~/.claude.json, Claude Code's own state file, only what is missing:
  - projects[FOLDER].hasTrustDialogAccepted = true, which answers the
    folder-trust dialog for the named agent's worktree;
  - hasCompletedOnboarding = true, which keeps the onboarding screens off;
  - theme = "light", only when no theme is set; a theme already set is kept.

A detached launch has no one to answer those screens. named_agent_start also
sets IS_DEMO=1, which skips them today; these presets keep them off if a Claude
Code update changes what IS_DEMO does, and the trust preset means the session
runs in a folder trusted on purpose.

~/.claude.json holds the Claude Code login, so a file that cannot be read as a
JSON object is never overwritten: replacing it would sign the machine out.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

THEME_SET_WHEN_NONE_IS_SET = "light"
CLAUDE_JSON_TEMPORARY_FILE_PREFIX = ".claude.json."
CLAUDE_JSON_TEMPORARY_FILE_SUFFIX = ".named-agent-start-writing"


class ClaudeJsonNotAJsonObjectError(ValueError):
    """~/.claude.json exists but does not hold a JSON object."""


def read_claude_json_settings(claude_json: Path) -> dict:
    """Return claude_json's settings, or {} when the file does not exist."""
    if not claude_json.exists():
        return {}
    # A file that is not UTF-8 raises UnicodeDecodeError, a ValueError, so it is
    # reported like any other file that is not valid JSON.
    try:
        settings = json.loads(claude_json.read_text(encoding="utf-8"))
    except ValueError as error:
        raise ClaudeJsonNotAJsonObjectError(f"{claude_json} is not valid JSON ({error})") from error
    if not isinstance(settings, dict):
        raise ClaudeJsonNotAJsonObjectError(
            f"{claude_json} holds a JSON {type(settings).__name__}, not an object"
        )
    return settings


def replace_claude_json_settings(claude_json: Path, settings: dict) -> None:
    """Replace claude_json atomically, keeping its file mode (0600 for a new file).

    Running Claude Code sessions write this file too, so it is replaced, never
    truncated: a reader sees the whole old file or the whole new one. The
    temporary file sits in the same folder because os.replace is atomic only
    within one filesystem. A session's write between our read and this replace
    is lost; that window is milliseconds at launch time.
    """
    mode = claude_json.stat().st_mode & 0o777 if claude_json.exists() else 0o600
    handle, temporary = tempfile.mkstemp(
        dir=claude_json.parent,
        prefix=CLAUDE_JSON_TEMPORARY_FILE_PREFIX,
        suffix=CLAUDE_JSON_TEMPORARY_FILE_SUFFIX,
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as temporary_file:
            json.dump(settings, temporary_file, indent=2)
        os.chmod(temporary, mode)
        os.replace(temporary, claude_json)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def write_claude_json_folder_trust_and_onboarding_presets(
    claude_json: Path, folder: Path, *, dry_run: bool = False
) -> bool:
    """Write the presets for folder into claude_json; return True if the file changed.

    With dry_run, read the file and return whether a real run would change it,
    without writing anything.
    """
    settings = read_claude_json_settings(claude_json)
    project = settings.setdefault("projects", {}).setdefault(str(folder.resolve()), {})
    changed = False
    if project.get("hasTrustDialogAccepted") is not True:
        project["hasTrustDialogAccepted"] = True
        changed = True
    if settings.get("hasCompletedOnboarding") is not True:
        settings["hasCompletedOnboarding"] = True
        changed = True
    if "theme" not in settings:
        settings["theme"] = THEME_SET_WHEN_NONE_IS_SET
        changed = True
    if changed and not dry_run:
        replace_claude_json_settings(claude_json, settings)
    return changed


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
