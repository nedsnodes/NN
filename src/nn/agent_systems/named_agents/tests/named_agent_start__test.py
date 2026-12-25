import json
import os
import re
import subprocess
import sys
import uuid

import pytest

from nn.agent_systems.named_agents import named_agent_start
from nn.agent_systems.named_agents.named_agent_session_record import SessionPlan
from nn.agent_systems.named_agents.named_agent_start import (
    NamedAgentAlreadyRunningError,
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
        nn_gdocs_bin_folder=tmp_path / "nn-gdocs-venv" / "bin",
        github_app_folder=tmp_path / "github-apps",
        github_app_state_folder=tmp_path / "github-app-state",
        state_folder=tmp_path / "state",
        claude_projects_folder=tmp_path / "claude-projects",
    )
    paths.worktree("nn-trial").mkdir(parents=True)
    paths.instructions_folder.mkdir()
    paths.instructions("nn-trial").write_text("You are nn-trial.")
    paths.github_token_folder.mkdir()
    paths.github_token("mac-claude").write_text("github_pat_secret\n")
    return paths


class RecordingRun:
    """Stands in for subprocess.run: records each command and answers with set return codes.

    git config reads answer "unset" (exit 1) and writes succeed; gh api user answers as mac-claude."""

    def __init__(self, has_session_returncode=1, new_session_returncode=0, error=None, gh_login="mac-claude"):
        self.commands = []
        self.environments = []
        self.returncodes = {"has-session": has_session_returncode, "new-session": new_session_returncode}
        self.error = error
        self.gh_login = gh_login

    def __call__(self, command, **options):
        self.commands.append(command)
        self.environments.append(options.get("env"))
        if self.error:
            raise self.error
        if command[0] == "gh":
            return subprocess.CompletedProcess(command, 0, json.dumps({"login": self.gh_login, "id": 42}), "")
        if command[0].endswith("nn-gdocs"):
            return subprocess.CompletedProcess(command, 1, "", "offline in tests")
        if command[0] == "git":
            is_read = "--get" in command
            return subprocess.CompletedProcess(command, 1 if is_read else 0, "", "")
        return subprocess.CompletedProcess(command, self.returncodes[command[1]], "", "tmux said no\nsecond line")

    def tmux_commands(self):
        return [command for command in self.commands if command[0] == "tmux"]


def recorded_session(paths):
    return json.loads(paths.session_record("nn-trial").read_text())


def test_claude_command_matches_the_launch_proven_live():
    assert build_named_agent_claude_command("nn-leader", "/i/nn-leader__instructions.md") == [
        "claude",
        "--remote-control=nn-leader",
        "--name=nn-leader",
        "--remote-control-session-name-prefix=nn-leader",
        "--append-system-prompt-file",
        "/i/nn-leader__instructions.md",
        ("Start up as nn-leader.\n\nThe text above this line came from named_agent_start's launch command; the user did not type it."),
    ]


def test_start_writes_presets_then_starts_tmux_running_this_module_inside(paths):
    run = RecordingRun()
    start_named_agent("nn-trial", "mac-claude", paths, run=run, python="/NN/.venv/bin/python")
    assert run.tmux_commands() == [
        ["tmux", "has-session", "-t", "=nn-trial"],
        [
            "tmux",
            "new-session",
            "-d",
            "-s",
            "nn-trial",
            "-c",
            str(paths.worktree("nn-trial")),
            "-x",
            "200",
            "-y",
            "50",
            "/NN/.venv/bin/python",
            "-m",
            "nn.agent_systems.named_agents.named_agent_start",
            "--inside-tmux",
            "nn-trial",
            "mac-claude",
            "--session-id",
            recorded_session(paths)["session_id"],
        ],
    ]
    settings = json.loads(paths.claude_json.read_text())
    assert settings["projects"][str(paths.worktree("nn-trial").resolve())]["hasTrustDialogAccepted"]
    assert "github_pat_secret" not in " ".join(" ".join(command) for command in run.commands)
    worktree = str(paths.worktree("nn-trial"))
    assert ["git", "-C", worktree, "config", "--worktree", "user.name", "mac-claude"] in run.commands
    assert ["git", "-C", worktree, "config", "--worktree", "user.email", "42+mac-claude@users.noreply.github.com"] in run.commands
    [gh_environment] = [env for command, env in zip(run.commands, run.environments) if command[0] == "gh"]
    assert gh_environment["GH_TOKEN"] == "github_pat_secret"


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
    with pytest.raises(NamedAgentAlreadyRunningError, match="already running"):
        start_named_agent("nn-trial", "mac-claude", paths, run=run)
    assert len(run.commands) == 1
    assert not paths.claude_json.exists()


def test_unreadable_claude_json_stops_the_launch_and_is_left_unchanged(paths):
    paths.claude_json.write_text("{broken")
    run = RecordingRun()
    with pytest.raises(NamedAgentStartError, match="holds the Claude Code login"):
        start_named_agent("nn-trial", "mac-claude", paths, run=run)
    assert paths.claude_json.read_text() == "{broken"
    assert [command[1] for command in run.tmux_commands()] == ["has-session"]


def test_unwritable_claude_json_stops_the_launch(paths, monkeypatch):
    def failing_replace(source, target):
        raise PermissionError("read-only")

    monkeypatch.setattr(os, "replace", failing_replace)
    run = RecordingRun()
    with pytest.raises(NamedAgentStartError, match="could not write"):
        start_named_agent("nn-trial", "mac-claude", paths, run=run)
    assert [command[1] for command in run.tmux_commands()] == ["has-session"]


def test_tmux_failure_is_reported(paths):
    with pytest.raises(NamedAgentStartError, match="tmux could not start session nn-trial: tmux said no") as error:
        start_named_agent("nn-trial", "mac-claude", paths, run=RecordingRun(new_session_returncode=1))
    assert error.value.presets_written is True


@pytest.mark.parametrize("name, account", [("nn:trial", "mac-claude"), ("nn-trial", "../mac-claude")])
def test_start_refuses_a_name_or_account_that_is_not_a_plain_word(paths, name, account):
    run = RecordingRun()
    with pytest.raises(NamedAgentStartError, match="isn't a valid NAME or GITHUB_ACCOUNT"):
        start_named_agent(name, account, paths, run=run)
    assert run.commands == []


def test_inside_tmux_sets_token_and_demo_mode_then_execs_claude(paths):
    calls = []
    exec_named_agent_claude(
        "nn-trial",
        "mac-claude",
        paths,
        environment={"PATH": "/bin"},
        execvpe=lambda file, args, env: calls.append((file, args, env)),
        run=RecordingRun(),
    )
    [(file, args, env)] = calls
    assert file == "claude"
    plain = build_named_agent_claude_command("nn-trial", paths.instructions("nn-trial"))
    assert args[:-1] == plain[:-1]
    assert args[-1].startswith("Start up as nn-trial.\n")
    assert args[-1].endswith("\nThe text above this line came from named_agent_start's launch command; the user did not type it.")
    assert "- gh api user --jq .login: mac-claude (matches)" in args[-1]
    assert env == {"PATH": "/bin", "GH_TOKEN": "github_pat_secret", "IS_DEMO": "1"}


def test_inside_tmux_falls_back_to_the_plain_prompt_when_the_preload_crashes(paths, monkeypatch):
    def crash(*_args, **_options):
        raise RuntimeError("boom")

    monkeypatch.setattr("nn.agent_systems.named_agents.named_agent_start_context.build_named_agent_start_context", crash)
    calls = []
    exec_named_agent_claude("nn-trial", "mac-claude", paths, environment={}, execvpe=lambda *call: calls.append(call), run=RecordingRun())
    assert calls[0][1] == build_named_agent_claude_command("nn-trial", paths.instructions("nn-trial"))


def test_a_resumed_session_still_learns_that_it_crashed_when_the_preload_crashes(paths, monkeypatch):
    def crash(*_args, **_options):
        raise RuntimeError("boom")

    monkeypatch.setattr("nn.agent_systems.named_agents.named_agent_start_context.build_named_agent_start_context", crash)
    calls = []
    session = SessionPlan(CRASHED_ID, is_resume=True)
    exec_named_agent_claude("nn-trial", "mac-claude", paths, environment={}, execvpe=lambda *call: calls.append(call), run=RecordingRun(), session=session)
    prompt = calls[0][1][-1]
    assert "named_agent_start restarted it" in prompt and "Not preloaded." in prompt and "Start up as" not in prompt


