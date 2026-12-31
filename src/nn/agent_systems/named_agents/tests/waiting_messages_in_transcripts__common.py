"""Messages that can wait, kept with the real command and delivered by the real hook, for the tests that need them in a transcript."""

import io
import json
import subprocess
from contextlib import redirect_stderr, redirect_stdout

from nn.agent_systems.named_agents import named_agent_context_handoff_hook, send_named_agent_message
from nn.agent_systems.named_agents.named_agent_message_wake_hook import WakePaths

SESSION_ID = "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8"


def send_with_the_command(box, sender, to, text, moment, *options):
    """Runs send_named_agent_message. Returns its JSON object, and the prompt of the claude that it starts, or an empty text."""
    prompts = []

    def run(command, **more):
        prompts.append(command[2])
        return subprocess.CompletedProcess(command, 1, "", "")

    state_folder, printed = box.start_paths.state_folder, io.StringIO()
    wake_paths = WakePaths(config=box.config, requests=state_folder / "wake-requests", sessions=box.sessions_folder)
    places = {"folder": state_folder / "messages", "state_folder": state_folder, "wake_paths": wake_paths}
    with redirect_stdout(printed), redirect_stderr(io.StringIO()):
        send_named_agent_message.main(["--from", sender, "--to", to, text, *options], run=run, platform="linux", now=lambda: moment, **places)
    return json.loads(printed.getvalue()), "".join(prompts)


def keep(box, sender, to, text, moment):
    output, _ = send_with_the_command(box, sender, to, text, moment, "--can_wait")
    assert output["output_state"] == "kept"


def deliver_at_a_prompt(box, name, *, a_park_waits=False):
    """What named_agent_context_handoff_hook adds to the next prompt of this agent: the messages that waited for it.

    If a park waits, the hook also adds a reminder of it."""
    home, record = box.folder / "home", box.start_paths.state_folder / name / "session_record.json"
    if not home.exists():
        for link, target in {".local/state/nn-agents": box.start_paths.state_folder, ".config/nn-agents/nn-agents.json": box.config}.items():
            (home / link).parent.mkdir(parents=True)
            (home / link).symlink_to(target)
    worktree = home / "NN-worktrees" / name
    worktree.mkdir(parents=True, exist_ok=True)
    box.write_state(record, json.dumps({"session_id": SESSION_ID, "resumed_at": None}))
    hook_input = json.dumps({"session_id": SESSION_ID, "transcript_path": str(home / "none.jsonl"), "cwd": str(worktree)})
    environment, printed = {"NN_AGENT_NAME": name, "CLAUDE_PROJECT_DIR": str(worktree)}, io.StringIO()
    tmux = lambda command, **options: subprocess.CompletedProcess(command, 0 if a_park_waits else 1, "", "")
    assert named_agent_context_handoff_hook.main(io.StringIO(hook_input), printed, environment, home, tmux, platform="linux") == 0
    record.unlink()
    text = json.loads(printed.getvalue())["hookSpecificOutput"]["additionalContext"]
    assert ("quiet-park" in text) is a_park_waits
    return text
