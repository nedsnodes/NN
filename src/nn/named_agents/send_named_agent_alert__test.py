from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from nn.named_agents.send_named_agent_alert import send_named_agent_alert


class FakeRun:
    """A headless claude whose SendMessage works only for the agents in running, and an nn-gdocs that may fail."""

    def __init__(self, running: set[str], *, post_exit: int = 0, broken: str = "") -> None:
        self.running, self.post_exit, self.broken = running, post_exit, broken
        self.tried: list[str] = []

    def __call__(self, cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess:
        program = "claude" if cmd[0] == "claude" else "nn-gdocs"
        if program == self.broken:
            raise FileNotFoundError(program)
        if program == "nn-gdocs":
            self.tried.append(f"scratchpad:{cmd[cmd.index('--to') + 1]}")
            return subprocess.CompletedProcess(cmd, self.post_exit, "", "no network")
        recipient = next(name for name in ("agent_systems_manager", "coordination_manager") if name in cmd[2])
        self.tried.append(recipient)
        message = next(line for line in reversed(self.messages(cmd[2])))
        call = {"type": "tool_use", "id": "t", "name": "SendMessage", "input": {"to": recipient, "message": message}}
        result = {"type": "tool_result", "tool_use_id": "t", "content": json.dumps({"success": recipient in self.running, "message": "not running"})}
        lines = [json.dumps({"message": {"content": [block]}}) for block in (call, result)]
        return subprocess.CompletedProcess(cmd, 0, "\n".join(lines), "")

    @staticmethod
    def messages(prompt: str) -> list[str]:
        """The message the sending prompt holds: rebuilt from the recipient prompt file and the saved text's path."""
        from nn.named_agents.send_named_agent_message import RECIPIENT_PROMPT_FILE
        from nn.prompt_file__shared import read_prompt_file

        path = next(word for word in prompt.replace("`", " ").replace('"', " ").split() if ".md" in word)
        return [read_prompt_file(RECIPIENT_PROMPT_FILE, sender="daemon", file=path[: path.index(".md") + 3])]


MANAGERS = ("agent_systems_manager", "coordination_manager")


def _send(run: FakeRun, tmp_path: Path, *, about: tuple[str, ...] = (), configured: tuple[str, ...] = MANAGERS) -> tuple[bool, list[str]]:
    log: list[str] = []
    delivered = send_named_agent_alert(
        "daemon",
        "tmux broke",
        about=about,
        configured_agents=configured,
        nn_gdocs="nn-gdocs",
        docs_account="claude",
        scratchpad_id="S",
        log=log.append,
        run=run,
        messages_folder=tmp_path,
    )
    return delivered, log


@pytest.mark.parametrize(
    ("running", "tried"),
    [
        ({"agent_systems_manager", "coordination_manager"}, ["agent_systems_manager"]),
        ({"coordination_manager"}, ["agent_systems_manager", "coordination_manager"]),
        (set(), ["agent_systems_manager", "coordination_manager", "scratchpad:nn-leader"]),
    ],
)
def test_the_first_running_manager_gets_the_alert_and_the_scratchpad_only_when_none_does(tmp_path: Path, running: set[str], tried: list[str]) -> None:
    run = FakeRun(running)
    delivered, log = _send(run, tmp_path)
    assert delivered and run.tried == tried and len(log) == len(tried) - 1
    assert all(file.read_text(encoding="utf-8") == "tmux broke\n" for file in tmp_path.iterdir())


def test_an_alert_skips_the_agent_it_is_about_and_managers_the_config_does_not_list(tmp_path: Path) -> None:
    run = FakeRun(set(MANAGERS))
    assert _send(run, tmp_path, about=("agent_systems_manager",))[0] and run.tried == ["coordination_manager"]
    run = FakeRun(set(MANAGERS))  # a test config, which lists only its trial agent
    assert _send(run, tmp_path, configured=("nn-lifecycle-trial",))[0] and run.tried == ["scratchpad:nn-leader"]


@pytest.mark.parametrize("run", [FakeRun(set(), post_exit=1), FakeRun(set(), broken="nn-gdocs")])
def test_an_alert_nobody_got_is_reported_undelivered_and_logged(tmp_path: Path, run: FakeRun) -> None:
    delivered, log = _send(run, tmp_path)
    assert not delivered and "could not post the alert on the scratchpad" in log[-1]


def test_a_missing_claude_or_an_unwritable_folder_falls_back_to_the_scratchpad(tmp_path: Path) -> None:
    run = FakeRun(set(), broken="claude")
    assert _send(run, tmp_path)[0] and run.tried == ["scratchpad:nn-leader"]
    a_file = tmp_path / "file"
    a_file.write_text("", encoding="utf-8")
    run = FakeRun({"agent_systems_manager"})
    assert _send(run, a_file)[0] and run.tried == ["scratchpad:nn-leader"]


def test_running_the_module_directly_fails_and_names_the_tool() -> None:
    done = subprocess.run([sys.executable, "-m", "nn.named_agents.send_named_agent_alert", "text"], capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 2 and "nn.named_agents.send_named_agent_message" in done.stderr
