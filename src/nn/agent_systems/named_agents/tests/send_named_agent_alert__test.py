from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from nn.agent_systems.named_agents.send_named_agent_alert import MODULE, build_alert_command, main, start_named_agent_alert
from nn.agent_systems.named_agents.tests.messaging_sockets__common import ListeningSession

MANAGERS = ("agent_systems_manager", "coordination_manager")
SEND_MODULE = "nn.agent_systems.named_agents.send_named_agent_message"


class FakeRun:
    """A send_named_agent_message that reaches only the agents in reachable, and an alert launch that may fail."""

    def __init__(self, reachable: tuple[str, ...] = (), *, launch: int | Exception = 0) -> None:
        self.reachable, self.launch = reachable, launch
        self.tried: list[str] = []

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        if MODULE in cmd:
            self.tried.append("launch")
            if isinstance(self.launch, Exception):
                raise self.launch
            return subprocess.CompletedProcess(cmd, self.launch, "", "ImportError: broken main")
        assert SEND_MODULE in cmd and kwargs["input"] == "tmux broke"
        recipient = cmd[cmd.index("--to") + 1]
        self.tried.append(recipient)
        if recipient in self.reachable:
            return subprocess.CompletedProcess(cmd, 0, "{}", "")
        return subprocess.CompletedProcess(cmd, 1, json.dumps({"sent": [], "refused": {recipient: "its start failed"}, "unknown": {}}), "")


def make_config(folder: Path, agents: tuple[str, ...] = MANAGERS) -> Path:
    config = folder / "nn-agents.json"
    config.write_text(json.dumps({"agents": {name: {} for name in agents}}), encoding="utf-8")
    return config


def send(run: FakeRun, config: Path, capsys: pytest.CaptureFixture, about: str = "") -> tuple[int, dict]:
    code = main(build_alert_command("daemon", "tmux broke", config, about=about)[3:], run=run)
    return code, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize(
    ("reachable", "tried"),
    [(MANAGERS, ["agent_systems_manager"]), (("coordination_manager",), ["agent_systems_manager", "coordination_manager"])],
)
def test_the_first_manager_that_can_be_reached_gets_the_alert(tmp_path, capsys, reachable, tried) -> None:
    run = FakeRun(reachable)
    code, output = send(run, make_config(tmp_path), capsys)
    assert code == 0 and output["output_state"] == "sent" and run.tried == tried
    assert len(output["reasons"]) == len(tried) - 1 and all("its start failed" in reason for reason in output["reasons"])


def test_an_alert_skips_the_agent_it_is_about_and_managers_the_config_does_not_list(tmp_path, capsys) -> None:
    run = FakeRun(MANAGERS)
    assert send(run, make_config(tmp_path), capsys, about="agent_systems_manager")[0] == 0 and run.tried == ["coordination_manager"]
    run = FakeRun(MANAGERS)  # a test config, which lists only its trial agent
    code, output = send(run, make_config(tmp_path, ("trial",)), capsys)
    assert (code, output["output_state"], run.tried) == (1, "not_sent", [])


@pytest.mark.parametrize("content", ["{broken", "[]", '{"agents": []}', None])
def test_an_unusable_config_is_an_error_that_names_the_file(tmp_path, capsys, content) -> None:
    config = make_config(tmp_path)
    config.unlink() if content is None else config.write_text(content, encoding="utf-8")
    run = FakeRun(MANAGERS)
    code, output = send(run, config, capsys)
    assert (code, output["output_state"], run.tried) == (2, "error", [])
    assert any(str(config) in reason for reason in output["reasons"])


def test_an_alert_nobody_got_exits_1_with_every_reason(tmp_path, capsys) -> None:
    code, output = send(FakeRun(), make_config(tmp_path), capsys)
    assert code == 1 and output["output_state"] == "not_sent"
    assert all(any(manager in reason for reason in output["reasons"]) for manager in MANAGERS)


