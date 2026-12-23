import json
import os
import subprocess

import pytest

from nn.named_agents.check_named_agents_remote_control import main, read_process_start

DEAD_PID = 2**22 + 1  # above Linux's largest PID


@pytest.fixture
def folders(tmp_path):
    config = tmp_path / "nn-agents.json"
    config.write_text(json.dumps({"agents": {"a_manager": {"github_account": "nn-claude"}, "b_manager": {}}}))
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    return config, sessions


def write_session(sessions, name, bridge, pid=None, start=None, file="1.json"):
    record = {
        "pid": pid or os.getpid(),
        "procStart": start or read_process_start(os.getpid()),
        "name": name,
        "tmux": f"{name}:@1.%1",
        "bridgeSessionId": bridge,
    }
    (sessions / file).write_text(json.dumps(record))


def check(folders, capsys, tmux="a_manager\nother\n", returncode=0, stderr=""):
    def run(command, **options):
        return subprocess.CompletedProcess(command, returncode, stdout=tmux, stderr=stderr)

    code = main([], *folders, run=run)
    return code, json.loads(capsys.readouterr().out)


def test_a_connected_agent_passes_and_a_stopped_one_is_ignored(folders, capsys):
    write_session(folders[1], "a_manager", "session_1")
    code, output = check(folders, capsys)
    assert (code, output["output_state"], output["connected"]) == (0, "all_connected", ["a_manager"])


@pytest.mark.parametrize("bridge, pid, start", [(None, None, None), ("session_1", DEAD_PID, None), ("session_1", None, "1")])
def test_a_null_link_or_an_ended_process_is_not_connected(folders, capsys, bridge, pid, start):
    write_session(folders[1], "a_manager", bridge, pid, start)
    code, output = check(folders, capsys)
    assert (code, output["not_connected"]) == (1, ["a_manager"])
    assert "python -m nn.named_agents.named_agent_park a_manager nn-claude --hand-off" in output["reasons"][0]
    assert "Run this check again first" in output["reasons"][0]


def test_an_agent_with_no_session_file_is_not_connected_and_a_half_written_file_is_skipped(folders, capsys):
    (folders[1] / "2.json").write_text("{")
    write_session(folders[1], "a_manager", "session_1")
    code, output = check(folders, capsys, tmux="a_manager\nb_manager\n")
    assert (code, output["connected"], output["not_connected"]) == (1, ["a_manager"], ["b_manager"])


@pytest.mark.parametrize("stderr", ["no server running on /tmp/tmux-1000/default", "error connecting to /tmp/tmux-1000/default (No such file or directory)"])
def test_no_tmux_server_means_nothing_is_running(folders, capsys, stderr):
    code, output = check(folders, capsys, tmux="", returncode=1, stderr=stderr)
    assert (code, output["connected"]) == (0, [])


def test_a_tmux_failure_is_an_error(folders, capsys):
    code, output = check(folders, capsys, tmux="", returncode=1, stderr="permission denied")
    assert (code, output["output_state"]) == (2, "error")


def test_a_missing_config_or_sessions_folder_is_an_error(folders, tmp_path, capsys):
    assert check((tmp_path / "none.json", folders[1]), capsys)[0] == 2
    assert check((folders[0], tmp_path / "none"), capsys)[0] == 2