EXIT_CODE_FOR_OUTPUT_STATE = {"started": 0, "already_running": 1, "error": 2}


def run_main(capsys, arguments, paths, run):
    """Run main and check the contract every call keeps: one JSON object on stdout whose
    output_state agrees with the exit code, and every stderr line starting with the tool's name."""
    code = main(arguments, paths, run=run)
    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert code == EXIT_CODE_FOR_OUTPUT_STATE[output["output_state"]]
    assert all(line.startswith("named_agent_start: ") for line in captured.err.splitlines())
    assert "github_pat_secret" not in captured.out + captured.err
    return code, output, captured.err


@pytest.mark.parametrize("arguments", [[], ["nn-trial"], ["nn-trial", "mac-claude", "extra"], ["nn-trial", "mac-claude", "--x"]])
def test_main_usage_error_prints_nothing_on_stdout_and_exits_2(arguments, paths, capsys):
    run = RecordingRun()
    with pytest.raises(SystemExit) as exit_info:
        main(arguments, paths, run=run)
    captured = capsys.readouterr()
    assert exit_info.value.code == 2
    assert captured.out == ""
    assert captured.err.startswith("usage: uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start")
    assert captured.err.splitlines()[-1].startswith("named_agent_start: error: ")
    assert run.commands == []


@pytest.mark.parametrize(
    "name, account",
    [
        ("", "mac-claude"),
        ("nn:trial", "mac-claude"),
        ("nn.trial", "mac-claude"),
        ("../nn-trial", "mac-claude"),
        ("nn-trial", "../mac-claude"),
        ("nn-trial", "mac claude"),
    ],
)
def test_main_refuses_a_name_or_account_that_is_not_a_plain_word_as_a_usage_error(paths, capsys, name, account):
    run = RecordingRun()
    with pytest.raises(SystemExit) as exit_info:
        main([name, account], paths, run=run)
    captured = capsys.readouterr()
    assert exit_info.value.code == 2
    assert captured.out == ""
    assert "isn't a valid NAME or GITHUB_ACCOUNT" in captured.err
    assert run.commands == []
    assert not paths.claude_json.exists()


@pytest.mark.parametrize("flag", ["--help", "-h"])
def test_main_help_prints_the_exit_question_on_stdout_and_exits_0(flag, paths, capsys):
    with pytest.raises(SystemExit) as exit_info:
        main([flag], paths, run=RecordingRun())
    captured = capsys.readouterr()
    assert exit_info.value.code == 0
    assert "Exit 0 if the named agent started" in " ".join(captured.out.split())
    assert "--dry-run" in captured.out
    assert captured.err == ""


def test_main_missing_worktree_is_an_error_exit_2(paths, capsys):
    code, output, err = run_main(capsys, ["nobody", "mac-claude"], paths, RecordingRun())
    assert code == 2
    assert output["output_state"] == "error" and output["changed"] is False
    assert output["name"] == "nobody" and output["account"] == "mac-claude"
    assert output["reasons"][0].startswith("no worktree")
    assert err.startswith("named_agent_start: error: no worktree")


def test_main_missing_token_is_an_error_exit_2(paths, capsys):
    code, output, _ = run_main(capsys, ["nn-trial", "ubuntu-claude"], paths, RecordingRun())
    assert code == 2 and "no token file" in output["reasons"][0]


def test_main_unwritable_claude_json_is_an_error_exit_2(paths, monkeypatch, capsys):
    def failing_replace(source, target):
        raise PermissionError("read-only")

    monkeypatch.setattr(os, "replace", failing_replace)
    code, output, _ = run_main(capsys, ["nn-trial", "mac-claude"], paths, RecordingRun())
    assert code == 2 and "could not write" in output["reasons"][0]


def test_main_tmux_failure_is_an_error_exit_2_and_says_the_presets_were_written(paths, capsys):
    code, output, err = run_main(capsys, ["nn-trial", "mac-claude"], paths, RecordingRun(new_session_returncode=1))
    assert code == 2
    assert output["changed"] is True and output["presets_written"] is True
    assert "tmux could not start session nn-trial" in output["reasons"][0]
    assert err == "named_agent_start: error: tmux could not start session nn-trial: tmux said no second line\n"


def test_main_moves_the_worktree_before_tmux_and_says_so_even_if_tmux_fails(paths, monkeypatch, capsys):
    run = RecordingRun(new_session_returncode=1)
    run_main(capsys, ["nn-trial", "mac-claude"], paths, run)  # writes the git author and the presets, so only the move changes anything below
    commands_before_move = []

    def move(worktree, move_run):
        assert worktree == paths.worktree("nn-trial") and move_run is run
        commands_before_move.extend(run.tmux_commands())
        return True

    monkeypatch.setattr(named_agent_start, "refresh_named_agent_worktree", move)
    run.commands.clear()
    code, output, _ = run_main(capsys, ["nn-trial", "mac-claude"], paths, run)
    assert code == 2 and output["changed"] is True and output["worktree_refreshed"] is True
    assert [command[1] for command in commands_before_move] == ["has-session"]


def test_main_running_session_is_already_running_exit_1(paths, capsys):
    code, output, err = run_main(capsys, ["nn-trial", "mac-claude"], paths, RecordingRun(has_session_returncode=0))
    assert code == 1
    assert output["output_state"] == "already_running" and output["changed"] is False
    assert "tmux attach -t nn-trial" in output["reasons"][0]
    assert err.startswith("named_agent_start: already_running: tmux session nn-trial is already running")
    assert not paths.claude_json.exists()


def test_main_starts_the_agent(paths, capsys):
    run = RecordingRun()
    code, output, err = run_main(capsys, ["nn-trial", "mac-claude"], paths, run)
    assert code == 0
    assert output["output_state"] == "started"
    assert output["name"] == "nn-trial" and output["account"] == "mac-claude"
    assert output["worktree"] == str(paths.worktree("nn-trial"))
    assert output["dry_run"] is False and output["changed"] is True and output["presets_written"] is True
    assert output["git_author_written"] is True
    assert output["worktree_refreshed"] is False  # RecordingRun's worktree is on a branch
    assert output["tmux_command"] == run.commands[-1]
    assert "tmux attach -t nn-trial" in output["watch"]
    assert err == ""
    assert run.commands[-1][1] == "new-session"


def test_main_without_tmux_is_an_error_exit_2_that_wrote_nothing(paths, capsys):
    run = RecordingRun(error=FileNotFoundError(2, "No such file", "tmux"))
    code, output, _ = run_main(capsys, ["nn-trial", "mac-claude"], paths, run)
    assert code == 2 and output["changed"] is False
    assert output["reasons"][0].startswith("tmux is not on PATH, so nothing was written or started")
    assert not paths.claude_json.exists()


def test_main_catches_an_unexpected_exception_and_exits_2(paths, capsys):
    error = RuntimeError("something nobody planned for")
    code, output, err = run_main(capsys, ["nn-trial", "mac-claude"], paths, RecordingRun(error=error))
    assert code == 2
    assert output["output_state"] == "error" and output["changed"] is None and output["presets_written"] is None
    assert output["reasons"][0].startswith("unexpected RuntimeError: something nobody planned for")
    assert "tmux has-session -t =nn-trial" in output["reasons"][0]
    assert len(err.splitlines()) == 1 and err.startswith("named_agent_start: error: unexpected")


def test_dry_run_unexpected_exception_reports_nothing_changed(paths, capsys):
    error = RuntimeError("something nobody planned for")
    run = RecordingRun(error=error)
    code, output, err = run_main(capsys, ["nn-trial", "mac-claude", "--dry-run"], paths, run)
    assert code == 2
    assert output["output_state"] == "error" and output["dry_run"] is True and output["changed"] is False
    assert output["presets_written"] is False
    assert output["reasons"][0].startswith("unexpected RuntimeError: something nobody planned for")
    assert "nothing was written or started" in output["reasons"][0]
    assert "tmux has-session" not in output["reasons"][0]
    assert len(err.splitlines()) == 1 and err.startswith("named_agent_start: error: unexpected")
    assert not paths.claude_json.exists()


