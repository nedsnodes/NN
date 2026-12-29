import json
import re
import subprocess

import pytest

from nn.agent_systems.named_agents.check_named_agents_remote_control import main

LIVE_PID, DEAD_PID = 42, 43
LIVE_START = "1234"


@pytest.fixture
def folders(tmp_path):
    config = tmp_path / "nn-agents.json"
    config.write_text(json.dumps({"agents": {"a_manager": {"github_account": "nn-claude"}, "b_manager": {}}}))
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    process = tmp_path / "proc" / str(LIVE_PID)
    process.mkdir(parents=True)
    fields = ["S", *["0"] * 18, LIVE_START, "0"]  # fields 3 onward of /proc/PID/stat; the start time is field 22
    (process / "stat").write_text(f"{LIVE_PID} (a (odd) name) {' '.join(fields)}")
    return config, sessions, tmp_path / "proc"


def write_session(sessions, name, bridge, pid=None, start=None, file="1.json"):
    record = {
        "pid": pid or LIVE_PID,
        "procStart": start or LIVE_START,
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
    advice = output["reasons"][0]
    first = re.search(r"\bcheck\b[^.]*\bagain\b", advice)
    then = ("journalctl --user -u nn-named-agents-reconnect-and-continue", "/remote-control", "named_agent_park a_manager nn-claude --hand-off")
    assert first and all(command in advice for command in then), advice
    places = [first.start(), *(advice.index(command) for command in then)]
    assert places == sorted(places), advice  # the hand-off, which ends the session, comes last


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


def test_an_agent_with_instructions_but_not_yet_in_the_config_is_checked(folders, capsys):
    (folders[0].parent / "new_manager__instructions.md").write_text("You are new_manager.")
    code, output = check(folders, capsys, tmux="new_manager\n")
    assert (code, output["not_connected"]) == (1, ["new_manager"])


@pytest.mark.parametrize("missing", [0, 1, 2])
def test_a_missing_config_sessions_folder_or_proc_is_an_error(folders, tmp_path, capsys, missing):
    changed = [*folders]
    changed[missing] = tmp_path / "none"
    code, output = check(changed, capsys)
    assert (code, output["output_state"]) == (2, "error")
