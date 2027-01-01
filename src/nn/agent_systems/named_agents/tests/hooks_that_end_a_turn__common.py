"""What the tests of the two hooks that end an agent's turn, and of the one that reminds it to, share: tool calls, lines of a transcript, and the hook's command in .claude/settings.json."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPOSITORY = next(folder for folder in Path(__file__).resolve().parents if (folder / ".claude" / "settings.json").is_file())


def record(role, moment, content, **fields):
    timestamp = moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return {"type": role, "timestamp": timestamp, "message": {"role": role, "content": content}, **fields}


def user_wrote(moment):
    return record("user", moment, "Please go on.", origin={"kind": "human"})


def agent_wrote(moment):
    message = '<cross-session-message from="uds:/tmp/1.sock" from-name="agy_manager" from-mode="bypass">\nPlease review.\n</cross-session-message>'
    origin = {"kind": "peer", "from": "uds:/tmp/1.sock", "name": "agy_manager"}
    return record("user", moment, f"Another Claude session sent a message:\n{message}", origin=origin, isMeta=True)


def user_wrote_unread(moment):
    """A message of the user's that Claude Code queued and never passed on to the session."""
    return {"type": "queue-operation", "operation": "enqueue", "timestamp": user_wrote(moment)["timestamp"], "content": "Please stay here."}


class Call:
    """One tool call with its result. Claude Code gives a Bash result as a text with is_error, and that of most other tools as a list of parts without it."""

    def __init__(self, tool, tool_input, result, **is_error):
        self.tool, self.tool_input, self.result, self.is_error = tool, tool_input, result, is_error


def bash(command, result, *, failed=False, **more):
    return Call("Bash", {"command": command, **more}, result, is_error=failed)


def send_message(**result):
    parts = [{"type": "text", "text": json.dumps(result, separators=(",", ":"))}]
    return Call("SendMessage", {"to": "agy_manager", "message": "It is reviewed."}, parts)


def assert_ends_the_turn(printed):
    output = json.loads(printed)
    assert output["continue"] is False and isinstance(output["stopReason"], str) and output["stopReason"].strip()


class RegisteredHook:
    """The hook's command in .claude/settings.json, which a real shell runs, as Claude Code does. That command may hide errors, so only its output shows whether it worked."""

    def __init__(self, box, folder, event, module, agent, tool=None):
        """tool: the tool after whose calls the hook must run, for an event that has a matcher."""
        groups = json.loads((REPOSITORY / ".claude" / "settings.json").read_text())["hooks"][event]
        [(group, self.command)] = [(group, hook["command"]) for group in groups for hook in group["hooks"] if module in hook["command"]]
        assert group.get("matcher", "") in ("", "*") or (tool and re.fullmatch(group["matcher"], tool))
        self.box, self.folder, self.agent = box, folder, agent
        self.python_calls, self.programs = folder / "calls", folder / "programs"
        (self.programs / "bin").mkdir(parents=True)
        for program in ("uv", "python", "python3"):
            (self.programs / "bin" / program).write_text(f'#!/bin/sh\necho "{program} $*" >> "{self.python_calls}"\n')
            (self.programs / "bin" / program).chmod(0o755)

    def run(self, hook_input, *, with_small_programs=False):
        """Returns what the command printed. The small programs stand in for uv and Python, and only note each call in python_calls."""
        home = self.folder / ("home_with_small_programs" if with_small_programs else "home")
        links = {
            "NN/.venv": self.programs if with_small_programs else Path(sys.prefix),
            "NN/src": REPOSITORY / "src",
            "NN-worktrees": self.box.park_paths.worktrees_folder,
            ".config/nn-agents": self.box.park_paths.instructions_folder,
            ".local/state/nn-agents": self.box.park_paths.state_folder,
        }
        for link, target in links.items():
            (home / link).parent.mkdir(parents=True, exist_ok=True)
            if not (home / link).is_symlink():
                (home / link).symlink_to(target)
        path = f"{self.programs / 'bin'}{os.pathsep}{os.environ['PATH']}" if with_small_programs else os.environ["PATH"]
        environment = {"PATH": path, "HOME": str(home), "CLAUDE_PROJECT_DIR": str(REPOSITORY), "NN_AGENT_NAME": self.agent}
        result = subprocess.run(
            ["sh", "-c", self.command], env=environment, cwd=self.box.worktree, input=json.dumps(hook_input), capture_output=True, text=True, check=False
        )
        assert result.returncode == 0
        return result.stdout