def test_an_alert_with_a_config_of_its_own_arrives_while_the_default_config_is_broken(tmp_path) -> None:
    """It runs in a process of its own, with a temporary home. The real send_named_agent_message sends the alert to a real socket."""
    home = tmp_path / "home"
    broken = home / ".config/nn-agents/nn-agents.json"
    broken.parent.mkdir(parents=True)
    broken.write_text("{broken", encoding="utf-8")
    (tmp_path / "elsewhere").mkdir()
    config = make_config(tmp_path / "elsewhere", ("agent_systems_manager",))
    program = """
import io, subprocess, sys
from contextlib import redirect_stdout
from nn.agent_systems.named_agents import send_named_agent_alert, send_named_agent_message
def run(command, **options):
    command = [str(part) for part in command]
    if command[:2] == ["tmux", "has-session"]:
        return subprocess.CompletedProcess(command, 1, "", "")
    assert "nn.agent_systems.named_agents.send_named_agent_message" in command, command
    sys.stdin, printed = io.StringIO(options["input"]), io.StringIO()
    with redirect_stdout(printed):
        code = send_named_agent_message.main(command[3:], run=run, platform="linux")
    return subprocess.CompletedProcess(command, code, printed.getvalue(), "")
sys.exit(send_named_agent_alert.main(sys.argv[1:], run=run))
"""
    arguments = build_alert_command("daemon", "tmux broke", config, about="")[3:]
    manager = ListeningSession(home / ".claude/sessions", "agent_systems_manager")
    try:
        command = [sys.executable, "-c", program, *map(str, arguments)]
        done = subprocess.run(command, env=os.environ | {"HOME": str(home)}, capture_output=True, text=True, check=False, timeout=30)
    finally:
        lines = manager.end()
    assert done.returncode == 0 and json.loads(done.stdout)["output_state"] == "sent", done.stderr[-300:]
    [line] = lines
    content = json.loads(line)["message"]["content"]
    assert "Message from daemon" in content and "tmux broke" in content
    assert broken.read_text(encoding="utf-8") == "{broken"


def test_starting_an_alert_logs_nothing_when_the_launch_works(tmp_path) -> None:
    run, log = FakeRun(), []
    start_named_agent_alert("daemon", "tmux broke", make_config(tmp_path), log.append, run=run)
    assert run.tried == ["launch"] and log == []


@pytest.mark.parametrize("launch", [1, FileNotFoundError("python"), subprocess.TimeoutExpired("python", 30)])
def test_an_alert_that_cannot_start_is_only_logged(tmp_path, launch) -> None:
    run, log = FakeRun(launch=launch), []
    start_named_agent_alert("daemon", "tmux broke", make_config(tmp_path), log.append, run=run)
    assert run.tried == ["launch"] and len(log) == 1


def test_a_detached_alert_finishes_in_the_background_and_logs_its_result(tmp_path) -> None:
    """Real processes. The config lists no manager, so the alert reaches no one."""
    log_file, log = tmp_path / "logs" / "alerts.log", []
    start_named_agent_alert("trial-park", "-- it broke", make_config(tmp_path, ("trial",)), log.append, about="trial", log_file=log_file)
    assert log == []
    deadline = time.monotonic() + 20
    while '"not_sent"' not in log_file.read_text(encoding="utf-8") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert '"output_state": "not_sent"' in log_file.read_text(encoding="utf-8")


def test_an_unwritable_log_is_an_error(tmp_path, capsys) -> None:
    a_file = tmp_path / "file"
    a_file.write_text("", encoding="utf-8")
    code = main(build_alert_command("daemon", "tmux broke", make_config(tmp_path), about="", detach=a_file / "log")[3:])
    assert code == 2 and json.loads(capsys.readouterr().out)["output_state"] == "error"


def test_a_dry_run_lists_who_would_be_tried_and_sends_and_writes_nothing(tmp_path, capsys) -> None:
    run, log_file = FakeRun(MANAGERS), tmp_path / "log"
    command = build_alert_command("daemon", "tmux broke", make_config(tmp_path), about="agent_systems_manager", detach=log_file)
    code = main(["--dry-run", *command[3:]], run=run)
    output = json.loads(capsys.readouterr().out)
    assert code == 0 and output["dry_run"] is True and run.tried == [] and not log_file.exists()
    [action] = output["planned_actions"]
    assert "coordination_manager" in action and "agent_systems_manager" not in action


def test_a_dry_run_with_no_manager_to_try_gives_what_the_real_run_gives(tmp_path, capsys) -> None:
    config = make_config(tmp_path, ("trial",))
    arguments = build_alert_command("daemon", "tmux broke", config, about="")[3:]
    for options in (["--dry-run"], []):
        run = FakeRun(MANAGERS)
        assert main([*options, *arguments], run=run) == 1 and run.tried == []
        output = json.loads(capsys.readouterr().out)
        assert output["output_state"] == "not_sent" and output["reasons"] == [f"{config} lists no manager to send it to"]