def test_dry_run_checks_everything_writes_nothing_and_starts_nothing(paths, capsys):
    run = RecordingRun()
    code, output, err = run_main(capsys, ["nn-trial", "mac-claude", "--dry-run"], paths, run)
    assert code == 0
    assert output["output_state"] == "started"
    assert output["dry_run"] is True and output["changed"] is True
    assert output["presets_written"] is False and output["presets_needed"] is True
    assert output["git_author_written"] is False and output["git_author_needed"] is True
    assert not any(command[0] == "git" and "--get" not in command for command in run.commands)
    assert "watch" not in output
    assert [command[1] for command in run.tmux_commands()] == ["has-session"]
    assert not paths.claude_json.exists()
    session = SessionPlan(output["session_id"])
    assert output["tmux_command"] == named_agent_start.build_named_agent_tmux_command("nn-trial", "mac-claude", paths, sys.executable, session)
    assert not paths.session_record("nn-trial").exists()
    assert len(output["planned_actions"]) == 4
    assert err == ""


def test_dry_run_with_presets_already_written_plans_only_the_tmux_session(paths, capsys):
    run_main(capsys, ["nn-trial", "mac-claude"], paths, RecordingRun())
    before = paths.claude_json.read_bytes()
    code, output, _ = run_main(capsys, ["nn-trial", "mac-claude", "--dry-run"], paths, RecordingRun())
    assert code == 0 and output["presets_needed"] is False
    assert output["planned_actions"] == [
        f"set the git author of {paths.worktree('nn-trial')} to mac-claude",
        f"move {paths.worktree('nn-trial')} to origin/main if it is detached, clean and has no commit origin/main lacks",
        f"start tmux session nn-trial running claude in {paths.worktree('nn-trial')}",
    ]
    assert paths.claude_json.read_bytes() == before


def test_dry_run_exits_as_the_real_run_would(paths, capsys):
    code, output, _ = run_main(capsys, ["nn-trial", "mac-claude", "--dry-run"], paths, RecordingRun(has_session_returncode=0))
    assert code == 1 and output["output_state"] == "already_running" and output["dry_run"] is True
    paths.claude_json.write_text("{broken")
    code, output, _ = run_main(capsys, ["nn-trial", "mac-claude", "--dry-run"], paths, RecordingRun())
    assert code == 2 and "holds the Claude Code login" in output["reasons"][0]
    assert paths.claude_json.read_text() == "{broken"


