import json
import os
import subprocess

import pytest

from nn.named_agents import named_agent_start
from nn.named_agents.named_agent_start import (
    NamedAgentStartError,
    NamedAgentStartPaths,
    build_named_agent_claude_command,
    exec_named_agent_claude,
    main,
    start_named_agent,
)


@pytest.fixture
def paths(tmp_path):
    paths = NamedAgentStartPaths(
        worktrees_folder=tmp_path / "NN-worktrees",
        instructions_folder=tmp_path / "nn-agents",
        github_token_folder=tmp_path / "nedsnodes",
        claude_json=tmp_path / ".claude.json",
    )
    paths.worktree("nn-trial").mkdir(parents=True)
    paths.instructions_folder.mkdir()
    paths.instructions("nn-trial").write_text("You are nn-trial.")
    paths.github_token_folder.mkdir()
    paths.github_token("mac-claude").write_text("github_pat_secret\n")
    return paths


class RecordingRun:
    """Stands in for subprocess.run: records each command and answers with set return codes."""

    def __init__(self, has_session_returncode=1, new_session_returncode=0):
        self.commands = []
        self.returncodes = {"has-session": has_session_returncode, "new-session": new_session_returncode}

    def __call__(self, command, **options):
        self.commands.append(command)
        return subprocess.CompletedProcess(command, self.returncodes[command[1]], "", "tmux said no")


def test_claude_command_matches_the_launch_proven_live():
    assert build_named_agent_claude_command("nn-leader", "/i/nn-leader__instructions.md") == [
        "claude",
        "--remote-control=nn-leader",
        "--name=nn-leader",
        "--remote-control-session-name-prefix=nn-leader",
        "--append-system-prompt-file",
        "/i/nn-leader__instructions.md",
        (
            "Start up as nn-leader.\n\nThe text above this line came from named_agent_start's "
            "launch command; Ned did not type it."
        ),
    ]


def test_start_writes_presets_then_starts_tmux_running_this_module_inside(paths):
    run = RecordingRun()
    start_named_agent("nn-trial", "mac-claude", paths, run=run, python="/NN/.venv/bin/python")
    assert run.commands == [
        ["tmux", "has-session", "-t", "=nn-trial"],
        ["tmux", "new-session", "-d", "-s", "nn-trial", "-c", str(paths.worktree("nn-trial")),
         "-x", "200", "-y", "50",
         "/NN/.venv/bin/python", "-m", "nn.named_agents.named_agent_start", "--inside-tmux",
         "nn-trial", "mac-claude"],
    ]
    settings = json.loads(paths.claude_json.read_text())
    assert settings["projects"][str(paths.worktree("nn-trial").resolve())]["hasTrustDialogAccepted"]
    assert "github_pat_secret" not in " ".join(" ".join(command) for command in run.commands)


def test_missing_worktree_is_refused(paths):
    with pytest.raises(NamedAgentStartError, match="no worktree"):
        start_named_agent("nobody", "mac-claude", paths, run=RecordingRun())


def test_missing_instructions_are_refused(paths):
    paths.instructions("nn-trial").unlink()
    with pytest.raises(NamedAgentStartError, match="no instructions file"):
        start_named_agent("nn-trial", "mac-claude", paths, run=RecordingRun())


@pytest.mark.parametrize("token", ["", "\n", "  \n"])
def test_blank_token_is_refused(paths, token):
    paths.github_token("mac-claude").write_text(token)
    with pytest.raises(NamedAgentStartError, match="no token file"):
        start_named_agent("nn-trial", "mac-claude", paths, run=RecordingRun())


def test_missing_token_is_refused_before_tmux_or_claude_json_are_touched(paths):
    run = RecordingRun()
    with pytest.raises(NamedAgentStartError, match="no token file"):
        start_named_agent("nn-trial", "ubuntu-claude", paths, run=run)
    assert run.commands == []
    assert not paths.claude_json.exists()


