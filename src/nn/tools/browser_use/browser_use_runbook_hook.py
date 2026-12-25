"""Claude Code PreToolUse hook: stop an agent's first browser call once, to point the agent at browser_use__runbook.

Usage (from .claude/settings.json, on the mcp__claude-in-chrome__ tools; stdin is the hook's JSON input):
    python3 ~/NN/src/nn/tools/browser_use/browser_use_runbook_hook.py 2>/dev/null || true

Claude Code's built-in chrome-browser skill loads by itself and knows nothing of NN's rule to use Brave, so the
reminder has to come from the browser tools themselves. The hook denies the first call with the text in
browser_use_runbook_hook__prompt.md, and records the agent in ~/.local/state/nn-agents/browser_use_runbook_hook/.
Every later call by that agent goes through, to Brave or Chrome. A subagent has its parent's session ID but not its
context, so it is stopped once too, by its own agent_id.

list_connected_browsers doesn't say which browser it lists, so the text gives the deviceId of the user's Chrome, from
user_chrome_device_id in ~/.config/nn-agents/browser_use.json on the machine the session runs on.

It is stdlib only and runs under the machine's own python3, so it needs no install step on the Mac or ned-box. It
fails open: if it can't read its text or record the agent, the call goes through. With no usable settings file, the
text says that the ID isn't recorded.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REMINDER_FILE = Path(__file__).with_name("browser_use_runbook_hook__prompt.md")


def read_chrome_device_id(config: Path) -> str:
    try:
        return json.loads(config.read_text(encoding="utf-8"))["user_chrome_device_id"]
    except (OSError, ValueError, KeyError, TypeError):
        return f"not recorded on this machine ({config} is missing or has no user_chrome_device_id)"


def reminder_or_none(agent: str, state_folder: Path, config: Path) -> str | None:
    """The reminder for an agent's first browser call, or None for a later one; records the agent."""
    reminder = REMINDER_FILE.read_text(encoding="utf-8").strip().format(chrome_device_id=read_chrome_device_id(config))
    state_folder.mkdir(parents=True, exist_ok=True)
    try:
        (state_folder / agent).touch(exist_ok=False)
    except FileExistsError:
        return None
    return reminder


def main(stdin=sys.stdin, stdout=sys.stdout, home: Path | None = None) -> int:
    home = home or Path.home()
    state_folder = home / ".local" / "state" / "nn-agents" / "browser_use_runbook_hook"
    config = home / ".config" / "nn-agents" / "browser_use.json"
    hook_input = json.load(stdin)
    agent = "__".join(filter(None, (hook_input["session_id"], hook_input.get("agent_id"))))
    reminder = reminder_or_none(agent, state_folder, config)
    if reminder:
        decision = {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reminder}
        stdout.write(json.dumps({"hookSpecificOutput": decision}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