def test_main_inside_tmux_execs_claude_and_prints_nothing(paths, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(
        named_agent_start,
        "exec_named_agent_claude",
        lambda name, account, paths, session: exec_named_agent_claude(
            name, account, paths, session=session, execvpe=lambda *call: calls.append(call), run=RecordingRun()
        ),
    )
    assert main(["--inside-tmux", "nn-trial", "mac-claude", "--session-id", "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8"], paths, run=RecordingRun()) == 0
    assert calls[0][0] == "claude"
    assert capsys.readouterr().out == ""


def test_module_help_runs_as_a_process_and_exits_0():
    done = subprocess.run(
        [sys.executable, "-m", "nn.agent_systems.named_agents.named_agent_start", "--help"],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0
    assert done.stdout.startswith("usage: uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start")
    assert done.stderr == ""


@pytest.mark.parametrize("helper", ["claude_json_folder_trust_and_onboarding_presets_write", "named_agent_session_record", "named_agent_worktree_refresh"])
def test_running_a_helper_directly_refuses_with_exit_2_and_names_the_tool(helper):
    done = subprocess.run(
        [sys.executable, "-m", f"nn.agent_systems.named_agents.{helper}"],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 2
    assert done.stdout == ""
    assert done.stderr == (
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )


def test_token_for_another_account_stops_the_launch_before_presets_or_tmux(paths):
    run = RecordingRun(gh_login="ubuntu-claude")
    with pytest.raises(NamedAgentStartError, match="signs in as 'ubuntu-claude', not mac-claude") as error:
        start_named_agent("nn-trial", "mac-claude", paths, run=run)
    assert "no agent was started" in str(error.value)
    assert [command[1] for command in run.tmux_commands()] == ["has-session"]
    assert not paths.claude_json.exists()


def test_main_tmux_failure_after_git_author_says_the_author_was_written(paths, capsys):
    code, output, _ = run_main(capsys, ["nn-trial", "mac-claude"], paths, RecordingRun(new_session_returncode=1))
    assert code == 2 and output["git_author_written"] is True


@pytest.mark.parametrize(
    "config, expected",
    [
        (json.dumps({"folder_id": "FOLDER", "scratchpad_id": "S"}), "FOLDER"),
        (None, None),
        ("{broken", None),
        ("[]", None),
        (json.dumps({"folder_id": ""}), None),
    ],
)
def test_inside_tmux_sets_the_default_drive_folder_from_nn_agents_json(paths, capsys, config, expected):
    if config is not None:
        (paths.instructions_folder / "nn-agents.json").write_text(config)
    calls = []
    exec_named_agent_claude("nn-trial", "mac-claude", paths, environment={}, execvpe=lambda file, args, env: calls.append(env), run=RecordingRun())
    assert calls[0].get("NN_GDOCS_DEFAULT_FOLDER") == expected
    err = capsys.readouterr().err
    assert (err.startswith("named_agent_start: ") and "NN_GDOCS_DEFAULT_FOLDER not set" in err) == (config is not None and expected is None)


def test_inside_tmux_puts_the_nn_gdocs_bin_folder_first_on_path_when_it_exists(paths):
    calls = []
    exec_named_agent_claude(
        "nn-trial", "mac-claude", paths, environment={"PATH": "/bin"}, execvpe=lambda file, args, env: calls.append(env), run=RecordingRun()
    )
    assert calls[-1]["PATH"] == "/bin"
    paths.nn_gdocs_bin_folder.mkdir(parents=True)
    exec_named_agent_claude(
        "nn-trial", "mac-claude", paths, environment={"PATH": "/bin"}, execvpe=lambda file, args, env: calls.append(env), run=RecordingRun()
    )
    assert calls[-1]["PATH"] == f"{paths.nn_gdocs_bin_folder}:/bin"


def give_nn_trial_an_app(paths, switched=True):
    paths.github_app_folder.mkdir()
    for suffix in (".pem", ".json"):
        (paths.github_app_folder / f"nn-trial{suffix}").write_text("x")
    config = {"folder_id": "F", "scratchpad_id": "S", "agents": {"nn-trial": {"github_account": "mac-claude", "github_app": switched}}}
    (paths.instructions_folder / "nn-agents.json").write_text(json.dumps(config))


def test_an_agent_not_switched_to_its_app_keeps_the_family_git_author(paths, monkeypatch):
    give_nn_trial_an_app(paths, switched=False)
    monkeypatch.setattr(named_agent_start, "prepare_named_agent_github_app", lambda *args, **options: pytest.fail("not switched"))
    run = RecordingRun()
    start_named_agent("nn-trial", "mac-claude", paths, run=run, python="py")
    assert [command for command in run.commands if command[0] == "git"]


def test_a_switched_agent_without_its_app_key_starts_nothing(paths):
    give_nn_trial_an_app(paths)
    (paths.github_app_folder / "nn-trial.pem").unlink()
    run = RecordingRun()
    with pytest.raises(NamedAgentStartError, match="lacks nn-trial.pem or nn-trial.json"):
        start_named_agent("nn-trial", "mac-claude", paths, run=run, python="py")
    assert not [command for command in run.commands if "new-session" in command]


def test_an_agent_with_an_app_key_gets_the_app_instead_of_the_family_git_author(paths, monkeypatch):
    give_nn_trial_an_app(paths)
    prepared = []
    monkeypatch.setattr(named_agent_start, "prepare_named_agent_github_app", lambda *args, **options: prepared.append(args[:2]) or True)
    run = RecordingRun()
    result = start_named_agent("nn-trial", "mac-claude", paths, run=run, python="py")
    assert prepared == [("nn-trial", "nn-trial")] and result.git_author_written is True
    assert not [command for command in run.commands if command[0] == "git" and "config" in command]  # no worktree git author as mac-claude


def test_a_failed_app_setup_starts_nothing(paths, monkeypatch):
    give_nn_trial_an_app(paths)

    def fail(*_args, **_options):
        raise named_agent_start.NamedAgentGitHubAppError("couldn't mint a token for the GitHub App nn-trial: no key.")

    monkeypatch.setattr(named_agent_start, "prepare_named_agent_github_app", fail)
    run = RecordingRun()
    with pytest.raises(NamedAgentStartError, match=r"no key\. No shim, bot user or preset was written \(at most a cached token\) and no agent was started\."):
        start_named_agent("nn-trial", "mac-claude", paths, run=run, python="py")
    assert not [command for command in run.commands if "new-session" in command]


def test_inside_tmux_an_app_session_gets_no_token_and_checks_the_app(paths):
    give_nn_trial_an_app(paths)
    identity = paths.github_app_state_folder / "nn-trial" / "identity.json"
    identity.parent.mkdir(parents=True)
    identity.write_text(json.dumps({"role": "nn-trial", "bot_user_id": 7}))
    calls = []
    exec_named_agent_claude(
        "nn-trial", "mac-claude", paths, environment={"PATH": "/bin"}, execvpe=lambda file, args, env: calls.append((args, env)), run=RecordingRun()
    )
    [(args, env)] = calls
    assert "GH_TOKEN" not in env and env["NN_GITHUB_APP"] == "nn-trial" and env["GIT_AUTHOR_NAME"] == "nn-trial[bot]"
    assert env["PATH"].startswith(str(paths.github_app_state_folder / "nn-trial" / "bin"))
    assert "- gh api installation/repositories: not checked" in args[-1] and "gh api user" not in args[-1]


def test_inside_tmux_an_app_without_a_recorded_bot_user_falls_back_to_the_token(paths, capsys):
    give_nn_trial_an_app(paths)
    calls = []
    exec_named_agent_claude("nn-trial", "mac-claude", paths, environment={}, execvpe=lambda file, args, env: calls.append(env), run=RecordingRun())
    assert calls[0]["GH_TOKEN"] == "github_pat_secret" and "NN_GITHUB_APP" not in calls[0]
    assert "nn-trial's App nn-trial has no recorded bot user, so this session uses mac-claude's token" in capsys.readouterr().err


def test_inside_tmux_a_switch_that_broke_after_start_falls_back_to_the_token(paths, capsys):
    give_nn_trial_an_app(paths)
    (paths.github_app_folder / "nn-trial.pem").unlink()  # removed between the outer start and the run inside tmux
    calls = []
    exec_named_agent_claude("nn-trial", "mac-claude", paths, environment={}, execvpe=lambda file, args, env: calls.append(env), run=RecordingRun())
    assert calls[0]["GH_TOKEN"] == "github_pat_secret" and "NN_GITHUB_APP" not in calls[0]
    assert "lacks nn-trial.pem or nn-trial.json" in capsys.readouterr().err


def test_dry_run_of_a_switched_agent_plans_the_app_setup(paths, monkeypatch, capsys):
    give_nn_trial_an_app(paths)
    monkeypatch.setattr(named_agent_start, "prepare_named_agent_github_app", lambda *args, **options: True)
    main(["nn-trial", "mac-claude", "--dry-run"], paths=paths, run=RecordingRun())
    out = json.loads(capsys.readouterr().out)
    assert out["planned_actions"][0] == "write nn-trial's gh shim and record nn-trial's bot user"
    assert out["github_app_role"] == "nn-trial"


def test_a_broken_first_prompt_file_stops_the_launch_before_anything_is_written(paths, monkeypatch, tmp_path):
    monkeypatch.setattr(named_agent_start, "NAMED_AGENT_FIRST_PROMPT_OPENING_FILE", tmp_path / "missing__prompt.md")
    run = RecordingRun()
    with pytest.raises(NamedAgentStartError, match="missing__prompt.md"):
        start_named_agent("nn-trial", "mac-claude", paths, run=run)
    assert run.commands == []
    assert not paths.claude_json.exists()


CRASHED_ID = "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8"


def record_crashed_session(paths, *, resumed_at=None, last_write=10_000, transcript=True):
    paths.state_folder.mkdir(exist_ok=True)
    paths.session_record("nn-trial").write_text(json.dumps({"session_id": CRASHED_ID, "resumed_at": resumed_at}))
    file = paths.claude_projects_folder / "-home-NN-worktrees-nn-trial" / f"{CRASHED_ID}.jsonl"
    if transcript:
        file.parent.mkdir(parents=True)
        file.write_text("{}")
        os.utime(file, (last_write, last_write))
    return file


def test_a_crashed_session_is_resumed_without_moving_the_worktree(paths, monkeypatch):
    record_crashed_session(paths)
    monkeypatch.setattr(named_agent_start, "refresh_named_agent_worktree", lambda *_: pytest.fail("moved the worktree under a resumed session"))
    run = RecordingRun()
    result = start_named_agent("nn-trial", "mac-claude", paths, run=run)
    assert result.session.is_resume and run.tmux_commands()[-1][-2:] == ["--resume", CRASHED_ID]
    assert recorded_session(paths)["session_id"] == CRASHED_ID and recorded_session(paths)["resumed_at"] > 0


@pytest.mark.parametrize(
    "record",
    [
        "not json",
        "[]",
        "{}",
        '{"session_id": "../../etc"}',
        '{"session_id": 5}',
        '{"session_id": null}',
        f'{{"session_id": "{CRASHED_ID}", "resumed_at": 1{"0" * 400}}}',
    ],
)
def test_an_unusable_session_record_starts_a_new_session(paths, record):
    paths.state_folder.mkdir()
    paths.session_record("nn-trial").write_text(record)
    assert not start_named_agent("nn-trial", "mac-claude", paths, run=RecordingRun()).session.is_resume


def test_a_forked_copy_of_the_transcript_does_not_hide_the_session_s_own(paths):
    own = record_crashed_session(paths, resumed_at=10_000, last_write=20_000)
    for folder in ("-a-fork", "-z-fork"):
        copy = paths.claude_projects_folder / folder / own.name
        copy.parent.mkdir()
        copy.write_text("{}")
        os.utime(copy, (10_001, 10_001))
    assert start_named_agent("nn-trial", "mac-claude", paths, run=RecordingRun()).session.is_resume


def test_a_crashed_session_without_a_transcript_starts_a_new_session(paths):
    record_crashed_session(paths, transcript=False)
    session = start_named_agent("nn-trial", "mac-claude", paths, run=RecordingRun()).session
    assert not session.is_resume and session.session_id != CRASHED_ID


def test_fresh_ignores_a_crashed_session(paths, capsys):
    record_crashed_session(paths)
    assert main(["nn-trial", "mac-claude", "--fresh"], paths=paths, run=RecordingRun()) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["resumed"] is False and output["session_id"] == recorded_session(paths)["session_id"] != CRASHED_ID


@pytest.mark.parametrize(("lived_s", "is_resume"), [(-5, False), (599, False), (600, True)])
def test_a_resumed_session_that_soon_died_is_not_resumed_again(paths, lived_s, is_resume):
    transcript = record_crashed_session(paths, resumed_at=10_000, last_write=10_000 + lived_s)
    run = RecordingRun()
    session = start_named_agent("nn-trial", "mac-claude", paths, run=run).session
    assert session.is_resume is is_resume
    if not is_resume:
        assert run.tmux_commands()[-1][-4:] == ["--session-id", session.session_id, "--crashed-transcript", str(transcript)]


def test_a_failed_tmux_start_keeps_the_crashed_session_for_the_next_try(paths):
    record_crashed_session(paths)
    with pytest.raises(NamedAgentStartError):
        start_named_agent("nn-trial", "mac-claude", paths, run=RecordingRun(new_session_returncode=1))
    assert recorded_session(paths) == {"session_id": CRASHED_ID, "resumed_at": None}


def test_a_session_that_cannot_be_recorded_still_starts(paths, capsys):
    paths.state_folder.write_text("a file where the folder should be")
    code, output, _ = run_main(capsys, ["nn-trial", "mac-claude"], paths, RecordingRun())
    assert code == 0 and output["output_state"] == "started"
    assert f"Delete {paths.session_record('nn-trial')}" in output["warnings"][0]


def test_dry_run_plans_a_resume_and_writes_no_record(paths, capsys):
    record_crashed_session(paths)
    before = recorded_session(paths)
    assert main(["nn-trial", "mac-claude", "--dry-run"], paths=paths, run=RecordingRun()) == 0
    planned = json.loads(capsys.readouterr().out)["planned_actions"]
    assert f"resuming crashed session {CRASHED_ID}" in planned[-1] and not any("origin/main" in action for action in planned)
    assert recorded_session(paths) == before


@pytest.mark.parametrize(
    ("arguments", "flag", "in_prompt"),
    [
        (["--resume", CRASHED_ID], f"--resume={CRASHED_ID}", "named_agent_start restarted it"),
        (["--session-id", CRASHED_ID, "--crashed-transcript", "/t/old.jsonl"], f"--session-id={CRASHED_ID}", "/t/old.jsonl"),
        (["--session-id", CRASHED_ID, "--previous_transcript", "gone.jsonl"], f"--session-id={CRASHED_ID}", "Search its transcript, gone.jsonl"),
        (["--session-id", CRASHED_ID], f"--session-id={CRASHED_ID}", "Start up as nn-trial."),
    ],
)
def test_inside_tmux_passes_the_session_and_its_prompt_to_claude(paths, monkeypatch, tmp_path, arguments, flag, in_prompt):
    monkeypatch.chdir(tmp_path)
    calls = []
    real = exec_named_agent_claude
    monkeypatch.setattr(
        named_agent_start,
        "exec_named_agent_claude",
        lambda *args, session: real(*args, environment={}, execvpe=lambda *call: calls.append(call), run=RecordingRun(), session=session),
    )
    assert main(["--inside-tmux", "nn-trial", "mac-claude", *arguments], paths=paths) == 0
    [(_, command, _)] = calls
    assert flag in command and in_prompt in command[-1]
    assert ("--system-prompt-snapshot=off" in command) is ("--resume" in arguments)
    assert ("## Your handoff doc" in command[-1]) is ("--resume" not in arguments)


@pytest.mark.parametrize("preload_fails", [False, True])
def test_after_a_hand_off_the_first_prompt_points_to_the_previous_dialog(paths, monkeypatch, tmp_path, preload_fails):
    transcript = tmp_path / "old.jsonl"
    transcript.write_text(json.dumps({"type": "user", "message": {"content": "Keep the name."}, "origin": {"kind": "human"}}))
    if preload_fails:
        monkeypatch.setattr(named_agent_start, "build_named_agent_start_context_or_none", lambda *args, **options: None)
    calls = []
    session = SessionPlan(CRASHED_ID, previous_transcript=transcript)
    exec_named_agent_claude("nn-trial", "mac-claude", paths, environment={}, execvpe=lambda *call: calls.append(call), run=RecordingRun(), session=session)
    prompt = calls[0][1][-1]
    dialog_file = paths.previous_dialog("nn-trial")
    assert prompt.startswith("Start up as nn-trial.") and prompt.count(str(dialog_file)) == 1
    assert "Keep the name." in dialog_file.read_text() and "Keep the name." not in prompt


# --- The promises in section 2 of agent_systems__contract, through the functions that it names.

NAME, ACCOUNT, TOKEN = "trial", "test-account", "github_pat_test_secret"
SCRATCHPAD_ID, HANDOFF_ID = "SCRATCHPAD", "HANDOFF"
CURSOR = "[2026-12-08 15:50 PST — agy → trial]"
OLD_ID = "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8"
NEW_ID = "11111111-2222-4333-8444-555555555555"
FIELDS = {"output_state", "name", "account", "worktree", "dry_run", "changed", "reasons", "warnings"}


@pytest.fixture
def start(box, capsys):
    """Runs the command and returns its exit code, its JSON object and its stderr."""

    def run_main(*options):
        code = main([NAME, ACCOUNT, *options], box.start_paths, run=box.run)
        printed = capsys.readouterr()
        output = json.loads(printed.out)
        assert FIELDS <= output.keys()
        assert (output["name"], output["account"], output["worktree"]) == (NAME, ACCOUNT, str(box.worktree))
        assert output["dry_run"] is ("--dry-run" in options)
        assert TOKEN not in printed.out + printed.err
        return code, output, printed.err

    return run_main


def answer(match, returncode=1, stdout="", stderr="it failed", error=None):
    """A program that fails, or answers in its own way, when match(command) is true."""

    def respond(command):
        if not match(command):
            return None
        if error:
            raise error
        return subprocess.CompletedProcess(command, returncode, stdout, stderr)

    return respond


def crash(box, *, resumed_at=None, written_at=10_000, text="{}\n"):
    """The last session ended without named_agent_park."""
    box.record.write_text(json.dumps({"session_id": OLD_ID, "resumed_at": resumed_at}))
    return box.write_transcript(OLD_ID, written_at=written_at, text=text)


def is_new_session(command):
    return command[:2] == ["tmux", "new-session"]


def is_gh(command):
    return command[0] == "gh"


def is_gdocs(command):
    return command[0].endswith("nn-gdocs")


# --- the results


def test_a_start_reports_the_session_it_started(box, start):
    code, output, _ = start()
    assert (code, output["output_state"], output["changed"], output["resumed"]) == (0, "started", True, False)
    assert box.started() == [output["tmux_command"]] and box.tmux == {NAME}
    assert str(uuid.UUID(output["session_id"])) == output["session_id"]
    command = output["tmux_command"]
    assert command[command.index("-c") + 1] == str(box.worktree)  # the session starts in the worktree
    record = json.loads(box.record.read_text())
    assert record["session_id"] == output["session_id"] and record["resumed_at"] is None


def test_a_running_agent_is_left_alone(box, start):
    box.tmux.add(NAME)
    before = box.files_and_contents()
    code, output, err = start()
    assert (code, output["output_state"], output["changed"]) == (1, "already_running", False)
    assert output["reasons"] and len(err.splitlines()) == 1
    assert box.started() == [] and box.files_and_contents() == before


def test_another_agent_whose_name_starts_with_this_name_does_not_count_as_running(box, start):
    box.tmux.add(f"{NAME}-leader")
    assert start()[0] == 0


@pytest.mark.parametrize(
    "breaking",
    [
        lambda box: box.git("worktree", "remove", str(box.worktree), folder=box.repository),
        lambda box: (box.git("worktree", "remove", str(box.worktree), folder=box.repository), box.worktree.write_text("a file")),
        lambda box: box.instructions.unlink(),
        lambda box: box.instructions.write_text(" \n"),
        lambda box: box.token.unlink(),
        lambda box: box.token.write_text(" \n"),
        lambda box: setattr(box, "login", "someone-else"),
        lambda box: box.answers.append(answer(is_gh)),
        lambda box: box.answers.append(answer(is_gh, error=FileNotFoundError("gh"))),
        lambda box: box.answers.append(answer(is_gh, error=subprocess.TimeoutExpired("gh", 1))),
        lambda box: box.answers.append(answer(lambda command: command[0] == "tmux", error=FileNotFoundError("tmux"))),
        lambda box: box.claude_json.write_text("{damaged"),
        lambda box: box.claude_json.write_text("[]"),
        lambda box: box.config.write_text("{damaged"),
        lambda box: box.config.write_text("[]"),
    ],
    ids=[
        "no worktree", "worktree is a file", "no instructions", "blank instructions", "no token", "blank token", "token of another account",
        "gh fails", "no gh", "gh hangs", "no tmux", "claude.json not JSON", "claude.json not an object", "config not JSON", "config not an object",
    ],
)  # fmt: skip
@pytest.mark.parametrize("options", [[], ["--dry-run"]], ids=["real", "dry-run"])
def test_a_missing_or_unusable_input_starts_nothing(box, start, breaking, options):
    breaking(box)
    settings = box.claude_json.read_bytes() if box.claude_json.exists() else None
    code, output, err = start(*options)
    assert (code, output["output_state"]) == (2, "error")
    assert output["reasons"] and len(err.splitlines()) == 1
    assert box.started() == [] and box.tmux == set()
    if settings is not None:  # it holds the login
        assert box.claude_json.read_bytes() == settings


def test_a_missing_input_is_an_error_even_while_the_agent_runs(box, start):
    box.tmux.add(NAME)
    box.instructions.unlink()
    code, output, _ = start()
    assert (code, output["output_state"], output["changed"]) == (2, "error", False) and box.tmux == {NAME}


def test_the_two_settings_files_may_be_missing(box, start):
    box.config.unlink()
    assert not box.claude_json.exists()
    assert start()[0] == 0


def test_a_start_that_fails_in_tmux_says_what_changed_and_can_be_run_again(box, start):
    box.answers.append(answer(is_new_session))
    code, output, err = start()
    assert (code, output["output_state"], output["changed"]) == (2, "error", True)
    assert len(err.splitlines()) == 1
    box.answers.clear()
    assert start()[0] == 0


def test_a_failed_start_after_a_crash_still_resumes_the_next_time(box, start):
    crash(box)
    box.answers.append(answer(is_new_session))
    assert start()[0] == 2
    box.answers.clear()
    _, output, _ = start()
    assert output["resumed"] is True and output["session_id"] == OLD_ID


@pytest.mark.parametrize(
    "arguments",
    [
        [], [NAME], [NAME, ACCOUNT, "extra"], [NAME, ACCOUNT, "--unknown"], ["", ACCOUNT], ["-trial", ACCOUNT], ["_trial", ACCOUNT], ["tri.al", ACCOUNT],
        ["../trial", ACCOUNT], ["tri al", ACCOUNT], ["trial\n", ACCOUNT], ["triál", ACCOUNT], [NAME, ""], [NAME, "_account"], [NAME, "../account"], [NAME, "a b"],
    ],
)  # fmt: skip
def test_a_bad_argument_exits_2_with_usage_on_stderr_only(box, capsys, arguments):
    with pytest.raises(SystemExit) as exit_info:
        main(arguments, box.start_paths, run=box.run)
    printed = capsys.readouterr()
    assert exit_info.value.code == 2 and printed.out == "" and "usage" in printed.err
    assert box.commands == []


def test_help_exits_0(box, capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["--help"], box.start_paths, run=box.run)
    assert exit_info.value.code == 0


def test_names_may_hold_letters_digits_hyphens_and_underscores(box):
    name = "9_Trial-b"
    box.git("worktree", "add", "-q", "--detach", str(box.start_paths.worktrees_folder / name), folder=box.repository)
    (box.start_paths.instructions_folder / f"{name}__instructions.md").write_text("You are it.")
    assert main([name, ACCOUNT], box.start_paths, run=box.run) == 0
    assert box.tmux == {name}


# --- what a run changes


def author(box, folder=None):
    return box.git("config", "user.name", folder=folder, check=False), box.git("config", "user.email", folder=folder, check=False)


def test_the_author_is_set_for_this_worktree_only(box, start):
    other = box.start_paths.worktrees_folder / "other"
    box.git("worktree", "add", "-q", "--detach", str(other), folder=box.repository)
    box.git("config", "user.name", "shared", folder=box.repository)
    assert start()[0] == 0
    name, email = author(box)
    assert name == ACCOUNT and re.fullmatch(rf"\d+\+{ACCOUNT}@users\.noreply\.github\.com", email)
    assert author(box, other) == author(box, box.repository) == ("shared", "")
    assert box.git("config", "extensions.worktreeConfig", folder=box.repository) == "true"


def test_an_author_that_is_already_right_is_not_written_again_and_needs_no_good_token(box, start):
    start()
    box.tmux.clear()
    config_files = [path for path in box.repository.joinpath(".git").rglob("config*") if path.is_file()]
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in config_files}
    box.login = "someone-else"
    assert start("--fresh")[0] == 0
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in config_files} == before


def test_a_git_author_change_that_fails_starts_nothing(box, start):
    box.answers.append(answer(lambda command: command[0] == "git" and "config" in command and "--get" not in command))
    code, output, _ = start()
    assert (code, output["output_state"]) == (2, "error") and box.started() == []


def test_claude_json_gets_its_presets_and_keeps_every_other_setting_and_its_mode(box, start):
    kept = {"theme": "dark", "oauthAccount": {"id": "x"}, "projects": {"/elsewhere": {"hasTrustDialogAccepted": False}, str(box.worktree): {"history": [1]}}}
    box.claude_json.write_text(json.dumps(kept))
    box.claude_json.chmod(0o640)
    assert start()[0] == 0
    settings = json.loads(box.claude_json.read_text())
    assert settings["theme"] == "dark" and settings["oauthAccount"] == {"id": "x"}
    assert settings["projects"]["/elsewhere"] == {"hasTrustDialogAccepted": False}
    assert settings["projects"][str(box.worktree)]["history"] == [1]
    assert settings["projects"][str(box.worktree)]["hasTrustDialogAccepted"] is True and settings["hasCompletedOnboarding"] is True
    assert box.claude_json.stat().st_mode & 0o777 == 0o640


def test_the_theme_becomes_light_only_if_none_is_set(box, start):
    box.claude_json.write_text("{}")
    start()
    assert json.loads(box.claude_json.read_text())["theme"] == "light"


def test_a_new_session_moves_the_worktree_to_the_newest_main(box, start):
    newest = box.move_main()
    assert start()[0] == 0
    assert box.git("rev-parse", "HEAD") == newest and box.git("branch", "--show-current") == ""


@pytest.mark.parametrize(
    "change",
    [
        lambda box: box.git("switch", "-q", "-c", "trial/task"),
        lambda box: (box.worktree / "first").write_text("edited"),
        lambda box: ((box.worktree / "first").write_text("edited"), box.git("add", "first")),
        lambda box: (box.worktree / "untracked").write_text("new"),
        lambda box: box.commit("local"),
        lambda box: box.git("remote", "set-url", "origin", str(box.folder / "gone"), folder=box.repository),
    ],
    ids=["on a branch", "edited", "staged", "untracked", "own commit", "origin can't be reached"],
)
def test_any_other_worktree_stays_as_it_was_and_the_agent_starts(box, start, change):
    box.move_main()
    change(box)
    state = lambda: (box.git("rev-parse", "HEAD"), box.git("status", "--porcelain", "--branch"), (box.worktree / "first").read_text())
    before = state()
    assert start()[0] == 0
    assert state() == before


def test_a_record_that_cannot_be_written_is_only_a_warning(box, start):
    box.start_paths.state_folder.rmdir()
    box.start_paths.state_folder.write_text("a file where the folder should be")
    code, output, _ = start()
    assert (code, output["output_state"]) == (0, "started") and output["warnings"]


# --- what it never does


@pytest.mark.parametrize("crashed", [False, True])
def test_a_dry_run_changes_nothing_and_says_what_a_real_run_would_do(box, start, crashed):
    box.move_main()
    if crashed:
        crash(box)
    before, head = box.files_and_contents(), box.git("rev-parse", "HEAD")
    code, output, _ = start("--dry-run")
    assert (code, output["output_state"], output["changed"], output["resumed"]) == (0, "started", True, crashed)
    assert box.started() == [] and box.tmux == set()
    assert box.files_and_contents() == before and box.git("rev-parse", "HEAD") == head
    assert output["tmux_command"] and (output["session_id"] == OLD_ID) is crashed


def test_a_dry_run_of_a_running_agent_says_so(box, start):
    box.tmux.add(NAME)
    code, output, _ = start("--dry-run")
    assert (code, output["output_state"], output["changed"]) == (1, "already_running", False)


def test_the_token_is_on_no_command_line_or_in_tmuxs_environment_and_the_handoff_doc_is_unchanged(box, start):
    before = dict(box.docs)
    start()
    assert not any(TOKEN in part for command in box.commands for part in command)
    assert not any(TOKEN in value for environment in box.tmux_environments for value in (environment or {}).values())
    assert box.docs == before


# --- a new session, or the crashed one again


def test_a_crashed_session_is_resumed_on_the_commit_it_was_on(box, start):
    crash(box)
    box.move_main()
    head = box.git("rev-parse", "HEAD")
    code, output, _ = start()
    assert (code, output["resumed"], output["session_id"]) == (0, True, OLD_ID)
    assert box.git("rev-parse", "HEAD") == head
    record = json.loads(box.record.read_text())
    assert record["session_id"] == OLD_ID and record["resumed_at"] > 1_700_000_000


@pytest.mark.parametrize("record", [None, "", "{damaged", "[]", "{}", '{"session_id": null}', '{"session_id": "not a UUID"}', '{"session_id": "../../etc"}'])
def test_without_a_usable_record_the_session_is_new(box, start, record):
    crash(box)
    box.record.unlink()
    if record is not None:
        box.record.write_text(record)
    _, output, _ = start()
    assert output["resumed"] is False and output["session_id"] != OLD_ID


def test_without_a_transcript_the_session_is_new(box, start):
    crash(box).unlink()
    _, output, _ = start()
    assert output["resumed"] is False and output["session_id"] != OLD_ID


@pytest.mark.parametrize("options", [[], ["--dry-run"]], ids=["real", "dry-run"])
@pytest.mark.parametrize(("transcript", "resumed"), [("", False), ("{}\n", True)], ids=["empty", "not empty"])
def test_a_crashed_session_is_resumed_only_if_its_transcript_is_not_empty(box, capsys, options, transcript, resumed):
    box.record.write_text(json.dumps({"session_id": OLD_ID, "resumed_at": None}))
    box.write_transcript(OLD_ID, text=transcript)
    assert main([NAME, ACCOUNT, *options], box.start_paths, run=box.run) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["resumed"] is resumed and (output["session_id"] == OLD_ID) is resumed


def test_a_new_session_after_an_empty_transcript_starts_on_the_newest_main(box, capsys):
    box.record.write_text(json.dumps({"session_id": OLD_ID, "resumed_at": None}))
    box.write_transcript(OLD_ID, text="")
    newest = box.move_main()
    assert main([NAME, ACCOUNT], box.start_paths, run=box.run) == 0
    assert box.git("rev-parse", "HEAD") == newest
    assert json.loads(box.record.read_text())["session_id"] == json.loads(capsys.readouterr().out)["session_id"]


def test_fresh_starts_a_new_session_after_a_crash(box, start):
    crash(box)
    newest = box.move_main()
    _, output, _ = start("--fresh")
    assert output["resumed"] is False and output["session_id"] != OLD_ID and box.git("rev-parse", "HEAD") == newest


@pytest.mark.parametrize(("lived", "resumed"), [(-1, False), (0, False), (599, False), (600, True), (5000, True)])
def test_a_resumed_session_that_soon_ended_again_is_not_resumed(box, start, lived, resumed):
    crash(box, resumed_at=10_000, written_at=10_000 + lived)
    _, output, _ = start()
    assert output["resumed"] is resumed and (output["session_id"] == OLD_ID) is resumed


# --- the functions


def test_start_named_agent_returns_what_the_command_reports(box):
    crash(box)
    result = start_named_agent(NAME, ACCOUNT, box.start_paths, run=box.run, python="PY")
    assert (result.session.session_id, result.session.is_resume) == (OLD_ID, True)
    assert box.started() == [result.tmux_command] and "PY" in result.tmux_command
    assert result.worktree_refreshed is False and not result.warnings


def test_start_named_agent_says_whether_the_worktree_moved(box):
    box.move_main()
    assert start_named_agent(NAME, ACCOUNT, box.start_paths, run=box.run).worktree_refreshed is True


def test_start_named_agent_raises_its_two_errors(box):
    box.answers.append(answer(is_new_session))
    with pytest.raises(NamedAgentStartError):
        start_named_agent(NAME, ACCOUNT, box.start_paths, run=box.run)
    box.answers.clear()
    box.tmux.add(NAME)
    with pytest.raises(NamedAgentAlreadyRunningError):
        start_named_agent(NAME, ACCOUNT, box.start_paths, run=box.run)


def test_start_named_agent_has_the_commands_options(box):
    crash(box)
    result = start_named_agent(NAME, ACCOUNT, box.start_paths, run=box.run, dry_run=True, fresh=True)
    assert result.session.is_resume is False and box.started() == []


# --- what runs inside tmux, and the first prompt


@pytest.fixture
def launch(box):
    """Runs what runs inside the new tmux session, up to claude. Returns claude's arguments and environment."""

    def run_exec(session=None, environment=None):
        session = session or SessionPlan(NEW_ID)
        calls = []
        exec_named_agent_claude(
            NAME, ACCOUNT, box.start_paths, environment=environment or {"PATH": "/bin", "KEPT": "yes"}, execvpe=lambda *call: calls.append(call), run=box.run, session=session
        )  # fmt: skip
        [(program, command, passed_on)] = calls
        assert program == "claude"
        return list(command), passed_on

    return run_exec


@pytest.fixture
def prompt(launch):
    return lambda **options: launch(**options)[0][-1]


@pytest.mark.parametrize(("is_resume", "flag"), [(False, f"--session-id={NEW_ID}"), (True, f"--resume={NEW_ID}")])
def test_claude_gets_its_name_instructions_and_session(box, launch, is_resume, flag):
    command, _ = launch(session=SessionPlan(NEW_ID, is_resume=is_resume))
    assert f"--name={NAME}" in command and flag in command
    assert command[command.index("--append-system-prompt-file") + 1] == str(box.instructions)
    assert sum(part.startswith(("--session-id", "--resume")) for part in command) == 1


def test_claude_gets_the_token_and_drive_folder_in_its_environment_only(launch):
    command, environment = launch()
    assert environment["GH_TOKEN"] == TOKEN and environment["NN_GDOCS_DEFAULT_FOLDER"] == "FOLDER" and environment["KEPT"] == "yes"
    assert not any(TOKEN in part for part in command)


@pytest.mark.parametrize("config", [None, "{}"])
def test_without_a_folder_id_there_is_no_default_drive_folder(box, launch, config):
    box.config.unlink()
    if config:
        box.config.write_text(config)
    assert "NN_GDOCS_DEFAULT_FOLDER" not in launch()[1]


SCRATCHPAD = f"""Intro
[2026-12-08 15:00 PST — agy → trial] BEFORE THE CURSOR
{CURSOR} THE CURSOR'S OWN
[2026-12-08 15:52 PST — agy → other] FOR ANOTHER
[2026-12-08 15:53 PST — agy → other, TRIAL] FIRST NEW
its second line
[2026-12-08 15:54 PST — trial → trial] FROM ITSELF
[2026-12-08 15:55 PST — other-park → trial] FROM A HELPER
[2026-12-08 15:56 PST — named-agent-resume-daemon → trial] FROM THE DAEMON
Quoting [2026-12-08 15:57 PST — agy → other] is no header
[2026-12-08 15:58 PST - other -> trial] SECOND NEW
[2026-12-08 – agy → trial] THIRD NEW
"""


def tells_to_read(text, healthy):
    """A line that the prompt lacks when all can be read says to read something, or names the scratchpad. The exact words aren't promised."""
    return any(re.search(r"\b(read|scratchpad)\b", line, re.IGNORECASE) for line in set(text.splitlines()) - set(healthy.splitlines()))


OLD_OR_FOR_OTHERS = ("BEFORE THE CURSOR", "THE CURSOR'S OWN", "FOR ANOTHER", "FROM ITSELF", "FROM A HELPER", "FROM THE DAEMON")
NEW = ("FIRST NEW\nits second line", "SECOND NEW", "THIRD NEW")


def test_a_new_session_is_told_who_it_is_its_handoff_doc_and_its_new_entries(box, prompt):
    box.docs[SCRATCHPAD_ID] = SCRATCHPAD
    text = prompt()
    assert text.startswith("Start up as trial.") and "launch command" in text.splitlines()[-1]
    assert "gh api user" in text and ACCOUNT in text and "auth status" in text
    assert box.docs[HANDOFF_ID].strip() in text
    assert all(entry in text for entry in NEW) and not any(entry in text for entry in OLD_OR_FOR_OTHERS)


def test_a_resumed_session_is_told_of_the_crash_and_gets_only_the_entries(box, prompt):
    box.docs[SCRATCHPAD_ID] = SCRATCHPAD
    last_line = prompt().splitlines()[-1]
    text = prompt(session=SessionPlan(OLD_ID, is_resume=True))
    assert not text.startswith("Start up as trial.") and "crash" in text and "restarted" in text
    assert all(entry in text for entry in NEW) and not any(entry in text for entry in OLD_OR_FOR_OTHERS)
    assert "Do the thing." not in text and "gh api user" not in text and "auth status" not in text
    assert text.splitlines()[-1] == last_line


def test_entries_follow_the_last_entry_that_has_the_cursors_header(box, prompt):
    box.docs[SCRATCHPAD_ID] = f"{CURSOR} one\n[2026-12-08 15:50 PST — other → trial] BETWEEN\n{CURSOR} two\n[2026-12-08 15:51 PST — agy → trial] AFTER\n"
    text = prompt()
    assert "AFTER" in text and "BETWEEN" not in text


def test_an_archived_cursor_gives_every_entry_that_is_left(box, prompt):
    box.docs[SCRATCHPAD_ID] = "[2026-12-08 15:51 PST — agy → trial] LEFT ONE\n[2026-12-08 15:52 PST — agy → trial] LEFT TWO\n"
    text = prompt()
    assert "LEFT ONE" in text and "LEFT TWO" in text


@pytest.mark.parametrize("handoff", ["no cursor", "cursor between the entries", "cursor below the first body line"])
def test_without_a_usable_cursor_the_agent_is_told_to_read_the_scratchpad(box, prompt, handoff):
    usable = prompt()
    text = box.docs[HANDOFF_ID]
    box.docs[HANDOFF_ID] = {
        "no cursor": text.replace(CURSOR, ""),
        "cursor between the entries": text.replace(CURSOR, "[2026-12-08 15:52 PST — agy → nobody]"),
        "cursor below the first body line": text.replace("Last updated", "First line\nLast updated"),
    }[handoff]
    box.docs[SCRATCHPAD_ID] = SCRATCHPAD
    told = prompt()
    assert box.docs[HANDOFF_ID].strip() in told
    instructions = told.replace(box.docs[HANDOFF_ID].strip(), "")
    assert told.startswith("Start up as trial.") and "FIRST NEW" not in told and tells_to_read(instructions, usable)


@pytest.mark.parametrize("header", ["Index: a page\n\n---\n# A heading\n\n- ", "- Parent: a page\n\n"])
def test_the_first_body_line_comes_after_blank_lines_rules_headings_and_header_lines(box, prompt, header):
    box.docs[HANDOFF_ID] = f"{header}Status: parked · Last scratchpad entry handled: {CURSOR}\n"
    box.docs[SCRATCHPAD_ID] = SCRATCHPAD
    assert "FIRST NEW" in prompt()


FAILURES = {
    "exits 1": {},
    "not on PATH": {"error": FileNotFoundError("nn-gdocs")},
    "hangs": {"error": subprocess.TimeoutExpired("nn-gdocs", 1)},
    "prints no JSON": {"returncode": 0, "stdout": "oops"},
}


@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES)
@pytest.mark.parametrize("is_resume", [False, True])
def test_when_google_docs_and_github_fail_the_agent_starts_and_is_told_to_read_them_itself(box, prompt, failure, is_resume):
    healthy = prompt(session=SessionPlan(NEW_ID, is_resume=is_resume))
    box.answers.append(answer(lambda command: is_gdocs(command) or is_gh(command), **failure))
    text = prompt(session=SessionPlan(NEW_ID, is_resume=is_resume))
    assert text.startswith("Start up as trial.") is not is_resume
    assert "Do the thing." not in text and tells_to_read(text, healthy) and "launch command" in text.splitlines()[-1]