def test_running_session_is_refused_without_writing_claude_json(paths):
    run = RecordingRun(has_session_returncode=0)
    with pytest.raises(NamedAgentStartError, match="already running"):
        start_named_agent("nn-trial", "mac-claude", paths, run=run)
    assert len(run.commands) == 1
    assert not paths.claude_json.exists()


def test_unreadable_claude_json_stops_the_launch_and_is_left_unchanged(paths):
    paths.claude_json.write_text("{broken")
    run = RecordingRun()
    with pytest.raises(NamedAgentStartError, match="holds the Claude Code login"):
        start_named_agent("nn-trial", "mac-claude", paths, run=run)
    assert paths.claude_json.read_text() == "{broken"
    assert [command[1] for command in run.commands] == ["has-session"]


def test_unwritable_claude_json_stops_the_launch(paths, monkeypatch):
    def failing_replace(source, target):
        raise PermissionError("read-only")

    monkeypatch.setattr(os, "replace", failing_replace)
    run = RecordingRun()
    with pytest.raises(NamedAgentStartError, match="could not write"):
        start_named_agent("nn-trial", "mac-claude", paths, run=run)
    assert [command[1] for command in run.commands] == ["has-session"]


def test_tmux_failure_is_reported(paths):
    with pytest.raises(NamedAgentStartError, match="tmux could not start session nn-trial: tmux said no"):
        start_named_agent("nn-trial", "mac-claude", paths, run=RecordingRun(new_session_returncode=1))


def test_inside_tmux_sets_token_and_demo_mode_then_execs_claude(paths):
    calls = []
    exec_named_agent_claude(
        "nn-trial", "mac-claude", paths, environment={"PATH": "/bin"},
        execvpe=lambda file, args, env: calls.append((file, args, env)),
    )
    [(file, args, env)] = calls
    assert file == "claude"
    assert args == build_named_agent_claude_command("nn-trial", paths.instructions("nn-trial"))
    assert env == {"PATH": "/bin", "GH_TOKEN": "github_pat_secret", "IS_DEMO": "1"}


@pytest.mark.parametrize("arguments", [[], ["nn-trial"], ["nn-trial", "mac-claude", "extra"]])
def test_main_prints_usage_for_wrong_argument_count(arguments, capsys):
    assert main(arguments) == 2
    assert "usage:" in capsys.readouterr().err


@pytest.mark.parametrize("name, account", [
    ("--help", "mac-claude"), ("", "mac-claude"), ("nn:trial", "mac-claude"), ("nn.trial", "mac-claude"),
    ("../nn-trial", "mac-claude"), ("nn-trial", "../mac-claude"), ("nn-trial", "mac claude"),
])
def test_main_refuses_a_name_or_account_that_is_not_a_plain_word(paths, capsys, name, account):
    assert main([name, account], paths) == 1
    assert "isn't a valid NAME or GITHUB_ACCOUNT" in capsys.readouterr().err


def test_main_reports_a_refusal_and_exits_1(paths, capsys):
    assert main(["nobody", "mac-claude"], paths) == 1
    assert "named_agent_start: no worktree" in capsys.readouterr().err


def test_main_starts_the_agent(paths, monkeypatch, capsys):
    run = RecordingRun()
    monkeypatch.setattr(named_agent_start, "start_named_agent",
                        lambda name, account, paths: start_named_agent(name, account, paths, run=run))
    assert main(["nn-trial", "mac-claude"], paths) == 0
    assert "started nn-trial in tmux" in capsys.readouterr().out
    assert run.commands[-1][1] == "new-session"


def test_main_inside_tmux_execs_claude(paths, monkeypatch):
    calls = []
    monkeypatch.setattr(named_agent_start, "exec_named_agent_claude",
                        lambda name, account, paths: exec_named_agent_claude(
                            name, account, paths, execvpe=lambda *call: calls.append(call)))
    assert main(["--inside-tmux", "nn-trial", "mac-claude"], paths) == 0
    assert calls[0][0] == "claude"
