import json
import os
import subprocess
import sys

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
        (["--session-id", CRASHED_ID, "--previous-transcript", "gone.jsonl"], f"--session-id={CRASHED_ID}", "Search its transcript, gone.jsonl"),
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