def test_when_only_the_scratchpad_fails_the_rest_is_still_there(box, prompt):
    healthy = prompt()
    box.answers.append(answer(lambda command: is_gdocs(command) and command[-1] == SCRATCHPAD_ID))
    text = prompt()
    assert "Do the thing." in text and tells_to_read(text, healthy)


def test_a_token_of_another_account_is_told_to_the_agent(box, prompt):
    box.login = "someone-else"
    assert "someone-else" in prompt()


# --- the size of the prompt


@pytest.mark.parametrize("letter", ["x", "→"])
def test_a_long_handoff_doc_is_cut_at_24000_bytes_and_the_prompt_says_so(box, prompt, letter):
    box.docs[HANDOFF_ID] += letter * 40_000
    text = prompt()
    assert len(text.encode()) < 48_000 and re.search(r"\bcut\b", text, re.IGNORECASE)
    kept = text.count(letter) * len(letter.encode())
    assert 23_000 < kept <= 24_000


def test_a_handoff_doc_of_24000_bytes_is_whole(box, prompt):
    text = box.docs[HANDOFF_ID].strip()
    box.docs[HANDOFF_ID] = text + "x" * (24_000 - len(text.encode()) - 3) + "END"
    assert "xEND" in prompt()


@pytest.mark.parametrize("is_resume", [False, True])
def test_entries_that_do_not_fit_are_counted_and_named(box, prompt, is_resume):
    box.docs[HANDOFF_ID] += "→" * 9_000
    entries = [f"[2026-12-08 16:{minute:02d} PST — agy → trial] {'→' * 1_500}TAIL{minute}.\n" for minute in range(40)]
    box.docs[SCRATCHPAD_ID] = f"{CURSOR} c\n" + "".join(entries)
    text = prompt(session=SessionPlan(NEW_ID, is_resume=is_resume))
    assert len(text.encode()) < 48_000
    left_out = [minute for minute in range(40) if f"TAIL{minute}." not in text]
    assert left_out and re.search(rf"\b{len(left_out)}\b", re.sub(r"\[2026-[^\]]*\]", "", text))  # not counting the headers' minutes
    assert f"16:{left_out[0]:02d} PST" in text
    assert "launch command" in text.splitlines()[-1]


