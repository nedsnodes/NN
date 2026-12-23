from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from nn.agent_systems.named_agents.send_named_agent_alert import MODULE, AlertRoute, build_alert_command, main, start_named_agent_alert

MANAGERS = ("agent_systems_manager", "coordination_manager")
SEND_MODULE = "nn.agent_systems.named_agents.send_named_agent_message"


class FakeRun:
    """A send_named_agent_message that reaches only the agents in reachable, and an nn-gdocs and alert launch that may fail."""

    def __init__(self, reachable: tuple[str, ...] = (), *, post_exit: int = 0, launch: int | Exception = 0) -> None:
        self.reachable, self.post_exit, self.launch = reachable, post_exit, launch
        self.tried: list[str] = []

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        if MODULE in cmd:
            self.tried.append("launch")
            if isinstance(self.launch, Exception):
                raise self.launch
            return subprocess.CompletedProcess(cmd, self.launch, "", "ImportError: broken main")
        recipient = cmd[cmd.index("--to") + 1]
        if SEND_MODULE in cmd:
            assert kwargs["input"] == "tmux broke"
            self.tried.append(recipient)
            if recipient in self.reachable:
                return subprocess.CompletedProcess(cmd, 0, "{}", "")
            return subprocess.CompletedProcess(cmd, 1, json.dumps({"sent": [], "refused": {recipient: "a start cap"}, "unknown": {}}), "")
        assert "entry-post" in cmd and cmd[-1] == "tmux broke"
        self.tried.append(f"scratchpad:{recipient}")
        return subprocess.CompletedProcess(cmd, self.post_exit, "", "no network")


def make_route(folder: Path, agents: tuple[str, ...] = MANAGERS, nn_gdocs: str = "nn-gdocs") -> AlertRoute:
    config = folder / "nn-agents.json"
    config.write_text(json.dumps({"agents": {name: {} for name in agents}}), encoding="utf-8")
    return AlertRoute(config, "SCRATCH", nn_gdocs, "claude")


def send(run: FakeRun, route: AlertRoute, capsys: pytest.CaptureFixture, about: str = "") -> tuple[int, dict]:
    code = main(build_alert_command("daemon", "tmux broke", route, about=about)[3:], run=run)
    return code, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize(
    ("reachable", "tried"),
    [
        (MANAGERS, ["agent_systems_manager"]),
        (("coordination_manager",), ["agent_systems_manager", "coordination_manager"]),
        ((), ["agent_systems_manager", "coordination_manager", "scratchpad:nn-leader"]),
    ],
)
def test_the_first_manager_that_can_be_reached_gets_the_alert_and_the_scratchpad_only_when_none_can(tmp_path, capsys, reachable, tried) -> None:
    run = FakeRun(reachable)
    code, output = send(run, make_route(tmp_path), capsys)
    assert code == 0 and output["output_state"] == "sent" and run.tried == tried
    assert len(output["reasons"]) == len(tried) - 1 and all("a start cap" in reason for reason in output["reasons"])


def test_an_alert_skips_the_agent_it_is_about_and_managers_the_config_does_not_list(tmp_path, capsys) -> None:
    run = FakeRun(MANAGERS)
    assert send(run, make_route(tmp_path), capsys, about="agent_systems_manager")[0] == 0 and run.tried == ["coordination_manager"]
    run = FakeRun(MANAGERS)  # a test config, which lists only its trial agent
    assert send(run, make_route(tmp_path, ("trial",)), capsys)[0] == 0 and run.tried == ["scratchpad:nn-leader"]


@pytest.mark.parametrize("config", ["{broken", "[]", '{"agents": []}', None])
def test_an_unusable_config_sends_the_alert_to_the_scratchpad(tmp_path, capsys, config) -> None:
    route = make_route(tmp_path)
    route.config.unlink() if config is None else route.config.write_text(config, encoding="utf-8")
    run = FakeRun(MANAGERS)
    code, output = send(run, route, capsys)
    assert code == 0 and run.tried == ["scratchpad:nn-leader"]
    assert len(output["reasons"]) == 1 and str(route.config) in output["reasons"][0] and "no manager was tried" in output["reasons"][0]
    assert main(["--dry-run", *build_alert_command("daemon", "tmux broke", route, about="")[3:]], run=run) == 0
    assert json.loads(capsys.readouterr().out)["reasons"] == output["reasons"]