@pytest.mark.parametrize("session", [SessionPlan(NEW_ID), SessionPlan(NEW_ID, is_resume=True), SessionPlan(NEW_ID, crashed_transcript="/t/old.jsonl")])
def test_one_huge_entry_or_many_tiny_ones_never_make_the_prompt_too_long(box, prompt, session):
    box.docs[HANDOFF_ID] += "x" * 60_000
    for scratchpad in ("[2026-12-08 16:00 PST — agy → trial] " + "y" * 90_000, "[2026-12-08 16:00 PST — agy → trial] z\n" * 3_000):
        box.docs[SCRATCHPAD_ID] = f"{CURSOR} c\n{scratchpad}\n"
        assert len(prompt(session=session).encode()) < 48_000


@pytest.mark.parametrize("is_resume", [False, True])
def test_no_size_of_the_entry_before_many_tiny_ones_makes_the_prompt_too_long(box, prompt, is_resume):
    sizes = []
    for length in range(0, 100, 5):
        box.docs[SCRATCHPAD_ID] = f"{CURSOR} c\n[2026-12-08 16:00 PST — agy → trial] {'y' * length}\n" + "[2026-12-08 16:00 PST — agy → trial] z\n" * 3_000
        sizes.append(len(prompt(session=SessionPlan(NEW_ID, is_resume=is_resume)).encode()))
    assert max(sizes) < 48_000


# --- after a crash of a resumed session, and after a hand-off


def test_the_session_after_a_repeated_crash_is_told_where_the_last_transcript_is(box, prompt):
    transcript = crash(box)
    text = prompt(session=SessionPlan(NEW_ID, crashed_transcript=transcript))
    assert text.startswith("Start up as trial.") and str(transcript) in text


def write_dialog_transcript(box):
    records = [
        {"type": "user", "message": {"role": "user", "content": "THE USER SPOKE"}, "origin": {"kind": "human"}},
        {
            "type": "assistant",
            "message": {"role": "assistant", "content": [{"type": "text", "text": "TRIAL SPOKE"}, {"type": "tool_use", "name": "Bash", "input": {"command": "A TOOL CALL"}}]},
        },
        {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "A TOOL RESULT"}]}},
    ]  # fmt: skip
    return box.write_transcript(OLD_ID, text="".join(json.dumps(record) + "\n" for record in records))


def test_after_a_hand_off_the_previous_dialog_is_in_a_file_that_the_prompt_names(box, prompt):
    dialog_file = box.start_paths.state_folder / f"{NAME}_previous_dialog.md"
    dialog_file.write_text("AN OLDER DIALOG")
    text = prompt(session=SessionPlan(NEW_ID, previous_transcript=write_dialog_transcript(box)))
    assert text.startswith("Start up as trial.") and str(dialog_file) in text and "launch command" in text.splitlines()[-1]
    dialog = dialog_file.read_text()
    assert "THE USER SPOKE" in dialog and "TRIAL SPOKE" in dialog
    assert "A TOOL CALL" not in dialog and "A TOOL RESULT" not in dialog and "AN OLDER DIALOG" not in dialog


def test_a_previous_dialog_that_cannot_be_made_is_said_with_the_transcripts_name(box, prompt):
    missing = box.folder / "projects" / "gone.jsonl"
    text = prompt(session=SessionPlan(NEW_ID, previous_transcript=missing))
    assert text.startswith("Start up as trial.") and str(missing) in text


def test_the_prompt_stays_short_after_a_hand_off_too(box, prompt):
    box.docs[HANDOFF_ID] += "x" * 60_000
    box.docs[SCRATCHPAD_ID] = f"{CURSOR} c\n[2026-12-08 16:00 PST — agy → trial] " + "y" * 90_000
    assert len(prompt(session=SessionPlan(NEW_ID, previous_transcript=write_dialog_transcript(box))).encode()) < 48_000