def test_an_alert_nobody_got_exits_1_with_every_reason(tmp_path, capsys) -> None:
    code, output = send(FakeRun(post_exit=1), make_route(tmp_path), capsys)
    assert code == 1 and output["output_state"] == "not_sent" and len(output["reasons"]) == 3 and "no network" in output["reasons"][-1]


def test_starting_an_alert_posts_nothing_itself_when_the_launch_works(tmp_path) -> None:
    run, log = FakeRun(), []
    start_named_agent_alert("daemon", "tmux broke", make_route(tmp_path), log.append, run=run)
    assert run.tried == ["launch"] and log == []


@pytest.mark.parametrize("launch", [1, FileNotFoundError("python"), subprocess.TimeoutExpired("python", 30)])
def test_an_alert_that_cannot_start_is_posted_on_the_scratchpad_by_the_caller(tmp_path, launch) -> None:
    run, log = FakeRun(launch=launch), []
    start_named_agent_alert("daemon", "tmux broke", make_route(tmp_path), log.append, run=run)
    assert run.tried == ["launch", "scratchpad:nn-leader"] and len(log) == 1 and "couldn't start" in log[0]
    run, log = FakeRun(launch=launch, post_exit=1), []
    start_named_agent_alert("daemon", "tmux broke", make_route(tmp_path), log.append, run=run)
    assert len(log) == 2 and "couldn't post the alert" in log[1]


def test_a_detached_alert_returns_at_once_and_finishes_in_the_background(tmp_path) -> None:
    """Real processes: a slow stand-in for nn-gdocs records its arguments after the launch has returned."""
    posted, nn_gdocs, log_file = tmp_path / "posted", tmp_path / "nn-gdocs", tmp_path / "logs" / "alerts.log"
    nn_gdocs.write_text(f'#!/bin/sh\nsleep 1\nprintf "%s\\n" "$@" > {posted}.part\nmv {posted}.part {posted}\n', encoding="utf-8")
    nn_gdocs.chmod(0o755)
    log: list[str] = []
    start_named_agent_alert("trial-park", "-- it broke", make_route(tmp_path, ("trial",), str(nn_gdocs)), log.append, about="trial", log_file=log_file)
    assert log == [] and not posted.exists()
    deadline = time.monotonic() + 20
    while not (posted.exists() and '"sent"' in log_file.read_text(encoding="utf-8")) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert posted.read_text(encoding="utf-8").splitlines()[-5:] == ["--from", "trial-park", "--to", "nn-leader", "-- it broke"]
    assert '"output_state": "sent"' in log_file.read_text(encoding="utf-8")


def test_an_unwritable_log_is_an_error_so_that_the_caller_posts(tmp_path, capsys) -> None:
    a_file = tmp_path / "file"
    a_file.write_text("", encoding="utf-8")
    code = main(build_alert_command("daemon", "tmux broke", make_route(tmp_path), about="", detach=a_file / "log")[3:])
    assert code == 2 and json.loads(capsys.readouterr().out)["output_state"] == "error"


def test_a_dry_run_lists_who_would_be_tried_and_sends_and_writes_nothing(tmp_path, capsys) -> None:
    run, log_file = FakeRun(MANAGERS), tmp_path / "log"
    command = build_alert_command("daemon", "tmux broke", make_route(tmp_path), about="agent_systems_manager", detach=log_file)
    code = main(["--dry-run", *command[3:]], run=run)
    output = json.loads(capsys.readouterr().out)
    assert code == 0 and output["dry_run"] is True and run.tried == [] and not log_file.exists()
    assert output["planned_actions"] == ["message coordination_manager, starting it if it is parked or, if that fails, post on the scratchpad to nn-leader"]
