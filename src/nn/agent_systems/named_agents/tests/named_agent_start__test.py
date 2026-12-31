import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from nn.agent_systems.agent_tasks.due_agent_messages_send.due_agent_messages_send import DueAgentMessagesSendPaths, run_due_agent_messages_send
from nn.agent_systems.named_agents import named_agent_park, named_agent_start
from nn.agent_systems.named_agents.named_agent_park import run_named_agent_park_helper
from nn.agent_systems.named_agents.named_agent_session_record import SessionPlan
from nn.agent_systems.named_agents.named_agent_start import (
    NamedAgentAlreadyRunningError,
    NamedAgentStartError,
    NamedAgentStartPaths,
    exec_named_agent_claude,
    main,
    start_named_agent,
)
from nn.agent_systems.named_agents.tests.waiting_messages_in_transcripts__common import deliver_at_a_prompt, keep, send_with_the_command
from nn.agent_systems.tests.claude_terminals__common import (
    FIRST_ACCOUNT,
    ORGANIZATION,
    RECONNECT_RECORD,
    SECOND_ACCOUNT,
    THIRD_ACCOUNT,
    api_error,
    session_owner,
    type_line_to_go_on,
)
from nn.agent_systems.tests.nn_gdocs_read__common import without_mark_option
from nn.common.trial_share__common import find_trial_number
from nn.pinfo.prose_review.reader_report.reader_report__common import half_of_session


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
        self.returncodes = {"has-session": has_session_returncode, "new-session": new_session_returncode, "kill-session": 1}
        self.error = error
        self.gh_login = gh_login

    def __call__(self, command, **options):
        self.commands.append(command)
        self.environments.append(options.get("env"))
        if self.error:
            raise self.error
        if command[:2] == ["gh", "config"]:  # gh has no saved sign-in
            return subprocess.CompletedProcess(command, 1, "", "")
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


def give_nn_trial_an_app(paths, switched=True):
    paths.github_app_folder.mkdir()
    for suffix in (".pem", ".json"):
        (paths.github_app_folder / f"nn-trial{suffix}").write_text("x")
    config = {"folder_id": "F", "agents": {"nn-trial": {"github_account": "mac-claude", "github_app": switched}}}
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


# --- The promises in section 2 of agent_systems__contract, through the functions that it names.

NAME, ACCOUNT, TOKEN = "trial", "test-account", "github_pat_test_secret"
GITHUB_TOKEN_VARIABLES = {"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"}
INSTRUCTIONS_ID, TASKS_ID = "INSTRUCTIONS", "TASKS"
OLD_ID = "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8"
NEW_ID = "11111111-2222-4333-8444-555555555555"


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
    box.write_record(OLD_ID, resumed_at=resumed_at)
    return box.write_transcript(OLD_ID, written_at=written_at, text=text)


def is_new_session(command):
    return command[:2] == ["tmux", "new-session"]


def is_gh(command):
    return command[0] == "gh"


OPEN = {"merged_at": None, "base": {"ref": "main"}}
MERGED = {"merged_at": "2026-12-08T10:00:00Z", "base": {"ref": "main"}}
MERGED_ELSEWHERE = {"merged_at": "2026-12-08T10:00:00Z", "base": {"ref": "other/task"}}


def is_pulls_of_commit(command):
    return command[:2] == ["gh", "api"] and command[2].endswith("/pulls")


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
    push_docs(box, DOCS)
    write_older_copy(box)
    box.tmux.add(NAME)
    before = box.files_and_contents()
    code, output, err = start()
    assert (code, output["output_state"], output["changed"]) == (1, "already_running", False)
    reason = " ".join(output["reasons"])
    assert "SendMessage" in reason and re.search(rf"\b{NAME}\b", reason) and len(err.splitlines()) == 1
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
        lambda box: box.claude_json.write_bytes(b"\xff\xfe"),
        lambda box: box.config.write_text("{damaged"),
        lambda box: box.config.write_text("[]"),
    ],
    ids=[
        "no worktree", "worktree is a file", "no instructions", "blank instructions", "no token", "blank token", "token of another account",
        "gh fails", "no gh", "gh hangs", "no tmux", "claude.json not JSON", "claude.json not an object", "claude.json not text", "config not JSON", "config not an object",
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


@pytest.mark.parametrize(("options", "changed"), [([], None), (["--dry-run"], False)])
def test_after_an_error_that_nobody_expected_changed_is_null_or_false_in_a_dry_run(box, start, options, changed):
    box.answers.append(answer(lambda command: command[0] == "tmux", error=RuntimeError("nobody planned for this")))
    code, output, err = start(*options)
    assert (code, output["output_state"], output["changed"]) == (2, "error", changed) and output["reasons"] and len(err.splitlines()) == 1


def test_the_two_settings_files_may_be_missing(box, start):
    box.config.unlink()
    assert not box.claude_json.exists()
    assert start()[0] == 0
    settings = json.loads(box.claude_json.read_text())
    assert settings["projects"][str(box.worktree)]["hasTrustDialogAccepted"] is True and settings["hasCompletedOnboarding"] is True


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


def test_claude_json_that_has_every_preset_is_not_written_again(box, start):
    start()
    box.tmux.clear()
    before = box.claude_json.read_bytes(), box.claude_json.stat().st_mtime_ns, box.claude_json.stat().st_ino
    assert start("--fresh")[0] == 0
    assert (box.claude_json.read_bytes(), box.claude_json.stat().st_mtime_ns, box.claude_json.stat().st_ino) == before


@pytest.mark.parametrize(
    ("change", "needed"),
    [
        (lambda settings, folder: None, False),
        (lambda settings, folder: settings.update(theme="dark", other=1), False),
        (lambda settings, folder: settings.pop("theme"), True),
        (lambda settings, folder: settings.pop("hasCompletedOnboarding"), True),
        (lambda settings, folder: settings["projects"].pop(folder), True),
        (lambda settings, folder: settings.clear(), True),
    ],
    ids=["all there", "another theme", "no theme", "no onboarding", "no trust", "empty"],
)
def test_a_dry_run_says_whether_a_real_run_would_write_claude_json(box, start, change, needed):
    start()
    box.tmux.clear()
    settings = json.loads(box.claude_json.read_text())
    change(settings, str(box.worktree))
    box.claude_json.write_text(json.dumps(settings))
    before = box.claude_json.read_bytes(), box.claude_json.stat().st_mtime_ns, box.claude_json.stat().st_ino
    assert start("--dry-run")[1]["presets_needed"] is needed
    assert start("--fresh")[0] == 0
    written = (box.claude_json.read_bytes(), box.claude_json.stat().st_mtime_ns, box.claude_json.stat().st_ino) != before
    assert written is needed


def test_presets_needed_is_only_in_a_dry_run_that_would_start(box, start):
    box.claude_json.unlink(missing_ok=True)
    assert start("--dry-run")[1]["presets_needed"] is True
    assert "presets_needed" not in start()[1]
    assert "presets_needed" not in start("--dry-run")[1]  # already running
    box.tmux.clear()
    box.token.unlink()
    assert "presets_needed" not in start("--dry-run")[1]  # an error


OLD_INSTRUCTIONS = "You are trial."
DOC_WITH_ESCAPES = "Use agent\\_name and \\~/x.\n\n```\necho \\~ a\\_b\n```\n\nThen `c\\_d` and e\\_f.\n"
TEXT_WITHOUT_ESCAPES = "Use agent_name and ~/x.\n\n```\necho \\~ a\\_b\n```\n\nThen `c\\_d` and e_f.\n"


def is_export(command):
    return is_gdocs(command) and "export" in command


def is_list_folder(command):
    return is_gdocs(command) and "list-folder" in command


@pytest.mark.parametrize("crashed", [False, True], ids=["new", "resumed"])
def test_a_start_brings_the_instructions_file_up_to_date_without_googles_escapes(box, start, crashed, monkeypatch):
    monkeypatch.setenv("NN_AGENT_NAME", "another_agent")  # the one that starts this agent
    if crashed:
        crash(box)
    box.docs[INSTRUCTIONS_ID] = DOC_WITH_ESCAPES
    code, output, _ = start()
    assert (code, output["resumed"], output["warnings"]) == (0, crashed, [])
    assert box.instructions.read_text().strip() == TEXT_WITHOUT_ESCAPES.strip()
    [export] = [command for command in box.commands if is_export(command)]
    assert export[1:3] == ["--account", "claude"]
    ran = zip(box.commands, box.environments, strict=True)
    names = [(is_export(command), environment.get("NN_AGENT_NAME")) for command, environment in ran if is_list_folder(command) or is_export(command)]
    assert names == [(False, NAME), (True, NAME)]


def test_the_instructions_file_is_right_before_the_session_starts(box, start):
    seen = []
    box.answers.append(lambda command: seen.append(box.instructions.read_text().strip()) if is_new_session(command) else None)
    start()
    assert seen == [box.docs[INSTRUCTIONS_ID]]


@pytest.mark.parametrize("title", ["trial__instructions", "trial_trial__instructions"])
def test_the_instructions_doc_is_found_by_each_of_its_titles_and_no_other(box, start, title):
    others = ["trial2__instructions", "trial_trial2__instructions", "other__instructions", "my_trial__instructions", "trial__instructions (old)"]
    box.files[-1:] = [{"id": f"NOT-{number}", "name": name} for number, name in enumerate(others)] + [{"id": INSTRUCTIONS_ID, "name": title}]
    _, output, _ = start()
    assert box.instructions.read_text().strip() == box.docs[INSTRUCTIONS_ID] and not output["warnings"]


def test_an_instructions_file_that_is_already_right_is_not_written_again(box, start):
    box.docs[INSTRUCTIONS_ID] = DOC_WITH_ESCAPES
    start()
    box.tmux.clear()
    before = box.instructions.stat().st_mtime_ns, box.instructions.stat().st_ino
    code, output, _ = start("--fresh")
    assert (code, output["warnings"]) == (0, [])
    assert (box.instructions.stat().st_mtime_ns, box.instructions.stat().st_ino) == before


@pytest.mark.parametrize("changed", ["the instructions doc", "a shared text", None])
def test_a_start_that_fails_in_tmux_counts_new_instructions_and_a_new_standing_text_as_a_change(box, start, changed):
    box.instruct(WITH_BOTH_PARTS)
    start()  # makes every other change, so that only these two files can still change
    box.tmux.clear()
    if changed == "the instructions doc":
        box.docs[INSTRUCTIONS_ID] = "You are trial, and this is new."
    if changed == "a shared text":
        box.shared_text("named_agent").write_text("THIS IS NEW, {name}.")
    box.answers.append(answer(is_new_session))
    code, output, _ = start()
    assert (code, output["output_state"], output["changed"]) == (2, "error", changed is not None)
    assert box.instructions.read_text().strip() == box.docs[INSTRUCTIONS_ID].strip()


def test_the_instructions_file_is_replaced_in_one_step(box, start):
    with box.instructions.open() as reader:  # it opened the old file, and reads it only after the start
        start()
        assert reader.read() == OLD_INSTRUCTIONS
    assert box.instructions.read_text().strip() == box.docs[INSTRUCTIONS_ID]


def export_half_and_fail(command):
    if not is_export(command):
        return None
    Path(command[command.index("-o") + 1]).write_text("You are")
    return subprocess.CompletedProcess(command, 1, "", "it failed")


@pytest.mark.parametrize(
    "breaking",
    [
        lambda box: box.config.unlink(),
        lambda box: box.write_config(folder_id=None),
        lambda box: box.files.pop(),
        lambda box: box.files.append({"id": "SECOND", "name": f"{NAME}__instructions"}),
        lambda box: box.docs.update({INSTRUCTIONS_ID: ""}),
        lambda box: box.docs.update({INSTRUCTIONS_ID: "\n"}),
        lambda box: box.answers.append(answer(is_list_folder)),
        lambda box: box.answers.append(answer(is_gdocs, error=FileNotFoundError("nn-gdocs"))),
        lambda box: box.answers.append(answer(is_list_folder, error=subprocess.TimeoutExpired("nn-gdocs", 10))),
        lambda box: box.answers.append(answer(is_export, error=subprocess.TimeoutExpired("nn-gdocs", 10))),
        lambda box: box.answers.append(export_half_and_fail),
    ],
    ids=[
        "no config", "no folder_id", "no doc", "two docs", "empty doc", "doc with only a line end",
        "list-folder fails", "no nn-gdocs", "list-folder hangs", "export hangs", "export fails halfway",
    ],
)  # fmt: skip
@pytest.mark.parametrize("crashed", [False, True], ids=["new", "resumed"])
def test_when_the_instructions_cannot_be_exported_the_agent_starts_with_the_old_file_and_a_warning(box, start, breaking, crashed):
    if crashed:
        crash(box)
    breaking(box)
    box.docs["SECOND"] = "You are the second doc."
    code, output, _ = start()
    assert (code, output["output_state"], output["resumed"]) == (0, "started", crashed) and box.tmux == {NAME}
    assert box.instructions.read_text() == OLD_INSTRUCTIONS and output["warnings"]


def test_the_export_gets_ten_seconds_in_all(box):
    calls = []  # (when it was called, its timeout)

    def run(command, **options):
        if is_gdocs(command):
            calls.append((time.monotonic(), options["timeout"]))
            time.sleep(0.05)  # so that the next command has less time left
        return box.run(command, **options)

    start_named_agent(NAME, ACCOUNT, box.start_paths, run=run)
    assert len(calls) >= 2
    assert all(called - calls[0][0] + timeout <= 10.04 for called, timeout in calls)


# --- the standing text, which goes into claude's system prompt

DURABLE = "THE LASTING PART, with {name} and {another} brace.\n\n### A lower heading\n\n```bash\n# a comment\n## another\n```\n\nTHE END OF THE LASTING PART."
AT_THE_START = "THE FIRST READS, with {name} and {another} brace.\n\n### A lower heading\n\nTHE END OF THE FIRST READS."
START_PART, DURABLE_PART = f"## At the Start\n\n{AT_THE_START}\n\n", f"## Durable\n\n{DURABLE}\n\n"
INTRODUCTION, LAST_PART = "THE INTRODUCTION.\n\n", "## More\n\nTHE REST.\n"
WITH_BOTH_PARTS = INTRODUCTION + START_PART + DURABLE_PART + LAST_PART
KINDS = {
    "trial_test_manager": "test_manager",
    "trial_coder": "coder",
    "trial_coder_2": "coder",
    "trial_test_coder": "test_coder",
    "trial_test_coder_2": "test_coder",
    "trial_manager": None,
    "trial_tester": None,
}


def assert_is_standing_text(box, text, kind=None, durable=DURABLE, last_paragraphs=()):
    """The parts follow each other with only blank space between them, and then comes the line about the hook."""
    shared = [box.shared_text(each).read_text().strip().replace("{name}", box.name) for each in (kind, "named_agent") if each]
    assert all(f"\n\n{paragraph}\n\n" in text for paragraph in last_paragraphs), text
    for part in (durable, *shared, *last_paragraphs):
        assert text.lstrip().startswith(part), text
        text = text.lstrip()[len(part) :]
    [line] = text.strip().splitlines()
    assert re.search(r"\bcompaction\b", line) and re.search(r"\bunchanged\b", line) and re.search(r"\bread", line) and box.instructions.name in line


@pytest.mark.parametrize(("agent_name", "kind"), KINDS.items())
def test_the_standing_text_is_the_durable_part_and_the_shared_texts_for_the_agents_kind(box, start, kind):
    box.instruct(WITH_BOTH_PARTS)
    assert start()[1]["warnings"] == []
    assert_is_standing_text(box, box.standing_text.read_text(), kind)


@pytest.mark.parametrize("after", ["", LAST_PART, "# A higher heading\n\nTHE REST.\n"], ids=["the file's end", "the same level", "a higher level"])
def test_the_durable_part_ends_at(box, start, after):
    box.instruct(INTRODUCTION + DURABLE_PART + after)
    start()
    assert_is_standing_text(box, box.standing_text.read_text())


def test_without_a_durable_part_the_standing_text_is_the_whole_instructions_file(box, start):
    box.instruct(INTRODUCTION + START_PART + LAST_PART)
    assert start()[1]["warnings"] == []
    assert box.standing_text.read_text().strip() == box.instructions.read_text().strip()


@pytest.mark.parametrize("resumed", [False, True], ids=["new", "resumed"])
def test_the_standing_text_is_brought_up_to_date_before_the_session_starts(box, start, resumed):
    box.instruct(WITH_BOTH_PARTS)
    box.write_transcript(start()[1]["session_id"])
    box.tmux.clear()
    box.docs[INSTRUCTIONS_ID] = WITH_BOTH_PARTS.replace("LASTING", "CHANGED")
    seen = []
    box.answers.append(lambda command: seen.append(box.standing_text.read_text()) if is_new_session(command) else None)
    assert start(*([] if resumed else ["--fresh"]))[1]["resumed"] is resumed
    [text] = seen
    assert_is_standing_text(box, text, durable=DURABLE.replace("LASTING", "CHANGED"))


def test_when_the_export_fails_the_standing_text_is_made_from_the_old_instructions_file(box, start):
    box.instruct(WITH_BOTH_PARTS)
    box.answers.append(answer(is_export))
    assert start()[1]["warnings"]
    assert_is_standing_text(box, box.standing_text.read_text())


def system_prompt_file(command):
    assert command.count("--append-system-prompt-file") == 1
    return Path(command[command.index("--append-system-prompt-file") + 1])


@pytest.mark.parametrize("resumed", [False, True], ids=["new", "resumed"])
def test_claude_gets_the_standing_text(box, start, read_command, resumed):
    box.instruct(WITH_BOTH_PARTS)
    if resumed:
        crash(box)
    output = start()[1]
    assert output["resumed"] is resumed and system_prompt_file(read_command(output["tmux_command"])) == box.standing_text


def put_a_folder_there(file):
    file.unlink()
    file.mkdir()


UNUSABLE_TEXTS = {
    "no text for all agents": lambda box: box.shared_text("named_agent").unlink(),
    "no text for its kind": lambda box: box.shared_text("coder").unlink(),
    "a folder in a shared text's place": lambda box: put_a_folder_there(box.shared_text("named_agent")),
    "the standing text can't be written": lambda box: put_a_folder_there(box.standing_text),
}


@pytest.mark.parametrize("agent_name", ["trial_coder"])
@pytest.mark.parametrize("breaking", UNUSABLE_TEXTS.values(), ids=UNUSABLE_TEXTS)
def test_without_a_usable_standing_text_claude_gets_the_instructions_file(box, start, read_command, breaking):
    box.instruct(WITH_BOTH_PARTS)
    assert start()[1]["warnings"] == []  # and it leaves a standing text, which would now be an old one
    box.tmux.clear()
    breaking(box)
    code, output, _ = start("--fresh")
    assert (code, output["output_state"]) == (0, "started") and output["warnings"]
    assert system_prompt_file(read_command(output["tmux_command"])) == box.instructions


@pytest.mark.parametrize(
    ("instructions", "resumed", "is_told"),
    [
        (WITH_BOTH_PARTS, False, True),
        (WITH_BOTH_PARTS, True, False),
        (INTRODUCTION + START_PART + LAST_PART, False, False),
        (INTRODUCTION + DURABLE_PART + LAST_PART, False, False),
    ],
    ids=["new", "resumed", "no durable part", "no part for the start"],
)
def test_only_a_new_sessions_first_prompt_holds_the_part_for_the_start(box, start_and_read_prompt, instructions, resumed, is_told):
    box.instruct(instructions)
    if resumed:
        crash(box)
    output, text = start_and_read_prompt()
    assert output["resumed"] is resumed
    assert (AT_THE_START in text) is ("THE FIRST READS" in text) is is_told
    assert not any(other in text for other in ("THE INTRODUCTION", "LASTING PART", "THE REST"))


def test_a_new_session_moves_the_worktree_to_the_newest_main(box, start):
    newest = box.move_main()
    assert start()[0] == 0
    assert box.git("rev-parse", "HEAD") == newest and box.git("branch", "--show-current") == ""


def test_a_new_session_leaves_a_branch_without_own_commits_and_the_branch_stays_as_it_was(box, start):
    box.git("switch", "-q", "-c", "trial/task")
    old, newest = box.git("rev-parse", "HEAD"), box.move_main()
    assert start()[0] == 0
    assert box.git("rev-parse", "HEAD") == newest != old and box.git("branch", "--show-current") == ""
    assert box.git("rev-parse", "trial/task") == old


def test_a_new_session_leaves_a_branch_whose_pull_request_was_squash_merged(box, start):
    newest = box.move_main()
    box.git("switch", "-q", "-c", "trial/task")
    own = box.commit("local")
    box.pull_requests[own] = [OPEN, MERGED_ELSEWHERE, MERGED]
    assert start()[0] == 0
    assert box.git("rev-parse", "HEAD") == newest and box.git("branch", "--show-current") == ""
    assert box.git("rev-parse", "trial/task") == own


@pytest.mark.parametrize(
    "change",
    [
        lambda box: (box.git("switch", "-q", "-c", "trial/task"), box.commit("local")),
        lambda box: (box.git("switch", "-q", "-c", "trial/task"), (box.worktree / "first").write_text("edited")),
        lambda box: (box.worktree / "first").write_text("edited"),
        lambda box: ((box.worktree / "first").write_text("edited"), box.git("add", "first")),
        lambda box: (box.worktree / "untracked").write_text("new"),
        lambda box: box.commit("local"),
        lambda box: (box.pull_requests.update({box.commit("local"): [MERGED]}), (box.worktree / "first").write_text("edited")),
        lambda box: (box.pull_requests.update({box.commit("local"): [MERGED]}), box.commit("later")),
        lambda box: box.pull_requests.update({box.commit("local"): [OPEN]}),
        lambda box: box.pull_requests.update({box.commit("local"): [MERGED_ELSEWHERE]}),
        lambda box: (box.commit("local"), box.answers.append(answer(is_pulls_of_commit, stdout='{"message": "No commit found"}'))),
        lambda box: (box.commit("local"), box.answers.append(answer(is_pulls_of_commit, error=subprocess.TimeoutExpired("gh", 1)))),
        lambda box: box.git("remote", "set-url", "origin", str(box.folder / "gone"), folder=box.repository),
        lambda box: box.answers.append(answer(lambda command: command[0] == "git" and "fetch" in command, error=subprocess.TimeoutExpired("git", 1))),
    ],
    ids=[
        "own commit on a branch", "edited on a branch", "edited", "staged", "untracked", "own commit",
        "edited after a merged commit", "own commit after a merged one", "open pull request", "merged into another branch",
        "GitHub doesn't know the commit", "gh hangs",
        "origin can't be reached", "the fetch hangs",
    ],
)  # fmt: skip
def test_any_other_worktree_stays_as_it_was_and_the_agent_starts(box, start, change):
    box.move_main()
    change(box)
    state = lambda: (box.git("rev-parse", "HEAD"), box.git("status", "--porcelain", "--branch"), (box.worktree / "first").read_text())
    before = state()
    assert start()[0] == 0
    assert state() == before


def test_a_record_that_cannot_be_written_is_only_a_warning(box, start):
    box.record.mkdir(parents=True)  # nothing else in the state folder fails
    code, output, _ = start()
    assert (code, output["output_state"]) == (0, "started") and output["warnings"]


# --- what it never does


@pytest.mark.parametrize("crashed", [False, True])
def test_a_dry_run_changes_nothing_and_says_what_a_real_run_would_do(box, start, crashed):
    push_docs(box, DOCS)
    write_older_copy(box)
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


def test_the_token_is_on_no_command_line_or_in_tmuxs_environment(box, start):
    start()
    assert not any(TOKEN in part for command in box.commands for part in command)
    assert not any(TOKEN in value for environment in box.tmux_environments for value in (environment or {}).values())


# --- a new session, or the crashed one again


def test_a_crashed_session_is_resumed_on_the_branch_and_commit_it_was_on(box, start):
    box.git("switch", "-q", "-c", "trial/task")
    crash(box)
    box.move_main()
    head = box.git("rev-parse", "HEAD")
    code, output, _ = start()
    assert (code, output["resumed"], output["session_id"]) == (0, True, OLD_ID)
    assert box.git("rev-parse", "HEAD") == head
    record = json.loads(box.record.read_text())
    assert record["session_id"] == OLD_ID and record["resumed_at"] > 1_700_000_000
    assert box.git("branch", "--show-current") == "trial/task"


@pytest.mark.parametrize(
    "record",
    [
        None,
        "",
        "{damaged",
        "[]",
        "{}",
        '{"session_id": null}',
        '{"session_id": "not a UUID"}',
        '{"session_id": "../../etc"}',
        f'{{"session_id": "{OLD_ID}", "resumed_at": 1{"0" * 400}}}',
    ],
)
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
    box.write_record(OLD_ID)
    box.write_transcript(OLD_ID, text=transcript)
    assert main([NAME, ACCOUNT, *options], box.start_paths, run=box.run) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["resumed"] is resumed and (output["session_id"] == OLD_ID) is resumed


def test_a_new_session_after_an_empty_transcript_starts_on_the_newest_main(box, capsys):
    box.write_record(OLD_ID)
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


def test_a_copy_of_the_transcript_in_another_project_does_not_hide_the_sessions_own(box, start):
    own = crash(box, resumed_at=10_000, written_at=20_000)
    for project in ("-a-fork", "-z-fork"):
        copy = own.parent.with_name(project) / own.name
        copy.parent.mkdir()
        copy.write_text("{}\n")
        os.utime(copy, (10_001, 10_001))
    _, output, _ = start()
    assert output["resumed"] is True and output["session_id"] == OLD_ID


def test_of_two_copies_of_the_transcript_the_newest_counts_even_if_it_is_empty(box, start):
    own = crash(box, written_at=10_000)
    copy = own.parent.with_name("-another-project") / own.name
    copy.parent.mkdir()
    copy.write_text("")
    os.utime(copy, (20_000, 20_000))
    _, output, _ = start()
    assert output["resumed"] is False and output["session_id"] != OLD_ID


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


@pytest.mark.parametrize("case", ["new", "resumed", "soon ended again", "after a hand-off"])
def test_the_command_in_tmux_runs_claude_for_the_session_that_the_start_reported(box, monkeypatch, case):
    """Runs the command that start gives tmux, up to exec_named_agent_claude, so that the two halves can't drift apart."""
    transcript = None
    if case != "new":
        transcript = crash(box, resumed_at=10_000 if case == "soon ended again" else None)
    handed_off = {"previous_transcript": transcript, "fresh": True} if case == "after a hand-off" else {}
    result = start_named_agent(NAME, ACCOUNT, box.start_paths, run=box.run, **handed_off)
    calls = []
    monkeypatch.setattr(named_agent_start, "exec_named_agent_claude", lambda *arguments, **options: calls.append((arguments, options)))
    main(result.tmux_command[result.tmux_command.index("-m") + 2 :], box.start_paths, run=box.run)
    [(arguments, options)] = calls
    session = options["session"]
    assert arguments[:2] == (NAME, ACCOUNT) and (session.session_id, session.is_resume) == (result.session.session_id, case == "resumed")
    assert str(session.crashed_transcript) == (str(transcript) if case == "soon ended again" else "None")
    assert str(session.previous_transcript) == (str(transcript) if case == "after a hand-off" else "None")


# --- what runs inside tmux, and the first prompt


@pytest.fixture
def launch(box):
    """Runs what runs inside the new tmux session, up to claude. Returns claude's arguments and environment."""

    def run_exec(session=None, environment=None):
        session = session or SessionPlan(NEW_ID)
        calls = []
        exec_named_agent_claude(
            box.name, ACCOUNT, box.start_paths, environment=environment or {"PATH": "/bin", "KEPT": "yes"}, execvpe=lambda *call: calls.append(call), run=box.run, session=session
        )  # fmt: skip
        [(program, command, passed_on)] = calls
        assert program == "claude"
        return list(command), passed_on

    return run_exec


@pytest.fixture
def prompt(launch):
    return lambda **options: launch(**options)[0][-1]


@pytest.mark.parametrize(("is_resume", "flag"), [(False, f"--session-id={NEW_ID}"), (True, f"--resume={NEW_ID}")])
def test_claude_gets_its_name_and_session(launch, is_resume, flag):
    command, _ = launch(session=SessionPlan(NEW_ID, is_resume=is_resume))
    assert f"--name={NAME}" in command and flag in command
    assert sum(part.startswith(("--session-id", "--resume")) for part in command) == 1


@pytest.mark.parametrize(
    ("agent_name", "is_coder", "is_resume"),
    [
        ("trial_coder", True, False),
        ("trial_coder_2", True, True),
        ("trial_test_coder", True, False),
        (NAME, False, True),
        (NAME, False, False),
        ("trial_coder_x", False, False),
        ("nn-leader", False, False),
        ("nn-leader", False, True),
    ],
)
def test_claude_gets_the_options_for_a_coder_or_a_resumed_session_and_one_compaction_size_for_all(launch, agent_name, is_resume, is_coder):
    command, _ = launch(session=SessionPlan(NEW_ID, is_resume=is_resume))
    has_high_effort = is_coder or agent_name == "nn-leader"
    assert [part for part in command[:-1] if part.startswith("--effort")] == ["--effort=high"] * has_high_effort
    assert [part for part in command[:-1] if part.startswith("--autocompact")] == ["--autocompact=832500"]
    # A resumed session gets the newest standing text with it. A coder's parked session is often reopened, and keeps its prompt cache only if both starts had it.
    has_no_snapshot = is_coder or is_resume
    assert [part for part in command[:-1] if part.startswith("--system-prompt-snapshot")] == ["--system-prompt-snapshot=off"] * has_no_snapshot


ALL_AGENT_SETTINGS = {"idleCompaction": False, "showThinkingSummaries": True}  # whatever the config gives the agent
NO_CLAUDE_AI_PLUGINS = {"syncClaudeAiPlugins": False, "syncClaudeAiSkills": False}
NO_UNUSED_TOOLS = {
    "disableClaudeAiConnectors": True,
    "disableWorkflows": True,
    "disableBundledSkills": True,
    "permissions": {"deny": ["ReportFindings", "ScheduleWakeup", "Agent(Plan)", "Agent(statusline-setup)"]},
}
NO_ARTIFACTS = {"disableArtifact": True}


def read_settings(command):
    """The JSON object after each --settings before the first prompt."""
    return [json.loads(command[place + 1]) for place, part in enumerate(command[:-1]) if part.startswith("--settings")]


@pytest.mark.parametrize("is_resume", [False, True], ids=["new", "resumed"])
@pytest.mark.parametrize("agent_name", [NAME, "trial_coder", "nn-leader"])
def test_claude_loads_only_the_plugins_and_tools_that_the_config_gives_the_agent(box, launch, agent_name, is_resume):
    found = {}
    for case, plugins_agents, artifacts_agents in [
        ("no keys", None, None),  # None leaves the key out
        ("another agent", ["other"], ["other"]),
        ("plugins", "all", None),
        ("artifacts", None, "all"),
        ("both", ["other", box.name], ["other", box.name]),
    ]:
        box.write_config(claude_ai_plugins_agents=plugins_agents, claude_ai_artifacts_agents=artifacts_agents)
        found[case] = read_settings(launch(session=SessionPlan(NEW_ID, is_resume=is_resume))[0])
    if agent_name == "nn-leader":  # it keeps every tool
        without_plugins = [ALL_AGENT_SETTINGS | NO_CLAUDE_AI_PLUGINS]
        assert found == {
            "no keys": without_plugins,
            "another agent": without_plugins,
            "plugins": [ALL_AGENT_SETTINGS],
            "artifacts": without_plugins,
            "both": [ALL_AGENT_SETTINGS],
        }
    else:
        nothing_given = [ALL_AGENT_SETTINGS | NO_CLAUDE_AI_PLUGINS | NO_UNUSED_TOOLS | NO_ARTIFACTS]
        assert found == {
            "no keys": nothing_given,
            "another agent": nothing_given,
            "plugins": [ALL_AGENT_SETTINGS | NO_UNUSED_TOOLS | NO_ARTIFACTS],
            "artifacts": [ALL_AGENT_SETTINGS | NO_CLAUDE_AI_PLUGINS | NO_UNUSED_TOOLS],
            "both": [ALL_AGENT_SETTINGS | NO_UNUSED_TOOLS],
        }


def test_claude_gets_the_token_and_drive_folder_in_its_environment_only(launch):
    command, environment = launch()
    assert environment["GH_TOKEN"] == TOKEN and environment["NN_GDOCS_DEFAULT_FOLDER"] == "FOLDER" and environment["KEPT"] == "yes"
    assert not any(TOKEN in part for part in command)


@pytest.mark.parametrize("is_resume", [False, True], ids=["new", "resumed"])
@pytest.mark.parametrize("agent_name", [NAME, "trial_coder", "nn-leader"])
def test_claude_gets_the_environment_given_and_only_the_promised_changes(box, launch, agent_name, is_resume):
    def read_environment(given):
        return launch(environment=given, session=SessionPlan(NEW_ID, is_resume=is_resume))[1]

    given = {"PATH": "/bin", "KEPT": "yes"}
    state_folder = box.start_paths.state_folder
    promised = {
        **given,
        "GH_TOKEN": TOKEN,
        "NN_AGENT_NAME": agent_name,
        "IS_DEMO": "1",
        "NN_GDOCS_DEFAULT_FOLDER": "FOLDER",
        "NN_GDOCS_ACCOUNT": "claude",
        "AGENT_STATE": str(state_folder / agent_name),
        "CLAUDE_CODE_TMPDIR": str(state_folder / "claude_tmp" / agent_name),
    }
    assert read_environment(given) == promised
    of_another_agent = {"NN_AGENT_NAME": "another_agent", "NN_GDOCS_ACCOUNT": "agy", "AGENT_STATE": str(state_folder / "another_agent")}
    assert read_environment({**given, **of_another_agent}) == promised
    folder = box.start_paths.nn_gdocs_bin_folder
    folder.mkdir()
    assert read_environment(given) == {**promised, "PATH": f"{folder}:/bin"}


GIVEN_TOKENS = {variable: "github_pat_given" for variable in GITHUB_TOKEN_VARIABLES}


@pytest.mark.parametrize("given", [{}, GIVEN_TOKENS], ids=["no token given", "tokens given"])
def test_claude_gets_no_token_when_ghs_saved_sign_in_is_the_agents_account(box, launch, given):
    environment = {"PATH": "/bin", "KEPT": "yes"}
    _, with_token = launch(environment=environment)
    box.saved_sign_in = ACCOUNT
    box.open_pull_requests = PULL
    command, passed_on = launch(environment={**environment, **given})
    assert with_token.pop("GH_TOKEN") == TOKEN and passed_on == with_token
    assert PULL in command[-1] and not any(TOKEN in part or "github_pat_given" in part for part in command)


def is_gh_config(command):
    return command[:3] == ["gh", "config", "get"]


NOT_THE_AGENTS_SIGN_IN = {
    "another account": lambda box: setattr(box, "saved_sign_in", "someone-else"),
    "an account whose name only starts the same": lambda box: setattr(box, "saved_sign_in", ACCOUNT + "-2"),
    "no saved sign-in": lambda box: None,
    "gh hangs": lambda box: box.answers.append(answer(is_gh_config, error=subprocess.TimeoutExpired("gh", 1))),
    "no gh": lambda box: box.answers.append(answer(is_gh_config, error=FileNotFoundError("gh"))),
}


@pytest.mark.parametrize("change", NOT_THE_AGENTS_SIGN_IN.values(), ids=NOT_THE_AGENTS_SIGN_IN)
def test_claude_gets_only_the_token_files_token_when_ghs_saved_sign_in_is_not_the_agents(box, launch, change):
    change(box)
    _, environment = launch(environment={"PATH": "/bin", **GIVEN_TOKENS})
    assert {variable: environment[variable] for variable in GITHUB_TOKEN_VARIABLES & set(environment)} == {"GH_TOKEN": TOKEN}


@pytest.mark.parametrize("state_folder_exists", [True, False])
def test_claude_gets_a_folder_of_its_own_for_temporary_files(box, launch, state_folder_exists):
    if not state_folder_exists:
        box.start_paths.state_folder.rmdir()
    folder = box.start_paths.state_folder / "claude_tmp" / NAME
    given = {"PATH": "/bin", "CLAUDE_CODE_TMPDIR": "/elsewhere"}
    assert launch(environment=given)[1]["CLAUDE_CODE_TMPDIR"] == str(folder)
    assert folder.is_dir() and folder.stat().st_mode & 0o777 == 0o700
    (folder / "kept").write_text("from the last session")
    assert launch(environment=given)[1]["CLAUDE_CODE_TMPDIR"] == str(folder)
    assert (folder / "kept").read_text() == "from the last session"


def test_a_temporary_folder_that_others_could_read_is_closed_to_them(box, launch):
    folder = box.start_paths.state_folder / "claude_tmp" / NAME
    folder.mkdir(parents=True)
    folder.chmod(0o755)
    assert launch()[1]["CLAUDE_CODE_TMPDIR"] == str(folder)
    assert folder.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("in_the_way", ["claude_tmp", f"claude_tmp/{NAME}"])
@pytest.mark.parametrize("given", [{"PATH": "/bin"}, {"PATH": "/bin", "CLAUDE_CODE_TMPDIR": "/elsewhere"}], ids=["not given", "given"])
def test_claude_starts_without_the_variable_when_its_folder_cannot_be_made(box, launch, in_the_way, given):
    file = box.start_paths.state_folder / in_the_way
    file.parent.mkdir(exist_ok=True)
    file.write_text("a file where the folder should be")
    command, environment = launch(environment=given)
    assert "CLAUDE_CODE_TMPDIR" not in environment and environment["GH_TOKEN"] == TOKEN and f"--name={NAME}" in command


@pytest.mark.parametrize("config", [None, "{}", "{damaged", "[]", '{"folder_id": ""}'])
def test_without_a_folder_id_there_is_no_default_drive_folder(box, launch, config):
    box.config.unlink()
    if config:
        box.config.write_text(config)
    assert "NN_GDOCS_DEFAULT_FOLDER" not in launch()[1]


@pytest.mark.parametrize("is_resume", [False, True], ids=["new", "resumed"])
@pytest.mark.parametrize("case", ["all can be read", "long rows", "nothing can be read", "an unexpected failure"])
def test_the_prompt_says_when_the_scratch_folder_is_emptied_and_where_to_keep_files(box, prompt, is_resume, case):
    if case == "long rows":
        make_rows_long(box)
    if case == "nothing can be read":
        box.answers.append(answer(lambda command: is_gdocs(command) or is_gh(command)))
    if case == "an unexpected failure":
        build_fails(box, is_gdocs)
    text = " ".join(prompt(session=SessionPlan(OLD_ID, is_resume=is_resume)).split())
    assert "scratch folder" in text and "90 minutes" in text
    assert re.search(rf"~/\.local/state/nn-agents/{NAME}(?![\w-])", text)


@pytest.mark.parametrize("is_resume", [False, True], ids=["new", "resumed"])
def test_a_time_in_the_prompt_is_the_current_pacific_time(prompt, is_resume):
    now = lambda: f"{datetime.now(ZoneInfo('America/Los_Angeles')):%Y-%m-%d %H:%M %Z}"
    before = now()
    text = prompt(session=SessionPlan(OLD_ID, is_resume=is_resume))
    times = re.findall(r"\d{4}-\d\d-\d\d \d\d:\d\d\b(?: \w+)?", text)
    assert set(times) <= {before, now()} and (times or is_resume)


FAILURES = {
    "exits 1": {},
    "not on PATH": {"error": FileNotFoundError("nn-gdocs")},
    "hangs": {"error": subprocess.TimeoutExpired("nn-gdocs", 1)},
    "prints no JSON": {"returncode": 0, "stdout": "oops"},
}


@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES)
def test_when_google_docs_and_github_fail_the_agent_starts_and_is_told_what_is_missing(stocked, prompt, failure):
    healthy = prompt()
    stocked.answers.append(answer(lambda command: is_gdocs(command) or is_gh(command), **failure))
    text = prompt()
    assert text.startswith("Start up as trial.") and "launch command" in text.splitlines()[-1] and "untracked_file" in text
    assert all(part in healthy and part not in text for part in (PULL, "OWN FREE TITLE"))
    assert_says_that_a_part_is_missing(text, healthy)


def test_a_google_docs_sign_in_that_is_not_ok_is_told_to_the_agent(box, prompt):
    healthy = prompt()
    status = json.dumps({"accounts": [{"account": "claude", "status": "expired"}]})
    box.answers.append(answer(lambda command: command[-2:] == ["auth", "status"], returncode=0, stdout=status))
    assert "expired" in prompt() and "expired" not in healthy


def test_a_token_of_another_account_is_told_to_the_agent(box, prompt):
    box.login = "someone-else"
    assert "someone-else" in prompt()


def build_fails(box, match):
    """The contract lists how a program can fail. An exception of any other kind is one that the tool can't expect."""
    box.answers.append(answer(match, error=RuntimeError("nobody planned for this")))


def test_the_session_after_a_repeated_crash_is_told_where_the_last_transcript_is(box, prompt):
    transcript = crash(box)
    text = prompt(session=SessionPlan(NEW_ID, crashed_transcript=transcript))
    assert text.startswith("Start up as trial.") and str(transcript) in text


# --- --previous_transcript


@pytest.mark.parametrize("is_relative", [False, True], ids=["absolute", "relative"])
def test_previous_transcript_starts_a_new_session_that_is_told_to_read_the_dialog(box, start_and_read_prompt, monkeypatch, is_relative):
    transcript = write_noted_transcript(box, OLD_ID)
    moved = box.folder / "from another machine" / f"{OLD_ID}.jsonl"
    moved.parent.mkdir()
    transcript.rename(moved)
    crash(box)  # without the option, this session would be resumed
    newest = box.move_main()
    monkeypatch.chdir(box.folder)
    output, text = start_and_read_prompt("--previous_transcript", str(moved.relative_to(box.folder) if is_relative else moved))
    assert output["resumed"] is False and output["session_id"] != OLD_ID and box.git("rev-parse", "HEAD") == newest
    assert text.startswith("Start up as trial.") and "launch command" in text.splitlines()[-1]
    assert_holds_the_last_session(box, text)


def assert_says_that_there_is_no_dialog(text, healthy, transcript):
    """healthy is the prompt of a start that made the file. Only what it lacks can be about the failure."""
    told = [line for line in text.splitlines() if line not in healthy.splitlines()]
    assert any(re.search(r"\bdialog\b", line) and re.search(r"\b(no|not|cannot|missing|failed)\b|n't\b", line) for line in told), told
    assert str(transcript) in "\n".join(told)


@pytest.mark.parametrize(("kind", "has_note"), [("missing", True), ("a folder", False)], ids=["missing, with a note", "a folder, without a note"])
def test_a_previous_transcript_that_cannot_be_used_is_said_and_the_agent_starts(box, start_and_read_prompt, kind, has_note):
    _, healthy = start_and_read_prompt("--previous_transcript", str(write_noted_transcript(box, OLD_ID)))
    box.tmux.clear()
    crash(box)
    path = box.folder / f"{NEW_ID}.jsonl"
    if has_note:
        box.write_note(NEW_ID, NOTE)
    if kind == "a folder":
        path.mkdir()
    output, text = start_and_read_prompt("--previous_transcript", str(path))
    assert output["resumed"] is False and output["session_id"] != OLD_ID and box.tmux == {NAME}
    assert text.startswith("Start up as trial.") and str(path) in text and (NOTE in text) is has_note
    assert_says_that_there_is_no_dialog(text, healthy, path)


def test_a_dry_run_with_previous_transcript_changes_nothing_and_reports_a_new_session(box, start):
    transcript = crash(box)
    before = box.files_and_contents()
    code, output, _ = start("--dry-run", "--previous_transcript", str(transcript))
    assert (code, output["output_state"], output["resumed"]) == (0, "started", False) and output["session_id"] != OLD_ID
    assert box.started() == [] and box.files_and_contents() == before


def test_previous_transcript_without_a_path_is_a_bad_argument(box, capsys):
    with pytest.raises(SystemExit) as exit_info:
        main([NAME, ACCOUNT, "--previous_transcript"], box.start_paths, run=box.run)
    assert exit_info.value.code == 2 and capsys.readouterr().out == "" and box.commands == []


def test_start_named_agent_with_a_previous_transcript_starts_a_new_session(box):
    transcript = crash(box)
    assert start_named_agent(NAME, ACCOUNT, box.start_paths, run=box.run, previous_transcript=transcript).session.is_resume is False


# --- the session list


def assert_start_line(line, session_id, *, resumed=False, previous=None):
    assert datetime.fromisoformat(line["at"]).tzinfo is not None
    assert {**line, "at": None} == {"event": "start", "at": None, "session_id": session_id, "resumed": resumed, "previous_session_id": previous}


def test_each_start_adds_one_line_to_the_session_list(box, start):
    first = start()[1]["session_id"]
    box.tmux.clear()
    box.write_transcript(first)
    assert start()[1]["resumed"] is True
    box.tmux.clear()
    transcript = write_noted_transcript(box, OLD_ID)
    last = start("--previous_transcript", str(transcript))[1]["session_id"]
    lines = box.session_list()
    assert len(lines) == 3
    assert_start_line(lines[0], first)
    assert_start_line(lines[1], first, resumed=True)
    assert_start_line(lines[2], last, previous=OLD_ID)


def test_a_start_makes_the_agents_folder_if_it_is_missing_and_a_dry_run_does_not(box, start):
    assert start("--dry-run")[0] == 0 and not box.record.parent.exists()
    code, output, _ = start()
    assert (code, output["warnings"]) == (0, []) and all(file.is_file() for file in (box.record, box.session_list_file, box.standing_text))


@pytest.mark.parametrize(("agent_name", "other"), [(NAME, f"{NAME}_coder"), (f"{NAME}_coder", NAME)])
def test_a_start_and_a_hand_off_leave_the_folder_of_an_agent_with_a_similar_name_alone(stocked, start, close, read_prompt, other):
    folder = stocked.start_paths.state_folder / other
    folder.mkdir()
    files = [stocked.record, stocked.session_list_file, stocked.park_log, stocked.dialog, stocked.first_prompt, stocked.standing_text]
    for file in files:
        (folder / file.name).write_text(f"OF {other}")
    session_id = start()[1]["session_id"]
    write_noted_transcript(stocked, session_id)
    close(session_id, hand_off=True)
    assert_holds_the_last_session(stocked, read_prompt(stocked.started()[-1]))
    assert {file.name: file.read_text() for file in folder.iterdir()} == {file.name: f"OF {other}" for file in files}


def test_a_start_that_fails_in_tmux_adds_no_line_to_the_session_list(box, start):
    start()
    box.tmux.clear()
    before = box.session_list()
    box.answers.append(answer(is_new_session))
    assert start("--fresh")[0] == 2 and box.session_list() == before


# --- transcript links: a second name for each transcript


STAMPED, NAMED = {"type": "user", "timestamp": "2026-12-26T15:59:30.000Z"}, {"type": "agent-name", "agentName": "some_agent"}
LINK_NAME = f"2026-12-26_0759__some_agent__{OLD_ID}.jsonl"


def transcript_lines(records):
    return "".join(json.dumps(record, separators=(",", ":")) + "\n" for record in records)  # without spaces, as Claude Code writes it


def write_nn_transcript(box, *records, session_id=OLD_ID, folder="projects/-home-someone-NN-worktrees-some-agent"):
    """Replaces the whole file, as a newer copy from the Mac does."""
    file = box.folder / folder / f"{session_id}.jsonl"
    file.parent.mkdir(parents=True, exist_ok=True)
    new = file.with_suffix(".new")
    new.write_text(transcript_lines(records))
    return new.replace(file)


@pytest.fixture
def start_again(box, start):
    """Starts a new session. Returns the names in the folder of transcript links, and the start's JSON object."""

    def run_start(*options):
        box.tmux.clear()
        code, output, _ = start("--fresh", *options)
        assert code == 0
        folder = box.start_paths.transcript_links_folder
        return sorted(file.name for file in folder.iterdir()) if folder.is_dir() else [], output

    return run_start


UNSTAMPED = {"type": "summary"}
LINK_NAMES = {
    "neither in the first line": ([UNSTAMPED, NAMED, STAMPED], "2026-12-26_0759__some_agent"),
    "the first of several": (
        [STAMPED, NAMED, {**STAMPED, "timestamp": "2026-12-26T20:00:00.000Z"}, {**NAMED, "agentName": "later"}],
        "2026-12-26_0759__some_agent",
    ),
    "no agentName": ([STAMPED], "2026-12-26_0759__unnamed"),
    "only names that can't be used": ([STAMPED, {**NAMED, "agentName": "../a b"}, {**NAMED, "agentName": "müller"}], "2026-12-26_0759__unnamed"),
    "a usable name after one that isn't": ([STAMPED, {**NAMED, "agentName": "../a b"}, {**NAMED, "agentName": "Agent-2_b"}], "2026-12-26_0759__Agent-2_b"),
    "both in line 60": ([UNSTAMPED] * 59 + [{**STAMPED, **NAMED}], "2026-12-26_0759__some_agent"),
    "agentName in line 61": ([STAMPED] + [UNSTAMPED] * 59 + [NAMED], "2026-12-26_0759__some_agent"),
    "agentName in line 205 and another below": (
        [STAMPED] + [UNSTAMPED] * 203 + [NAMED] + [UNSTAMPED] * 9 + [{**NAMED, "agentName": "later"}],
        "2026-12-26_0759__some_agent",
    ),
    "no agentName in many lines": ([STAMPED] + [UNSTAMPED] * 299, "2026-12-26_0759__unnamed"),
    "the last minute of a Pacific day": ([{**STAMPED, "timestamp": "2026-12-27T07:59:59.999Z"}], "2026-12-26_2359__unnamed"),
    "the first minute of a Pacific day": ([{**STAMPED, "timestamp": "2026-12-27T08:00:00.000Z"}], "2026-12-27_0000__unnamed"),
    "summer time": ([{**STAMPED, "timestamp": "2026-07-01T06:59:59.000Z"}], "2026-06-30_2359__unnamed"),
}


@pytest.mark.parametrize(("records", "name"), LINK_NAMES.values(), ids=LINK_NAMES)
def test_a_transcript_link_is_named_by_its_time_agent_and_session(box, start_again, records, name):
    write_nn_transcript(box, *records)
    names, output = start_again()
    assert names == [f"{name}__{OLD_ID}.jsonl"] and output["warnings"] == []


def test_a_transcript_without_a_timestamp_waits_for_a_later_start(box, start_again):
    write_nn_transcript(box, NAMED, *[UNSTAMPED] * 59, STAMPED)  # it is in line 61
    names, output = start_again()
    assert names == [] and output["warnings"] == []
    write_nn_transcript(box, NAMED, STAMPED)
    assert start_again()[0] == [LINK_NAME]


@pytest.mark.parametrize("line_of_the_name", [2, 205])
def test_a_link_called_unnamed_gets_the_name_that_its_transcript_gets_later(box, start_again, line_of_the_name):
    file = write_nn_transcript(box, STAMPED)
    assert start_again()[0] == [LINK_NAME.replace("some_agent", "unnamed")]
    with file.open("a") as stream:
        stream.write(transcript_lines([UNSTAMPED] * (line_of_the_name - 2) + [NAMED]))
    names, output = start_again()
    assert names == [LINK_NAME] and output["warnings"] == []
    assert (box.start_paths.transcript_links_folder / LINK_NAME).samefile(file)


NN_FOLDERS = ["-home-someone-NN", "-home-someone-NN-worktrees", "-home-someone-NN-worktrees-x", "-Users-someone-NN", "-Users-someone-NN-worktrees-x"]
OTHER_FOLDERS = [  # these could hold the user's private conversations
    "-Users-someone-private-NN",
    "-home-someone-private-NN-worktrees-x",
    "-Users-someone-NNother",
    "-home-someone-NN-src",
    "-home-someone-NN-worktreesother",
    "-Users-someone-other",
    "-srv-home-someone-NN",
    "-srv-someone-NN",
    "NN",
]


@pytest.mark.parametrize("parent", ["projects", "state/mac-transcripts"])
def test_only_transcripts_of_nn_folders_get_a_link(box, start_again, parent):
    ids = [f"{number:02}{OLD_ID[2:]}" for number in range(len(NN_FOLDERS + OTHER_FOLDERS))]
    for session_id, folder in zip(ids, NN_FOLDERS + OTHER_FOLDERS, strict=True):
        write_nn_transcript(box, STAMPED, NAMED, session_id=session_id, folder=f"{parent}/{folder}")
    assert start_again()[0] == [LINK_NAME.replace(OLD_ID, session_id) for session_id in ids[: len(NN_FOLDERS)]]


def test_two_sessions_whose_ids_begin_alike_both_keep_their_links(box, start_again):
    ids = sorted([OLD_ID, OLD_ID[:-1] + "0"])
    files = [write_nn_transcript(box, STAMPED, NAMED, session_id=session_id) for session_id in ids]
    names = [LINK_NAME.replace(OLD_ID, session_id) for session_id in ids]
    for _ in range(2):
        assert start_again()[0] == names
        assert all((box.start_paths.transcript_links_folder / name).samefile(file) for name, file in zip(names, files, strict=True))


def test_a_resumed_session_gets_its_link_too(box, start):
    file = write_nn_transcript(box, STAMPED, NAMED)
    box.write_record(OLD_ID)
    code, output, _ = start()
    assert (code, output["resumed"], output["warnings"]) == (0, True, [])
    assert (box.start_paths.transcript_links_folder / LINK_NAME).samefile(file)


def test_a_transcript_link_follows_its_transcript_and_outlives_it(box, start_again):
    file = write_nn_transcript(box, STAMPED, NAMED)
    assert start_again()[0] == [LINK_NAME]
    with file.open("a") as stream:
        stream.write("WRITTEN LATER\n")
    assert start_again()[0] == [LINK_NAME]  # and no second link
    whole = file.read_text()
    file.unlink()
    assert start_again()[0] == [LINK_NAME]
    assert "WRITTEN LATER" in whole and (box.start_paths.transcript_links_folder / LINK_NAME).read_text() == whole


@pytest.mark.parametrize("older", [[STAMPED, NAMED], [STAMPED]], ids=["same name", "the older copy had no agentName"])
def test_a_newer_copy_from_the_mac_takes_over_the_link(box, start_again, older):
    folder = "state/mac-transcripts/-Users-someone-NN"
    write_nn_transcript(box, *older, folder=folder)
    assert len(start_again()[0]) == 1
    newer = write_nn_transcript(box, STAMPED, NAMED, {"type": "user", "text": "NEWER"}, folder=folder)
    assert start_again()[0] == [LINK_NAME]
    assert (box.start_paths.transcript_links_folder / LINK_NAME).samefile(newer)


def test_a_transcript_with_a_hard_link_elsewhere_still_gets_its_own(box, start_again):
    file = write_nn_transcript(box, STAMPED, NAMED)
    (box.folder / "pushed.jsonl").hardlink_to(file)  # as mac_files_push makes on the Mac
    for _ in range(2):
        assert start_again()[0] == [LINK_NAME]
        assert (box.start_paths.transcript_links_folder / LINK_NAME).samefile(file)


@pytest.mark.parametrize("newer", [0, 1], ids=["first folder newer", "second folder newer"])
def test_of_two_files_of_a_session_the_one_changed_last_has_the_link(box, start_again, newer):
    agents = ["some_agent", "forked"]
    files = [write_nn_transcript(box, STAMPED, {**NAMED, "agentName": agent}, folder=f"projects/-home-someone-NN-worktrees-{agent}") for agent in agents]

    def check_link(expected):
        name = f"2026-12-26_0759__{agents[expected]}__{OLD_ID}.jsonl"
        assert start_again()[0] == [name]
        assert (box.start_paths.transcript_links_folder / name).samefile(files[expected])

    changed_at = files[0].stat().st_mtime - 1000
    os.utime(files[1 - newer], (changed_at, changed_at))
    os.utime(files[newer], (changed_at + 100, changed_at + 100))
    check_link(newer)
    check_link(newer)
    with files[1 - newer].open("a") as stream:
        stream.write("WRITTEN LATER\n")
    check_link(1 - newer)


def test_an_agent_starts_with_a_warning_when_its_transcripts_cannot_be_linked(box, start_again):
    write_nn_transcript(box, STAMPED, NAMED)
    box.start_paths.transcript_links_folder.write_text("a file where the folder should be")
    _, output = start_again()
    assert output["output_state"] == "started" and len(output["warnings"]) == 1 and box.tmux == {NAME}


@pytest.mark.parametrize("case", ["--dry-run", "tmux fails"])
def test_without_a_started_session_nothing_is_linked(box, start, case):
    write_nn_transcript(box, STAMPED, NAMED)
    if case == "tmux fails":
        box.answers.append(answer(is_new_session))
    assert start(*(["--dry-run"] if case == "--dry-run" else []))[0] == (0 if case == "--dry-run" else 2)
    assert not box.start_paths.transcript_links_folder.exists()


# --- what a new session is told about the last one and about its work


NOTE = "Parked: the tests are pushed.\n\n- Waiting for the müller review of `a\\_b`\n    - an indented line\n\nNext: read | the | reply."
LAST_TEXT = "THE LAST TEXT, which is only `half`\n    of the note."
TASKS_HEADER = "| ID | Title | Owner | $task_progress | #blocked_by | NN_savings | NN_cost | Next step |\n| --- | --- | --- | --- | --- | --- | --- | --- |\n"
TASKS = (
    TASKS_HEADER
    + "| own-free | OWN FREE TITLE | trial | $agent_task_priced | none | 5 | 1 | OWN FREE STEP |\n"
    + "| own-waiting | OWN WAITING TITLE | trial | $agent_task_proposed | event |  |  | OWN WAITING STEP |\n"
    + "| own-asks | OWN ASKS TITLE | trial | $agent_task_proposed | user, own-free |  |  | OWN ASKS STEP |\n"
    + "| own-done | OWN DONE TITLE | trial | $agent_task_done | none |  |  | OWN DONE STEP |\n"
    + "| of-other | OTHER TITLE | other | $agent_task_priced | none | 5 | 1 | OTHER STEP |\n"
    + "| free | UNCLAIMED TITLE | unclaimed | $agent_task_priced | none | 50 | 1 | UNCLAIMED STEP |\n"
)
PULL = "https://github.com/nedsnodes/NN/pull/7 PULL IN NN trial/task"


def without_times(text):
    return re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d P[SD]T", "TIME", text)


def says(content, stop_reason=None, **fields):
    """A record of the agent's. Its turn goes on after a tool call, or with the stop_reason tool_use, and otherwise ends."""
    stop_reason = stop_reason or ("tool_use" if any(block["type"] == "tool_use" for block in content) else "end_turn")
    return {"type": "assistant", "message": {"role": "assistant", "content": content, "stop_reason": stop_reason}, **fields}


def write_noted_transcript(box, session_id, note=NOTE, last_text=LAST_TEXT, after=()):
    """The transcript of a session, and its session handoff note. Without a note there is no file."""
    if note is None:
        box.note_file(session_id).unlink(missing_ok=True)
    else:
        box.write_note(session_id, note)
    records = [
        {"type": "user", "message": {"role": "user", "content": "THE USER SPOKE"}, "origin": {"kind": "human"}},
        says([{"type": "text", "text": "AN EARLIER MESSAGE"}], "tool_use"),
        says([{"type": "tool_use", "name": "Bash", "input": {"command": "A TOOL CALL"}}]),
        {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "A TOOL RESULT"}]}},
        says([{"type": "text", "text": last_text}]),
        *after,
    ]
    return box.write_transcript(session_id, text="".join(json.dumps(record) + "\n" for record in records))


@pytest.fixture
def stocked(box):
    """The machine has something for every part of the prompt."""
    box.docs[TASKS_ID] = TASKS.replace("| trial |", f"| {box.name} |")
    box.open_pull_requests = PULL + "\n"
    (box.worktree / "untracked_file").write_text("new")
    return box


@pytest.fixture
def close(stocked):
    """Ends the running session with the park helper, as a park or a hand-off."""

    def run_helper(session_id, *, hand_off=False, **options):
        stocked.start_session(sessionId=session_id)
        before = len(stocked.gdocs_commands())
        code = run_named_agent_park_helper(
            stocked.name, ACCOUNT, hand_off=hand_off, paths=stocked.park_paths, run=stocked.run, sleep=stocked.sleep, log=lambda line: None, **options
        )
        assert (code, stocked.alerts) == (0, [])
        assert hand_off or len(stocked.gdocs_commands()) == before  # the start after a hand-off exports the instructions

    return run_helper


@pytest.fixture
def parked(stocked, start, close):
    """trial has parked, and left a session handoff note."""
    stocked.session_id = start()[1]["session_id"]
    stocked.transcript = write_noted_transcript(stocked, stocked.session_id)
    close(stocked.session_id)
    return stocked


def assert_holds_the_last_session(box, text):
    assert NOTE in text and str(box.dialog) in text and "AN EARLIER MESSAGE" not in text and "THE LAST TEXT" not in text
    dialog = box.dialog.read_text()
    assert all(said in dialog for said in ("THE USER SPOKE", LAST_TEXT)) and not any(
        gone in dialog for gone in ("AN EARLIER MESSAGE", "A TOOL CALL", "A TOOL RESULT", "AN OLDER DIALOG")
    )


@pytest.mark.parametrize("ending", ["park", "hand-off", "crash that isn't resumed", "crash soon after a resume"])
def test_the_next_new_session_holds_the_note_of_the_last_one_however_that_ended(stocked, start, close, read_prompt, ending):
    stocked.write_state(stocked.dialog, "AN OLDER DIALOG")
    old = start()[1]["session_id"]
    write_noted_transcript(stocked, old)
    stocked.tmux.clear()
    if ending == "crash soon after a resume":
        assert start()[1]["resumed"] is True
        write_noted_transcript(stocked, old)
        stocked.tmux.clear()
    if ending in ("park", "hand-off"):
        close(old, hand_off=ending == "hand-off")
    if ending != "hand-off":  # whose helper has started it already
        assert start(*(["--fresh"] if ending == "crash that isn't resumed" else []))[0] == 0
    assert_holds_the_last_session(stocked, read_prompt(stocked.started()[-1]))
    last = stocked.session_list()[-1]
    assert last["session_id"] != old
    assert_start_line(last, last["session_id"], previous=old)


def test_the_last_line_of_the_session_list_names_the_previous_session(stocked, start, close, read_prompt):
    """A session's ID can change while it runs. The end line then names another session than the start line."""
    write_noted_transcript(stocked, start()[1]["session_id"], note="THE NOTE OF AN OLDER SESSION")
    write_noted_transcript(stocked, OLD_ID)
    close(OLD_ID)
    start()
    text = read_prompt(stocked.started()[-1])
    assert_holds_the_last_session(stocked, text)
    assert "THE NOTE OF AN OLDER SESSION" not in text


def test_previous_transcript_names_the_previous_session_instead(parked, start_and_read_prompt):
    write_noted_transcript(parked, parked.session_id, note="THE NOTE OF THE PARKED SESSION")
    _, text = start_and_read_prompt("--previous_transcript", str(write_noted_transcript(parked, OLD_ID)))
    assert_holds_the_last_session(parked, text)
    assert "THE NOTE OF THE PARKED SESSION" not in text


@pytest.mark.parametrize("ending", ["park", "hand-off", "crash that isn't resumed", "--previous_transcript"])
def test_the_note_of_an_older_session_or_of_another_agent_is_not_taken(stocked, start, close, read_prompt, ending):
    old = start()[1]["session_id"]
    transcript = write_noted_transcript(stocked, old, note=None)
    stocked.write_note(OLD_ID, "ANOTHER NOTE of an older session")
    stocked.write_note(old, "ANOTHER NOTE of another agent", name="other")
    if ending in ("park", "hand-off"):
        close(old, hand_off=ending == "hand-off")
    stocked.tmux.discard(NAME)
    if ending != "hand-off":
        options = {"park": [], "--previous_transcript": ["--previous_transcript", str(transcript)]}.get(ending, ["--fresh"])
        assert start(*options)[0] == 0
    text = read_prompt(stocked.started()[-1])
    assert LAST_TEXT in text and "ANOTHER NOTE" not in text


@pytest.mark.parametrize(
    ("written_at", "shown"), [("2026-07-01T18:30:00+00:00", "2026-07-01 11:30 PDT"), ("2026-12-01T18:30:00+00:00", "2026-12-01 10:30 PST")]
)
def test_the_note_comes_with_the_time_when_it_was_written(parked, start_and_read_prompt, written_at, shown):
    moment = datetime.fromisoformat(written_at).timestamp()
    os.utime(parked.note_file(parked.session_id), (moment, moment))
    assert shown in start_and_read_prompt()[1]


@pytest.mark.parametrize("note", [None, "", "\n"], ids=["no file", "empty", "only a line end"])
def test_without_a_note_the_prompt_says_so_and_holds_the_agents_last_text(parked, start_and_read_prompt, prompt, note):
    healthy = prompt(session=SessionPlan(NEW_ID, previous_transcript=parked.transcript))
    write_noted_transcript(parked, parked.session_id, note=note)
    _, text = start_and_read_prompt()
    assert LAST_TEXT in text and LAST_TEXT not in healthy
    assert all(said in parked.dialog.read_text() for said in ("THE USER SPOKE", "AN EARLIER MESSAGE", LAST_TEXT))
    told = [line for line in text.splitlines() if line not in healthy.splitlines()]
    assert any(re.search(r"\bnote\b", line) and re.search(r"\b(no|not|without|missing|empty|never)\b|n't\b", line) for line in told), told


def test_a_new_session_is_told_who_it_is_and_where_its_work_stands(parked, start_and_read_prompt):
    _, text = start_and_read_prompt()
    assert text.startswith("Start up as trial.") and "launch command" in text.splitlines()[-1]
    assert "gh api user" in text and ACCOUNT in text and "auth status" in text
    assert "untracked_file" in text and PULL in text
    for task in ("own-free", "OWN FREE TITLE", "OWN FREE STEP", "own-waiting", "OWN WAITING TITLE", "event", "OWN WAITING STEP", "own-asks", "OWN ASKS STEP"):
        assert task in text
    assert re.search(r"\buser\b.*\bown-free\b", text)  # the blockers of own-asks
    assert not any(other in text for other in ("OWN DONE", "OTHER TITLE", "UNCLAIMED TITLE", "A TOOL RESULT"))


FAILS = pytest.mark.parametrize("fails", [False, True], ids=["all can be read", "an unexpected failure"])


@pytest.mark.parametrize("agent_name", ["nn-leader"])
@FAILS
def test_nn_leader_gets_the_same_prompt_as_any_agent(stocked, prompt, fails):
    stocked.instruct(WITH_BOTH_PARTS)
    session = SessionPlan(NEW_ID, previous_transcript=write_noted_transcript(stocked, OLD_ID))
    if fails:
        build_fails(stocked, is_gdocs)
    of_leader = prompt(session=session)
    other = "some-agent"
    shutil.copytree(stocked.worktree, stocked.worktree.with_name(other), symlinks=True)
    shutil.copy(stocked.instructions, stocked.instructions.with_name(f"{other}__instructions.md"))
    stocked.write_note(OLD_ID, NOTE, name=other)
    stocked.docs[TASKS_ID] = stocked.docs[TASKS_ID].replace("| nn-leader |", f"| {other} |")
    stocked.name = other
    of_other = prompt(session=session)
    assert of_leader.startswith("Start up as nn-leader.") and of_other.startswith(f"Start up as {other}.")
    without_names = [re.sub(f"nn-leader|{other}", "NAME", without_times(text)) for text in (of_leader, of_other)]
    assert without_names[0] == without_names[1]
    assert fails or all(part in of_leader for part in (NOTE, "untracked_file", PULL, "OWN FREE TITLE"))


@pytest.mark.parametrize("agent_name", ["nn-leader"])
@FAILS
def test_a_prompt_that_tells_the_agent_to_park_says_that_nn_leader_never_does(box, prompt, fails):
    if fails:
        build_fails(box, is_gdocs)
    parts = [line for line in prompt().splitlines() if re.search(r"\bpark\b", line)]  # a part of the prompt is one line
    assert all(re.search(r"\bnn-leader never parks\b[^.]*\bends its turn\b", part) for part in parts), parts


def test_a_row_names_only_the_blockers_that_still_block_it(parked, start_and_read_prompt):
    parked.docs[TASKS_ID] = (
        TASKS_HEADER
        + "| own-mixed | T | trial | $agent_task_proposed | closed-done, not-in-table, of-other, event, PR-700, 2020-01-02 |  |  | S |\n"
        + "| own-freed | T | trial | $agent_task_proposed | closed-done, closed-dropped |  |  | S |\n"
        + "| own-orphan | T | trial | $agent_task_proposed | not-in-table |  |  | S |\n"
        + "| own-never | T | trial | $agent_task_proposed | none |  |  | S |\n"
        + "| of-other | T | other | $agent_task_proposed | none |  |  | S |\n"
        + "| closed-done | T | other | $agent_task_done | none |  |  | S |\n"
        + "| closed-dropped | T | other | $agent_task_dropped | none |  |  | S |\n"
    )
    _, text = start_and_read_prompt()
    mixed, freed, orphan, never = ([line for line in text.splitlines() if task in line] for task in ("own-mixed", "own-freed", "own-orphan", "own-never"))
    assert all(re.search(rf"\b{blocker}\b", "\n".join(mixed)) for blocker in ("of-other", "event", "PR-700", "2020-01-02"))
    assert not any(blocker in "\n".join(mixed + freed + orphan) for blocker in ("closed-done", "closed-dropped", "not-in-table"))
    for name, lines in (("own-freed", freed), ("own-orphan", orphan)):  # no blocker, as for a row that never had one
        assert lines and [line.replace(name, "own-never") for line in lines] == never


def test_bad_rows_hide_no_good_one_and_the_prompt_gives_the_error_for_each(parked, start_and_read_prompt):
    parked.docs[TASKS_ID] = (
        "\n" * 740
        + TASKS_HEADER
        + "| wrong-blocker | T | other | $agent_task_proposed | pr-700 |  |  | S |\n"
        + "| own-first | FIRST TITLE | trial | $agent_task_proposed | none |  |  | FIRST STEP |\n"
        + "| own-wrong | T | trial | $agent_task_begun | none |  |  | S |\n"
        + "| own-short | T | trial | $agent_task_proposed | none |  | S |\n"  # line 746
        + "| own-second | SECOND TITLE | trial | $agent_task_proposed | wrong-blocker |  |  | SECOND STEP |\n"
    )
    _, text = start_and_read_prompt()
    [first] = [line for line in text.splitlines() if "own-first" in line]
    [second] = [line for line in text.splitlines() if "own-second" in line]
    assert "FIRST TITLE" in first and "FIRST STEP" in first and "wrong-blocker" not in first
    assert "SECOND TITLE" in second and "SECOND STEP" in second and "wrong-blocker" in second
    errors = text[max(text.index(first) + len(first), text.index(second) + len(second)) :]
    assert re.search(r"\bwrong-blocker\b.*#blocked_by\b", errors) and re.search(r"\bown-wrong\b.*\$task_progress\b", errors)
    assert re.search(r"\b746\b", errors)


def assert_says_that_there_is_no_earlier_session(text):
    assert re.search(r"\bnone is recorded\b|\bno (earlier|previous) session\b", text, re.IGNORECASE), text


def test_a_first_session_is_told_that_no_earlier_one_is_recorded(stocked, start_and_read_prompt):
    _, text = start_and_read_prompt()
    assert text.startswith("Start up as trial.")
    assert_says_that_there_is_no_earlier_session(text)
    assert PULL in text and "OWN FREE TITLE" in text and "launch command" in text.splitlines()[-1]


def test_after_an_end_line_without_an_id_no_earlier_session_is_recorded(parked, start_and_read_prompt):
    file = parked.session_list_file
    file.write_text(file.read_text() + json.dumps({"event": "end", "at": "2026-12-08T16:00:00-08:00", "session_id": None, "reason": "parked"}) + "\n")
    _, text = start_and_read_prompt()
    assert_says_that_there_is_no_earlier_session(text)
    assert NOTE not in text and PULL in text and parked.session_list()[-1]["previous_session_id"] is None


NOT_A_NOTE = {
    "a tool call": says([{"type": "tool_use", "name": "Bash", "input": {"command": "A TOOL CALL"}}]),
    "a message to another agent": says([{"type": "tool_use", "name": "SendMessage", "input": {"to": "agy", "message": "NOT THE NOTE"}}]),
    "a subagent's text": says([{"type": "text", "text": "NOT THE NOTE"}], isSidechain=True),
    "Claude Code's API error": {
        "type": "assistant",
        "message": {"model": "<synthetic>", "role": "assistant", "content": [{"type": "text", "text": "NOT THE NOTE"}]},
    },
    "a message from the user": {"type": "user", "message": {"role": "user", "content": "NOT THE NOTE"}, "origin": {"kind": "human"}},
}


@pytest.mark.parametrize("after", NOT_A_NOTE.values(), ids=NOT_A_NOTE)
def test_what_comes_after_the_last_text_of_the_agent_itself_does_not_stand_in_for_the_note(parked, start_and_read_prompt, after):
    write_noted_transcript(parked, parked.session_id, note=None, after=[after])
    _, text = start_and_read_prompt()
    assert LAST_TEXT in text and "NOT THE NOTE" not in text and "AN EARLIER MESSAGE" not in text


def hears(text, sender="agy_manager", address="uds:/tmp/1.sock"):
    """A message from another agent, as Claude Code records it. Without a sender's name it has only an address."""
    from_name = f' from-name="{sender}"' if sender else ""
    message = f'<cross-session-message from="{address}"{from_name} from-mode="bypass">\n{text}\n</cross-session-message>'
    return {
        "type": "user",
        "message": {"role": "user", "content": f"Another Claude session sent a message:\n{message}"},
        "origin": {"kind": "peer", "from": address, "body": text, **({"name": sender} if sender else {})},
        "isMeta": True,
    }


def hears_joined(texts, sender):
    """Several messages of one sender that Claude Code joined into one record."""
    first, *more = (hears(text, sender) for text in texts)
    first["message"]["content"] += "".join("\n" + record["message"]["content"].split("\n", 1)[1] for record in more)
    del first["origin"]["body"]
    first["origin"]["members"] = [{"body": text} for text in texts]
    return first


def parks(number):
    """NAME runs named_agent_park. The number makes the call's ID unique."""
    command = f"uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_park {NAME} {ACCOUNT}"
    call = {"type": "tool_use", "id": f"toolu_{number}", "name": "Bash", "input": {"command": command, "description": "Park"}}
    output = json.dumps({"output_state": "parking", "name": NAME, "hand_off": False, "dry_run": False, "changed": True, "reasons": [], "warnings": []})
    result = {"type": "tool_result", "tool_use_id": f"toolu_{number}", "content": output, "is_error": False}
    return [says([call]), {"type": "user", "message": {"role": "user", "content": [result]}}]


def writes(text, stop_reason="end_turn"):
    return says([{"type": "text", "text": text}], stop_reason)


def works(text):
    """What the agent writes before it goes on with its turn."""
    return writes(text, "tool_use")


def test_the_previous_dialog_keeps_every_text_of_the_agent_in_order(box, start_and_read_prompt):
    """Three parks in one session, each with a note in the chat, as agents did before the note had a file."""
    records = [
        hears("MESSAGE ONE"), works("WORK ONE"), *parks(1), writes("NOTE ONE\n\n- its second line"),
        hears("MESSAGE TWO"), works("WORK TWO"), *parks(2), writes("NOTE TWO"),
        hears("MESSAGE THREE"), *parks(3), writes(NOTE),
    ]  # fmt: skip
    transcript = box.write_transcript(OLD_ID, text="".join(json.dumps(record) + "\n" for record in records))
    start_and_read_prompt("--previous_transcript", str(transcript))
    dialog = box.dialog.read_text()
    said = ["MESSAGE ONE", "WORK ONE", "NOTE ONE\n\n- its second line", "MESSAGE TWO", "WORK TWO", "NOTE TWO", "MESSAGE THREE", NOTE]
    places = [dialog.index(text) for text in said]
    assert places == sorted(places)


def types(text):
    return {"type": "user", "message": {"role": "user", "content": text}, "origin": {"kind": "human"}}


def desktop_app_puts_in(text):
    """A text that the desktop app put into the session, although the record looks like one of the user's."""
    marks = {"turnOrigin": "host_synthetic", "promptSource": "sdk", "hostSaysNotTyped": True}
    return {"type": "user", "message": {"role": "user", "content": text}, **marks}


def is_never_read(text):
    """A message that Claude Code queued and never passed on to the session."""
    return {"type": "queue-operation", "operation": "enqueue", "content": text}


def message(number):
    """1,000 characters, and a part of them is easy to tell from the whole."""
    return f"<{number:03}" + "x" * 992 + f"{number:03}>"


LONG_DIALOG = [(types, writes, hears)[number % 3](message(number)) for number in range(300)]


@pytest.fixture
def read_dialog(box, start_and_read_prompt):
    """Starts the agent after a session with these records. Returns NAME/previous_dialog.md without the transcript's path, whose numbers depend on the test run."""

    def start_after(*records):
        transcript = box.write_transcript(OLD_ID, text="".join(json.dumps(record) + "\n" for record in records))
        box.tmux.clear()
        start_and_read_prompt("--previous_transcript", str(transcript))
        return box.dialog.read_text().replace(str(transcript), "")

    return start_after


def is_read_at_work(text):
    """A message that the user typed while the agent worked, and that it got in the same turn."""
    return {"type": "attachment", "attachment": {"type": "queued_command", "prompt": text, "origin": {"kind": "human"}}}


def of_agent(text):
    """A message from another agent as it stands in the queue."""
    return hears(text)["message"]["content"].split("\n", 1)[1]


A_CALL = says([{"type": "tool_use", "name": "Bash", "input": {"command": "GONE"}}])
A_SENT_MESSAGE = says([{"type": "tool_use", "name": "SendMessage", "input": {"to": "agy_manager", "message": "GONE"}}])
A_THOUGHT = says([{"type": "thinking", "thinking": "GONE"}])  # with end_turn, like the answer that follows it
A_LOGIN = {**types("<command-message>login</command-message>\n<command-name>/login</command-name>\n<command-args></command-args>"), "origin": None}
AN_INTERRUPTION = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user for tool use]"}]}}
A_REMARK = {"type": "user", "message": {"role": "user", "content": "Stop hook feedback:\nGONE"}, "isMeta": True}
A_REPORT = {
    "type": "user",
    "message": {"role": "user", "content": "<task-notification>\n<task-id>b1</task-id>\nGONE\n</task-notification>"},
    "origin": {"kind": "task-notification", "producer": "session-task"},
    "promptSource": "system",
}
A_PARK = [  # the call, its result and what follows it when a hook ends the turn, in the form of real records
    says([{"type": "tool_use", "id": "toolu_park", "name": "Bash", "input": {"command": "GONE named_agent_park"}}]),
    {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_park", "content": "GONE"}]}},
    *(
        {"type": "attachment", "attachment": {**attachment, "hookName": "PostToolUse:Bash", "toolUseID": "toolu_park", "hookEvent": "PostToolUse"}}
        for attachment in (
            {"type": "hook_success", "content": "", "stdout": "", "stderr": "", "exitCode": 0},
            {"type": "hook_stopped_continuation", "message": "GONE parked"},
        )
    ),
    {"type": "system", "subtype": "turn_duration", "durationMs": 5, "isMeta": False},
]
USER_TALK = {  # the file holds the texts that begin with KEPT, once each and in the order of their numbers, and none with GONE
    "the user writes in a turn that another agent started": [
        hears("GONE"), writes("KEPT 1 The review is done."),
        hears("GONE"), works("GONE"), is_read_at_work("KEPT 2 Stop that."), A_SENT_MESSAGE, works("GONE"), writes("KEPT 3 Stopped."),
    ],
    "the user writes twice in one turn": [types("KEPT 1 Go."), works("GONE"), is_read_at_work("KEPT 2 Tell agy too."), writes("KEPT 3 Both done.")],
    "the user writes in two turns in a row": [types("KEPT 1 Go."), writes("KEPT 2 Done."), types("KEPT 3 Thanks."), writes("KEPT 4 Welcome.")],
    "after three turns of others, the newest asks nothing": [
        types("KEPT 1 Go."), writes("KEPT 2 I started."),
        hears("GONE"), writes("GONE Shall I stop?"), hears("GONE"), writes("KEPT 3 Shall I merge it?"), hears("GONE"), writes("KEPT 4 The tests pass."),
        types("KEPT 5 Yes"), writes("KEPT 6 Merged."),
    ],
    "after two turns of others, the newest asks": [
        types("KEPT 1 Go."), writes("KEPT 2 I started."),
        hears("GONE"), writes("GONE Shall I stop?"), hears("GONE"), writes("KEPT 3 Shall I merge it?"),
        types("KEPT 4 Yes"), writes("KEPT 5 Merged."),
    ],
    "a question in bold, and a ? in a web address": [
        types("KEPT 1 Go."), writes("KEPT 2 I started."),
        hears("GONE"), writes("KEPT 3 **Shall I merge it?** The tests pass."),
        hears("GONE"), writes("GONE See https://example.com/page?tab=2 for it."), hears("GONE"), writes("KEPT 4 Nothing new."),
        types("KEPT 5 Yes"), writes("KEPT 6 Merged."),
    ],
    "a message that the agent gets only in its next turn": [
        hears("GONE"), works("GONE"), is_never_read("KEPT 2 Merge it."), writes("KEPT 1 The review is done."),
        {"type": "queue-operation", "operation": "dequeue"}, types("KEPT 2 Merge it."), writes("KEPT 3 Merged."),
    ],
    "a last message that was never read": [
        types("KEPT 1 Go."), writes("KEPT 2 I started."), hears("GONE"), writes("GONE"), hears("GONE"), writes("KEPT 3 The tests pass."),
        is_never_read("KEPT 4 Merge it."),
    ],
    "the user's only message was never read": [
        hears("GONE"), writes("KEPT 1 Shall I merge it?"), hears("GONE"), writes("KEPT 2 The tests pass."), is_never_read("KEPT 3 Merge it."),
    ],
    "the user interrupts the agent": [
        types("KEPT 1 Clean up."), works("KEPT 2 I delete the logs."), A_CALL, AN_INTERRUPTION, types("KEPT 3 No, keep them."), writes("KEPT 4 They stay."),
    ],
    "a hook ends the turn at a park, and the user answers": [
        hears("GONE"), works("GONE"), works("KEPT 1 The draft is ready. Shall I send it?"), *A_PARK, types("KEPT 2 Yes, please."), writes("KEPT 3 Sent."),
    ],
    "the session ends in the middle of a turn": [types("KEPT 1 Go."), works("GONE"), works("KEPT 2 I push it now."), A_CALL],
    "an answer after a thought": [types("KEPT 1 Go."), A_THOUGHT, writes("KEPT 2 Done.")],
    "turns after the user's last one, started by two programs and an agent": [
        types("KEPT 1 Go."), writes("KEPT 2 Done."),
        A_REMARK, writes("GONE Noted."), A_REPORT, writes("KEPT 3 Shall I merge it?"), hears("GONE"), writes("KEPT 4 The tests pass."),
    ],
    "nothing typed, and another agent's message never read": [hears("GONE"), writes("GONE"), is_never_read(of_agent("KEPT 1 Please review."))],
    "two texts of the desktop app before the user's, the second queued first": [
        desktop_app_puts_in("GONE"), writes("GONE"), is_never_read("GONE too"), desktop_app_puts_in("GONE too"), writes("KEPT 1 Noted."),
        types("KEPT 2 Go."), writes("KEPT 3 Done."),
    ],
    "nothing typed": [hears("GONE"), writes("GONE")],
    "only a text of the desktop app": [desktop_app_puts_in("GONE"), writes("GONE")],
    "only /login typed": [A_LOGIN, hears("GONE"), writes("GONE")],
}  # fmt: skip


def assert_the_file_holds_only_the_users_talk(box, start_and_read_prompt, records):
    """The next start of an agent that left a note, after a session with these records."""
    written = "".join(json.dumps(record) + "\n" for record in records)
    transcript = box.write_transcript(OLD_ID, text=written)
    box.write_note(OLD_ID, NOTE)
    box.write_state(box.dialog, "GONE, from an earlier start")
    _, text = start_and_read_prompt("--previous_transcript", str(transcript))
    kept = sorted(set(re.findall(r'KEPT \d[^"\\]*', written)))
    if kept:
        dialog = box.dialog.read_text()
        assert re.findall(r"KEPT \d|GONE", dialog) == [each[:6] for each in kept] and all(each in dialog for each in kept), dialog
        assert str(box.dialog) in text and str(transcript) in dialog
    else:
        assert not box.dialog.exists() and str(box.dialog) not in text and str(transcript) in text
        assert any(re.search(r"\bdialog\b", line) and re.search(r"\b(no|not|nothing)\b|n't\b", line) for line in text.splitlines()), text


@pytest.mark.parametrize("records", USER_TALK.values(), ids=USER_TALK)
def test_after_a_session_with_a_note_the_file_holds_only_the_users_talk(box, start_and_read_prompt, records):
    assert_the_file_holds_only_the_users_talk(box, start_and_read_prompt, records)


def test_what_named_agents_reconnect_and_continue_types_is_not_the_users_talk(box, start_and_read_prompt):
    records = [api_error(), RECONNECT_RECORD, types(type_line_to_go_on()), writes("GONE")]
    assert_the_file_holds_only_the_users_talk(box, start_and_read_prompt, records)


AN_IMAGE = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}}
REPORT_OF_A_SUBAGENT = '<agent-message from="a23f83e57847a7d42">\nGONE\n</agent-message>'
SUBAGENT = {"kind": "peer", "from": "a23f83e57847a7d42", "senderTaskId": "a23f83e57847a7d42", "name": "Explore"}


def runs_a_command(name, arguments):
    """A slash command of Claude Code's own, as it records it: without an origin."""
    parts = [f"<command-name>/{name}</command-name>", f"<command-message>{name}</command-message>", f"<command-args>{arguments}</command-args>"]
    return {"type": "user", "message": {"role": "user", "content": "\n            ".join(parts)}}


NOT_TYPED = [
    A_REPORT,
    {**types(f"Another Claude session sent a message:\n{REPORT_OF_A_SUBAGENT}"), "origin": SUBAGENT, "isMeta": True},
    AN_INTERRUPTION,
    types([AN_IMAGE]),
    types([{"type": "text", "text": "[Image #1]"}, AN_IMAGE]),
    runs_a_command("login", ""),
    types("<command-message>merge</command-message>\n<command-name>/merge</command-name>"),
    {"type": "user", "message": {"role": "user", "content": "GONE"}, "hostSaysNotTyped": True},
    {"type": "user", "message": {"role": "user", "content": "GONE"}, "turnOrigin": "host_synthetic"},
]
TYPED = [  # a record, and what the file holds of it
    (types(f"{REPORT_OF_A_SUBAGENT.replace('GONE', 'All links work.')}\nAlways check them like this."), "All links work.", "Always check them like this."),
    (types([{"type": "text", "text": "Make it look like this."}, AN_IMAGE]), "Make it look like this."),
    (runs_a_command("loop", "5m check it"), "/loop 5m check it"),
]


def test_only_what_the_user_typed_counts_as_the_users_talk(box, start_and_read_prompt):
    """The cases that the tests above don't have yet."""
    for record in NOT_TYPED:
        box.tmux.clear()
        assert_the_file_holds_only_the_users_talk(box, start_and_read_prompt, [record, writes("GONE")])
    for record, *held in TYPED:
        box.tmux.clear()
        box.write_state(box.dialog, "GONE, from an earlier start")
        transcript = box.write_transcript(OLD_ID, text="".join(json.dumps(each) + "\n" for each in (record, writes("Done."))))
        start_and_read_prompt("--previous_transcript", str(transcript))
        dialog = box.dialog.read_text()
        assert all(text in dialog for text in held) and "GONE" not in dialog, dialog


def assert_says_how_much_is_left_out(dialog, kept, gone):
    """The number may count the line above each message too."""
    for text in kept:
        assert dialog.count(text) == 1
        dialog = dialog.replace(text, "")
    numbers = [int(number.replace(",", "")) for number in re.findall(r"\d[\d,]*", dialog)]
    least = sum(len(text) for text in gone)
    assert any(least <= number <= least + 100 * len(gone) for number in numbers), (least, dialog[:2_000])


def test_a_long_dialog_loses_its_oldest_messages_and_the_file_says_how_much(read_dialog):
    dialog = read_dialog(*LONG_DIALOG)
    messages = [message(number) for number in range(300)]
    first = next(number for number in range(300) if messages[number] in dialog)
    places = [dialog.find(text) for text in messages[first:]]
    assert first > 0 and -1 not in places and places == sorted(places)
    assert len(dialog) <= 202_000 and (300 - first) * 1_000 >= 190_000
    assert not any(f"<{number:03}x" in dialog or f"x{number:03}>" in dialog for number in range(first))
    assert_says_how_much_is_left_out(dialog, messages[first:], messages[:first])


def test_a_dialog_is_measured_in_characters_and_a_whole_one_is_not_said_to_be_shorter(read_dialog):
    """150 messages of 1,000 letters, which are 300,000 bytes. A single one would be whole at any limit, because it is the newest."""
    short, long = read_dialog(*[types("SHORT")] * 150), read_dialog(*[types("é" * 1_000)] * 150)
    assert short.count("SHORT") == 150 and long.replace("é" * 1_000, "SHORT") == short


def test_the_newest_message_is_whole_however_long_it_is(read_dialog):
    short, long = "a short message " * 100, "é" * 250_000
    dialog = read_dialog(types(short.strip()), writes(long))
    assert long in dialog and "a short message" not in dialog
    assert_says_how_much_is_left_out(dialog, [long], [short.strip()])


def assert_says_who_wrote_each(dialog, writers):
    """The line above each text names its writer, and a line with NEVER READ stands between the second text and the third."""
    lines = [line for line in dialog.splitlines() if line.strip()]
    places = [next(number for number, line in enumerate(lines) if text in line) for text in writers]
    above = [re.findall(r"\bUSER\b|\bAGENT\b|\bMESSAGE FROM \w+", lines[place - 1])[:1] for place in places]
    assert above == [[writer] for writer in writers.values()], dialog
    assert places == sorted(places) and any("NEVER READ" in line for line in lines[places[1] + 1 : places[2]]), dialog


def test_messages_that_the_old_session_never_read_are_whole_and_stand_below_a_line_that_says_so(box, read_dialog):
    from_user, from_agent = "é" * 150_000, "ø" * 150_000
    dialog = read_dialog(*LONG_DIALOG, is_never_read(from_user), is_never_read(of_agent(from_agent)))
    assert from_user in dialog and from_agent in dialog and message(299) in dialog  # the newest that it read is whole too
    assert message(0) not in dialog

    writers = {"Start the job.": "USER", "It runs.": "AGENT", "Stop it.": "USER", "Please review.": "MESSAGE FROM agy_manager"}
    asked, answered, from_user, from_agent = writers
    session = types(asked), writes(answered), is_never_read(from_user), is_never_read(of_agent(from_agent))
    assert_says_who_wrote_each(read_dialog(*session), writers)
    box.write_note(OLD_ID, NOTE)
    assert_says_who_wrote_each(read_dialog(*session), writers)


BUILDING_FAILS = pytest.mark.parametrize("match", [lambda command: is_gh(command) and not is_gh_config(command), is_gdocs], ids=["gh", "nn-gdocs"])


@BUILDING_FAILS
def test_when_building_the_prompt_fails_unexpectedly_the_agent_is_sent_to_its_last_transcript(parked, start_and_read_prompt, match):
    _, healthy = start_and_read_prompt()
    parked.tmux.clear()
    file = parked.session_list_file
    file.write_text("".join(json.dumps(line) + "\n" for line in parked.session_list()[:-1]))  # as the park left it
    parked.record.unlink()
    parked.dialog.unlink()
    inside_only = lambda command: match(command) and parked.tmux == {NAME}  # the start itself uses gh and nn-gdocs too
    build_fails(parked, inside_only)
    _, text = start_and_read_prompt()
    lines = text.splitlines()
    assert lines[0].startswith("Start up as trial.") and lines[-1] == healthy.splitlines()[-1]
    told = "\n".join(line for line in lines if line not in healthy.splitlines())
    assert re.search(r"\bpreloaded\b", told) and re.search(r"\byourself\b|\blook up\b", told)
    assert str(parked.transcript) in text and str(parked.note_file(parked.session_id)) in text
    assert "THE USER SPOKE" in parked.dialog.read_text()  # it is written before the prompt is built


def assert_says_that_it_no_longer_parks_by_itself(text):
    """An earlier prompt in the same conversation may have said that it does."""
    sentences = re.split(r"(?<=\.)\s+", text)
    by_itself = [part for part in sentences if re.search(r"\bpark(s|ed|ing)?\b[^.]*\b(by itself|on its own)\b", part)]
    assert by_itself and all(re.search(r"\bno longer\b|\b(any ?more)\b|\bnot\b|n't\b", part) for part in by_itself), text
    about_the_command = [part for part in sentences if "named_agent_park" in part]
    assert any(re.search(r"\b(work|job)\b", part) for part in about_the_command), text
    assert not any(re.search(r"(\bnot|n't|\bnever)\b[^.,;:]*\bnamed_agent_park\b", part) for part in about_the_command), text


def test_a_resumed_session_is_told_of_the_crash_and_gets_no_reads(stocked, start, start_and_read_prompt):
    old = start()[1]["session_id"]
    write_noted_transcript(stocked, old)
    stocked.tmux.clear()
    output, text = start_and_read_prompt()
    assert (output["resumed"], output["session_id"]) == (True, old)
    assert "crash" in text and "restarted" in text and "launch command" in text.splitlines()[-1] and not text.startswith("Start up as")
    assert not any(part in text for part in ("gh api user", "auth status", NOTE))
    assert_says_that_it_no_longer_parks_by_itself(text)


def is_pr_list(command):
    return command[:3] == ["gh", "pr", "list"]


def is_git_status(command):
    return command[0] == "git" and "status" in command


def is_tasks_read(command):
    return is_gdocs(command) and TASKS_ID in command


HANGS = {"error": subprocess.TimeoutExpired("it", 1)}
UNREADABLE = {
    "note is a folder": (NOTE, lambda box: put_a_folder_there(box.note_file(box.session_id))),
    "git status fails": ("untracked_file", lambda box: box.answers.append(answer(is_git_status))),
    "git status hangs": ("untracked_file", lambda box: box.answers.append(answer(is_git_status, **HANGS))),
    "gh pr list fails": (PULL, lambda box: box.answers.append(answer(is_pr_list))),
    "gh pr list hangs": (PULL, lambda box: box.answers.append(answer(is_pr_list, **HANGS))),
    "task doc can't be read": ("OWN FREE TITLE", lambda box: box.answers.append(answer(is_tasks_read))),
    "task doc hangs": ("OWN FREE TITLE", lambda box: box.answers.append(answer(is_tasks_read, **HANGS))),
    "no task table": ("OWN FREE TITLE", lambda box: box.docs.update({TASKS_ID: "No table here."})),
    "no agent_tasks_id": ("OWN FREE TITLE", lambda box: box.write_config(agent_tasks_id=None)),
    "no config": ("OWN FREE TITLE", lambda box: box.config.unlink()),
}


def assert_says_that_a_part_is_missing(text, healthy):
    told = "\n".join(line for line in text.splitlines() if line not in healthy.splitlines())
    assert re.search(r"\b(could not|couldn't|cannot|can't|not (be )?read|failed|unreadable)\b", told, re.IGNORECASE), told


@pytest.mark.parametrize(("missing", "breaking"), UNREADABLE.values(), ids=UNREADABLE)
def test_a_part_that_cannot_be_read_is_replaced_by_a_note_and_the_rest_is_there(parked, start_and_read_prompt, missing, breaking):
    _, healthy = start_and_read_prompt()
    parked.tmux.clear()
    parked.record.unlink()
    parked.session_list_file.write_text(json.dumps(parked.session_list()[1]) + "\n")  # as the park left it
    breaking(parked)
    _, text = start_and_read_prompt()
    assert text.startswith("Start up as trial.") and "launch command" in text.splitlines()[-1]
    assert missing in healthy and missing not in text
    assert all(part in text for part in (NOTE, "untracked_file", PULL, "OWN FREE TITLE") if part != missing)
    assert_says_that_a_part_is_missing(text, healthy)


def test_without_a_note_and_a_transcript_the_prompt_says_so_and_the_rest_is_there(parked, prompt):
    session = SessionPlan(NEW_ID, previous_transcript=parked.transcript)
    write_noted_transcript(parked, parked.session_id, note=None)
    healthy = prompt(session=session)
    parked.transcript.unlink()
    text = prompt(session=session)
    assert LAST_TEXT in healthy and LAST_TEXT not in text and all(part in text for part in ("untracked_file", PULL, "OWN FREE TITLE"))
    assert_says_that_a_part_is_missing(text, healthy)


def make_note_long(box):
    write_noted_transcript(box, box.session_id, note="é" * 20_000)


def make_last_text_long(box):
    write_noted_transcript(box, box.session_id, note=None, last_text="é" * 20_000)


def make_git_status_long(box):
    for number in range(150):
        (box.worktree / f"{number}_{'q' * 150}").write_text("")


def make_pull_requests_long(box):
    box.open_pull_requests = "".join(f"{PULL}{number} {'ø' * 100}\n" for number in range(200))


def write_rows(box, steps, title="T"):
    """One open row for each next step, blocked by event or by user in turn."""
    rows = (
        f"| row-{number:03} | {title} | {box.name} | $agent_task_proposed | {('event', 'user')[number % 2]} |  |  | {step} |\n"
        for number, step in enumerate(steps)
    )
    box.docs[TASKS_ID] = TASKS_HEADER + "".join(rows)


def make_rows_long(box):
    """The rows don't fit even without their next steps."""
    write_rows(box, ["S"] * 200, title="å" * 100)


LONG = {
    "note": ("é", make_note_long),
    "git status": ("q", make_git_status_long),
    "pull requests": ("ø", make_pull_requests_long),
    "rows": ("å", make_rows_long),
}


@pytest.mark.parametrize(
    ("parts", "has_note"),
    [*(([part], True) for part in LONG), (list(LONG), True), (["note"], False), (list(LONG), False)],
    ids=[*LONG, "all four", "a last text without a note", "all four, without a note"],
)
def test_each_part_is_cut_at_10000_bytes_and_the_prompt_says_so(parked, start_and_read_prompt, parts, has_note):
    for part in parts:
        LONG[part][1](parked)
    if not has_note:
        make_last_text_long(parked)
    _, text = start_and_read_prompt()
    assert len(text.encode()) < 48_000 and "launch command" in text.splitlines()[-1]
    assert len(re.findall(r"\bcut\b", text, re.IGNORECASE)) >= len(parts)
    for part in parts:
        letter = LONG[part][0]
        assert 5_000 < text.count(letter) * len(letter.encode()) <= 10_000, part


def read_rows(text):
    """For each row of write_rows in the prompt: its line, how much of its next step of å is there, and what comes after that."""
    lines = [line for line in text.splitlines() if re.search(r"\brow-\d{3}\b", line)]
    assert len("\n".join(lines).encode()) <= 10_000 and "\ufffd" not in text
    steps = [re.search(r"(å*)([^å]*)$", line) for line in lines]
    return lines, [len(step[1]) for step in steps], [step[2] for step in steps]


def test_of_rows_that_are_too_long_only_the_longest_next_step_is_cut_with_a_mark(box, prompt):
    write_rows(box, ["å" * 50, "å" * 1_500, "å" * 6_000])  # two bytes each
    _, kept, ends = read_rows(prompt())
    assert kept[:2] == [50, 1_500] and 1_500 <= kept[2] < 6_000
    write_rows(box, ["å"] * 3)
    whole = read_rows(prompt())[2]
    assert ends[:2] == whole[:2] and ends[2] != whole[2]


def test_every_row_is_there_when_the_rows_fit_only_with_cut_next_steps(box, prompt):
    write_rows(box, ["å" * 500] * 60, title="A WHOLE TITLE")
    lines, kept, ends = read_rows(prompt())
    write_rows(box, ["å"] * 60, title="A WHOLE TITLE")
    whole = read_rows(prompt())[2]
    assert len(lines) == 60
    for number, line in enumerate(lines):
        assert f"row-{number:03}" in line and "A WHOLE TITLE" in line and re.search(r"\b(event|user)\b", line)[0] == ("event", "user")[number % 2]
        assert kept[number] < 500 and ends[number] != whole[number]


def test_no_next_step_is_cut_while_the_rows_fit(box, prompt):
    write_rows(box, ["å"] * 5)
    short = prompt()
    write_rows(box, ["å" * 4_000, *["å" * 50] * 4])
    text = prompt()
    assert read_rows(text)[1:] == ([4_000, 50, 50, 50, 50], read_rows(short)[2])
    assert len(re.findall(r"\bcut\b", text, re.IGNORECASE)) == len(re.findall(r"\bcut\b", short, re.IGNORECASE))


def test_a_note_of_10000_bytes_is_whole(parked, start_and_read_prompt):
    note = "é" * 4_998 + "END!"
    write_noted_transcript(parked, parked.session_id, note=note)
    assert note in start_and_read_prompt()[1]


def with_a_part_for_the_start(size):
    """Instructions whose part "At the Start" has about this many bytes."""
    return WITH_BOTH_PARTS.replace(AT_THE_START, "ñ" * (size // 2) + " THE LAST READ.")


def assert_cuts_the_part_for_the_start(box, text, short):
    """short is the same prompt with a short part, so that only the cut can explain another mention of the file."""
    assert len(text.encode()) < 48_000 and "launch command" in text.splitlines()[-1]
    assert "ñ" in text and "THE LAST READ." not in text
    assert text.count(box.instructions.name) > short.count(box.instructions.name)


@FAILS
def test_a_part_for_the_start_of_15000_bytes_is_whole_when_the_rest_is_short(parked, prompt, fails):
    if fails:
        build_fails(parked, is_gdocs)
    parked.instruct(with_a_part_for_the_start(15_000))
    assert "ñ" * 7_500 + " THE LAST READ." in prompt(session=SessionPlan(NEW_ID, previous_transcript=parked.transcript))


@pytest.mark.parametrize(("size", "parts"), [(60_000, []), (15_000, list(LONG))], ids=["too long by itself", "beside four long parts"])
def test_a_part_for_the_start_that_does_not_fit_is_cut_and_the_prompt_names_the_file(parked, prompt, size, parts):
    session = SessionPlan(NEW_ID, previous_transcript=parked.transcript)
    for part in parts:
        LONG[part][1](parked)
    parked.instruct(WITH_BOTH_PARTS)
    short = prompt(session=session)
    parked.instruct(with_a_part_for_the_start(size))
    assert_cuts_the_part_for_the_start(parked, prompt(session=session), short)


@pytest.mark.parametrize(
    ("instructions", "is_told"),
    [(WITH_BOTH_PARTS, True), (INTRODUCTION + START_PART + LAST_PART, False), (INTRODUCTION + DURABLE_PART + LAST_PART, False)],
    ids=["both parts", "no durable part", "no part for the start"],
)
def test_after_an_unexpected_failure_the_prompt_still_holds_the_part_for_the_start(box, prompt, instructions, is_told):
    box.instruct(instructions)
    build_fails(box, is_gdocs)
    text = prompt()
    assert re.search(r"\bpreloaded\b", text) and (AT_THE_START in text) is ("THE FIRST READS" in text) is is_told


@FAILS
def test_a_part_for_the_start_is_cut_only_when_the_prompt_would_reach_48000_bytes(box, prompt, fails):
    if fails:
        build_fails(box, is_gdocs)

    def prompt_with(letters):
        box.instruct(WITH_BOTH_PARTS.replace(AT_THE_START, "x" * letters + " THE LAST READ."))
        return prompt()

    fitting = 100 + 47_999 - len(prompt_with(100).encode())
    longest = prompt_with(fitting)
    assert len(longest.encode()) == 47_999 and "x" * fitting + " THE LAST READ." in longest
    assert "THE LAST READ." not in prompt_with(fitting + 1)


def test_after_an_unexpected_failure_a_part_for_the_start_that_is_too_long_is_cut(box, prompt):
    build_fails(box, is_gdocs)
    box.instruct(WITH_BOTH_PARTS)
    short = prompt()
    box.instruct(with_a_part_for_the_start(60_000))
    assert_cuts_the_part_for_the_start(box, prompt(), short)


# --- a coder, whose parked session is opened again


CODER = "trial_coder"
CODERS = pytest.mark.parametrize("agent_name", [CODER, "trial_test_coder", "trial_coder_2"])
A_CODER = pytest.mark.parametrize("agent_name", [CODER])
WITH_ROOM = says([{"type": "text", "text": NOTE}])
WITH_ROOM["message"]["usage"] = {"input_tokens": 10, "cache_read_input_tokens": 100_000, "cache_creation_input_tokens": 20, "output_tokens": 5}


def park_with_room(box):
    """The record and the transcript that a coder's park leaves when its context has room."""
    box.write_record(OLD_ID, parked=True)
    return write_noted_transcript(box, OLD_ID)


def assert_says_reopened(text):
    assert not text.startswith("Start up as") and "launch command" in text.splitlines()[-1]
    assert re.search(r"\bparked\b", text) and re.search(r"\breopened\b", text) and not re.search(r"\brestarted\b", text)


ADVISOR_PARAGRAPH = "ASK THE STRONGER MODEL before you begin."


@pytest.mark.parametrize(
    ("agent_name", "trial_is_on", "instructions", "has_halves"),
    [
        (CODER, True, WITH_BOTH_PARTS, True),
        (CODER, None, WITH_BOTH_PARTS, False),
        (CODER, False, WITH_BOTH_PARTS, False),
        ("trial", "true", WITH_BOTH_PARTS, False),
        ("nn-leader", True, WITH_BOTH_PARTS, False),
        ("trial", True, INTRODUCTION + START_PART + LAST_PART, False),
    ],
    ids=["on", "no key", "off", "a text as value", "nn-leader", "no durable part"],
)
def test_in_the_advisor_trial_sessions_whose_id_ends_in_an_even_digit_get_one_more_paragraph(box, start, read_command, trial_is_on, instructions, has_halves):
    box.instruct(instructions)
    box.write_config(advisor_trial_is_on=trial_is_on)  # None leaves the key out
    (box.start_paths.shared_texts / "advisor_trial_line__prompt.md").write_text(ADVISOR_PARAGRAPH + "\n")
    seen = []  # the standing text at the moment when tmux starts the agent, not its helper
    is_the_agent = lambda command: is_new_session(command) and command[command.index("-s") + 1] == box.name
    box.answers.append(lambda command: seen.append(box.standing_text.read_text()) if is_the_agent(command) else None)

    def start_and_check_text(*options):
        """Returns the start's JSON object, its line in the session list, and whether the session's ID ends in an even digit."""
        seen.clear()
        box.tmux.clear()
        code, output, _ = start(*options)
        assert (code, output["output_state"]) == (0, "started")
        [text], line = seen, box.session_list()[-1]
        is_even = output["session_id"][-1] in "02468ace"
        if instructions == WITH_BOTH_PARTS:
            paragraphs = [ADVISOR_PARAGRAPH] if has_halves and is_even else []
            assert_is_standing_text(box, text, "coder" if box.name == CODER else None, last_paragraphs=paragraphs)
        else:
            assert text.strip() == instructions.strip()
        assert system_prompt_file(read_command(output["tmux_command"])).read_text() == text  # what claude itself gets
        assert (line["event"], line["session_id"]) == ("start", output["session_id"])
        return output, line, is_even

    parities = set()
    for _ in range(20):  # the start draws the ID of a new session
        output, line, is_even = start_and_check_text("--fresh")
        assert output["resumed"] is False
        assert line.get("advisor_trial_half", "no key") == (("with_line" if is_even else "without_line") if has_halves else "no key")
        if trial_is_on == "true":
            assert any("advisor_trial_is_on" in warning for warning in output["warnings"])
        else:
            assert output["warnings"] == []
        parities.add(is_even)
        if len(parities) == 2:
            break
    assert parities == {True, False}

    if box.name == CODER:
        for digit in "08ae19bf" if has_halves else "a":
            session_id = OLD_ID[:-1] + digit
            box.write_record(session_id, parked=True)  # the session list has no line of it, as if it had started before the trial
            write_noted_transcript(box, session_id)
            output, line, _ = start_and_check_text()
            assert (output["resumed"], output["session_id"]) == (True, session_id) and "advisor_trial_half" not in line


READER_REPORT_PARAGRAPH = "SAY WHAT MISLED YOU before you park."


@A_CODER
def test_in_the_trial_of_reader_reports_only_sessions_in_half_b_get_its_paragraph(box, start):
    box.instruct(WITH_BOTH_PARTS)
    box.write_reader_report_window(-1, 1)
    (box.start_paths.shared_texts / "reader_report_at_park__prompt.md").write_text(READER_REPORT_PARAGRAPH + "\n")
    (box.start_paths.shared_texts / "advisor_trial_line__prompt.md").write_text(ADVISOR_PARAGRAPH + "\n")
    ids = [f"{OLD_ID[:-2]}{number:02x}" for number in range(256)]
    in_a, in_b = (next(each for each in ids if half_of_session(each) == half and each[-1] in "02468ace") for half in "AB")

    def start_and_read_text(*options):
        box.tmux.clear()
        code, output, _ = start(*options)
        assert (code, output["output_state"], output["warnings"]) == (0, "started", [])
        return output, box.standing_text.read_text()

    def reopen(session_id):
        box.write_record(session_id, parked=True)
        write_noted_transcript(box, session_id)
        output, text = start_and_read_text()
        assert (output["resumed"], output["session_id"]) == (True, session_id)
        return text

    assert_is_standing_text(box, reopen(in_b), "coder", last_paragraphs=[READER_REPORT_PARAGRAPH])
    assert_is_standing_text(box, reopen(in_a), "coder")
    box.write_config(advisor_trial_is_on=True)
    assert_is_standing_text(box, reopen(in_b), "coder", last_paragraphs=[READER_REPORT_PARAGRAPH, ADVISOR_PARAGRAPH])
    box.write_config()

    halves = set()
    for _ in range(20):  # the start draws the ID of a new session
        output, text = start_and_read_text("--fresh")
        half = half_of_session(output["session_id"])
        assert_is_standing_text(box, text, "coder", last_paragraphs=[READER_REPORT_PARAGRAPH] if half == "B" else [])
        halves.add(half)
        if len(halves) == 2:
            break
    assert halves == {"A", "B"}

    settings = box.start_paths.reader_report_settings
    for end_the_trial in (lambda: box.write_reader_report_window(-2, -1), settings.unlink, lambda: settings.write_text("{")):
        end_the_trial()
        assert_is_standing_text(box, reopen(in_b), "coder")
    box.write_reader_report_window(-1, 1)
    box.instruct(INTRODUCTION + START_PART + LAST_PART)  # no heading "Durable"
    assert reopen(in_b).strip() == box.instructions.read_text().strip()

    defaults = NamedAgentStartPaths()  # with another default, no session would get the paragraph, and nothing would say so
    assert defaults.reader_report_settings == defaults.instructions_folder / "reader_report_trial.json"
    assert defaults.instructions_folder.parts[-2:] == (".config", "nn-agents")


@CODERS
def test_a_coders_parked_session_is_opened_again_on_the_newest_main_every_time(stocked, start, close, start_and_read_prompt):
    """Three sessions in a row that end at once: after a crash, the third would be a new session."""
    (stocked.worktree / "untracked_file").unlink()
    first = start()[1]["session_id"]
    write_noted_transcript(stocked, first, after=[WITH_ROOM])
    for is_automatic in (False, True, True):
        if is_automatic:
            assert helpers(stocked) == [f"{stocked.name}-automatic-park"]  # a new one each time
            close(first, automatic=True, quiet_wait_s=60)
            stocked.tmux.discard(f"{stocked.name}-park")  # the helper has ended
        else:
            close(first)
        stocked.commands.clear()
        assert json.loads(stocked.record.read_text()) == {"session_id": first, "resumed_at": None, "parked": True}
        output, text = start_and_read_prompt()
        assert (output["resumed"], output["session_id"]) == (True, first)
        assert_says_reopened(text)
        record = json.loads(stocked.record.read_text())
        assert record["session_id"] == first and record["resumed_at"] > 1_700_000_000 and "parked" not in record
        assert_start_line(stocked.session_list()[-1], first, resumed=True)


def helpers(box):
    """The helpers that a start started, or tried to."""
    names = [command[command.index("-s") + 1] for command in box.started()]
    return [name for name in names if name != box.name]


@pytest.mark.parametrize("agent_name", [CODER, "trial_test_coder"])
def test_a_reopened_session_gets_the_helper_of_an_automatic_park(box, start, monkeypatch):
    """Runs the command that the start gives tmux for the helper, up to run_named_agent_park_helper, so that the two halves can't drift apart."""
    box.write_config(park_quiet_wait_s=45)
    park_with_room(box)
    code, output, _ = start()
    assert (code, output["output_state"], output["warnings"], box.alerts) == (0, "started", [], [])
    session, helper = box.started()  # in this order
    assert session == output["tmux_command"] and helpers(box) == [f"{box.name}-automatic-park"]
    calls = []
    monkeypatch.setattr(named_agent_park, "run_named_agent_park_helper", lambda *arguments, **given: calls.append((arguments, given)) or 0)
    assert named_agent_park.main(helper[helper.index("-m") + 2 :], paths=box.park_paths, run=box.run) == 0
    [(arguments, given)] = calls
    assert arguments == (box.name, ACCOUNT) and given["paths"].config == box.config
    assert (given["automatic"], given["quiet_wait_s"], given["hand_off"]) == (True, 45, False)


NO_AUTOMATIC_PARK = {  # what differs from a coder's session that is reopened, the options, and the start's exit code
    "a crash": (crash, [], 0),
    "a first session": (lambda box: box.record.unlink(), [], 0),
    "--fresh": (lambda box: None, ["--fresh"], 0),
    "--dry-run": (lambda box: None, ["--dry-run"], 0),
    "no quiet wait": (lambda box: box.write_config(park_quiet_wait_s=0), [], 0),
    "tmux fails": (lambda box: box.answers.append(answer(is_new_session)), [], 2),
    "it already runs": (lambda box: box.tmux.add(box.name), [], 1),
}


@pytest.mark.parametrize(
    ("agent_name", "case"), [*((CODER, case) for case in NO_AUTOMATIC_PARK), ("trial_coder_x", None)], ids=[*NO_AUTOMATIC_PARK, "no coder"]
)
def test_no_automatic_park_starts_with(box, start, case):
    change, options, expected = NO_AUTOMATIC_PARK.get(case, (lambda box: None, [], 0))
    park_with_room(box)
    change(box)
    code, _, _ = start(*options)
    assert code == expected and helpers(box) == [] and box.alerts == []


@A_CODER
def test_an_automatic_park_that_cannot_start_is_a_warning_and_alerts_and_the_prompt_stays_the_same(box, start, read_prompt):
    park_with_room(box)
    box.answers.append(answer(lambda command: is_new_session(command) and command[command.index("-s") + 1] != CODER))
    code, output, _ = start()
    assert (code, output["output_state"], output["resumed"]) == (0, "started", True) and output["warnings"]
    assert box.tmux == {CODER} and len(box.alerts) == 1
    without_helper = read_prompt(output["tmux_command"])
    box.tmux.add(f"{CODER}-automatic-park")
    assert f"{CODER}-automatic-park" in without_helper and without_times(without_helper) == without_times(read_prompt(output["tmux_command"]))


@A_CODER
@pytest.mark.parametrize(("value", "is_due"), [(None, True), (45, True), (0, False), (600.0, False)], ids=["default", "45", "0", "600.0, which is unusable"])
def test_a_reopened_session_is_told_whether_it_parks_by_itself(box, start_and_read_prompt, value, is_due):
    box.write_config(park_quiet_wait_s=value)
    park_with_room(box)
    output, text = start_and_read_prompt()
    assert_says_reopened(text)
    assert bool(helpers(box)) is is_due and bool(output["warnings"]) is (value == 600.0 and not is_due)
    about_the_command = [part for part in re.split(r"(?<=\.)\s+", text) if "named_agent_park" in part]
    not_to_run_it = [part for part in about_the_command if re.search(r"(\bnot|n't|\bnever|\bwithout|\bno need)\b[^.;]*\bnamed_agent_park\b", part)]
    parks_by_itself = re.search(r"\bparks?\b[^.]*\b(by itself|on its own)\b|\b(by itself|on its own)\b[^.]*\bparks?\b", text)
    cancels = re.search(rf"tmux kill-session -t (['\"]?)={CODER}-automatic-park\1(?![\w-])", text)
    if is_due:
        assert parks_by_itself and cancels and not_to_run_it, text
        before = r"\b(even (if|though)|whatever|before|instead of|over|overrides?|replaces?)\b"  # the standing text tells every agent to run the command
        standing_text = r"\b(standing text|system prompt|instructions)\b"
        goes_first = [part for part in re.split(r"(?<=\.)\s+", text) if re.search(rf"{before}[^.;]*{standing_text}", part)]
        assert goes_first and all(part in not_to_run_it + goes_first or re.search(r"\bcancel", part) for part in about_the_command), text  # only after a cancel
        assert re.search(r"\bcancel\b[^.]*\btimer\b|\btimer\b[^.]*\bcancel\b", text), text
    else:
        assert about_the_command and not not_to_run_it and re.search(r"\b(work|job)\b", " ".join(about_the_command)), text
        assert not parks_by_itself and "automatic-park" not in text, text


@A_CODER
def test_after_a_crash_a_reopened_session_is_told_that_it_no_longer_parks_by_itself(box, start_and_read_prompt):
    transcript = park_with_room(box)
    assert "automatic-park" in start_and_read_prompt()[1]
    box.tmux.clear()
    box.commands.clear()
    a_while_later = time.time() + 1_000
    os.utime(transcript, (a_while_later, a_while_later))
    output, text = start_and_read_prompt()
    assert (output["resumed"], output["session_id"], helpers(box)) == (True, OLD_ID, []) and "crash" in text
    assert_says_that_it_no_longer_parks_by_itself(text)


STILL_WAITING = [("quiet-park", "new"), ("automatic-park", "after a crash"), ("quiet-park", "reopened"), ("automatic-park", "reopened")]


@A_CODER
@pytest.mark.parametrize(("kind", "session"), STILL_WAITING)
def test_a_start_first_ends_a_helper_that_still_waits(box, start, kind, session):
    """Otherwise the old helper could end the new session."""
    if session == "after a crash":
        crash(box)
    if session == "reopened":
        park_with_room(box)
    box.tmux.add(f"{CODER}-{kind}")
    at_the_start = []

    def watch(command):
        if is_new_session(command) and command[command.index("-s") + 1] == CODER:
            at_the_start.append(set(box.tmux))

    box.answers.append(watch)
    assert start()[0] == 0 and at_the_start == [set()]
    assert box.tmux == {CODER} | ({f"{CODER}-automatic-park"} if session == "reopened" else set())


@A_CODER
@pytest.mark.parametrize(("kind", "case"), [("quiet-park", "--dry-run"), ("automatic-park", "runs")])
def test_a_start_that_starts_nothing_leaves_a_helper_that_waits(box, start, kind, case):
    park_with_room(box)
    box.tmux |= {f"{CODER}-{kind}"} | ({CODER} if case == "runs" else set())
    before = set(box.tmux)
    code, _, _ = start(*(["--dry-run"] if case == "--dry-run" else []))
    assert code == (1 if case == "runs" else 0) and box.tmux == before


@A_CODER
def test_a_reopened_session_moves_to_the_newest_main_from_a_branch_that_was_merged(box, start):
    park_with_room(box)
    box.git("switch", "-q", "-c", f"{CODER}/task")
    box.pull_requests[box.commit("local")] = [MERGED]
    newest = box.move_main()
    assert start()[1]["resumed"] is True
    assert box.git("rev-parse", "HEAD") == newest and box.git("branch", "--show-current") == ""


@A_CODER
@pytest.mark.parametrize(
    "change", [lambda box: box.commit("local"), lambda box: (box.worktree / "untracked").write_text("new")], ids=["own commit", "untracked"]
)
def test_a_reopened_session_with_unmerged_work_keeps_its_worktree(box, start, change):
    park_with_room(box)
    change(box)
    box.move_main()
    before = box.git("rev-parse", "HEAD"), box.git("status", "--porcelain")
    assert start()[1]["resumed"] is True
    assert (box.git("rev-parse", "HEAD"), box.git("status", "--porcelain")) == before


@A_CODER
def test_a_reopened_session_is_told_so_and_gets_no_reads(stocked, start_and_read_prompt):
    park_with_room(stocked)
    _, text = start_and_read_prompt()
    assert_says_reopened(text)
    assert re.search(r"\bworktree\b", text) and re.search(r"\bmain\b", text)
    assert "scratch folder" in text and "90 minutes" in text and re.search(rf"~/\.local/state/nn-agents/{CODER}(?![\w-])", text)
    assert "gh api user" not in text and "auth status" not in text and NOTE not in text


@A_CODER
@pytest.mark.parametrize("case", ["--fresh", "--previous_transcript", "no transcript", "empty transcript"])
def test_a_coders_parked_session_is_not_opened_again_with(stocked, start, start_and_read_prompt, case):
    transcript = park_with_room(stocked)
    options = {"--fresh": ["--fresh"], "--previous_transcript": ["--previous_transcript", str(transcript)]}.get(case, [])
    if case == "no transcript":
        transcript.unlink()
    if case == "empty transcript":
        transcript.write_text("")
    output, text = start_and_read_prompt(*options)
    assert output["resumed"] is False and output["session_id"] != OLD_ID and text.startswith(f"Start up as {CODER}.")
    assert json.loads(stocked.record.read_text()) == {"session_id": output["session_id"], "resumed_at": None}


@A_CODER
def test_a_dry_run_after_a_coders_park_changes_nothing(box, start):
    park_with_room(box)
    box.move_main()
    before = box.files_and_contents()
    code, output, _ = start("--dry-run")
    assert (code, output["resumed"], output["session_id"]) == (0, True, OLD_ID) and box.files_and_contents() == before


@A_CODER
def test_a_reopening_that_fails_in_tmux_can_be_run_again(box, start_and_read_prompt, start):
    park_with_room(box)
    box.answers.append(answer(is_new_session))
    assert start()[0] == 2
    box.answers.clear()
    output, text = start_and_read_prompt()
    assert (output["resumed"], output["session_id"]) == (True, OLD_ID)
    assert_says_reopened(text)


@A_CODER
@pytest.mark.parametrize(("lived", "resumed"), [(599, False), (600, True)])
def test_a_coder_that_crashed_is_treated_as_any_agent(stocked, start_and_read_prompt, lived, resumed):
    transcript = write_noted_transcript(stocked, OLD_ID)
    stocked.write_record(OLD_ID, resumed_at=10_000)
    os.utime(transcript, (10_000 + lived, 10_000 + lived))
    (stocked.worktree / "untracked_file").unlink()
    head, newest = stocked.git("rev-parse", "HEAD"), stocked.move_main()
    output, text = start_and_read_prompt()
    assert output["resumed"] is resumed and stocked.git("rev-parse", "HEAD") == (head if resumed else newest)
    assert "reopened" not in text and ("crash" in text and "restarted" in text) is resumed


CONFIGS = {
    "not in agents": lambda box: box.write_config(agents={}),
    "no agents": lambda box: box.write_config(agents=None),
    "no session_note": lambda box: box.write_config(),
    "ignored keys, session_note false": lambda box: box.write_ignored_keys(session_note=False),
    "ignored keys, session_note not a boolean": lambda box: box.write_ignored_keys(session_note="x"),
}


@pytest.mark.parametrize("agent_name", [NAME, CODER])
@pytest.mark.parametrize("change", CONFIGS.values(), ids=CONFIGS)
def test_after_a_park_a_new_session_is_told_everything_whatever_these_keys_of_the_config_say(stocked, start, close, start_and_read_prompt, agent_name, change):
    change(stocked)
    old = start()[1]["session_id"]
    write_noted_transcript(stocked, old)
    pull_requests, stocked.open_pull_requests = stocked.open_pull_requests, ""  # with an open one, a coder's session would be reopened
    close(old)
    stocked.open_pull_requests = pull_requests
    _, text = start_and_read_prompt()
    assert text.startswith(f"Start up as {agent_name}.") and all(part in text for part in ("untracked_file", PULL, "OWN FREE TITLE"))
    assert_holds_the_last_session(stocked, text)


# --- --resume_without_prompt, after a program ended an idle session on purpose


NOTHING_TO_RESUME = {  # how to leave the agent, and which of the three causes the reasons then give
    "no record": (lambda box: (crash(box), box.record.unlink()), "no usable record"),
    "a damaged record": (lambda box: (crash(box), box.record.write_text("{damaged")), "no usable record"),
    "parked": (park_with_room, "parked"),
    "no transcript": (lambda box: crash(box).unlink(), "no transcript"),
    "an empty transcript": (lambda box: crash(box, text=""), "no transcript"),
}


@A_CODER
def test_resume_without_prompt_opens_the_session_again_and_starts_no_turn(box, start, read_command):
    option = "--resume_without_prompt"
    crash(box)
    *ordinary, prompt = read_command(start()[1]["tmux_command"])
    assert f"--resume={OLD_ID}" in ordinary and "crash" in prompt
    box.tmux.clear()
    # After the first two crashes, a start without the option would begin a new session. Then nobody writes to the session, so its transcript stays the same.
    for written_at, options in ((9_999, [option]), (10_599, [option]), (None, [option]), (None, [])):
        if written_at:
            crash(box, resumed_at=10_000, written_at=written_at)
        listed = len(box.session_list())
        code, output, _ = start(*options)
        assert (code, output["output_state"], output["resumed"], output["session_id"]) == (0, "started", True, OLD_ID)
        command = read_command(output["tmux_command"])
        if options:
            assert command == ordinary and json.loads(box.record.read_text()) == {"session_id": OLD_ID, "resumed_at": None}
        else:
            assert command[:-1] == ordinary and "crash" in command[-1]
        [line] = box.session_list()[listed:]
        assert_start_line(line, OLD_ID, resumed=True)
        box.tmux.clear()

    box.docs[INSTRUCTIONS_ID] = "You are trial, and this is new."  # a start would write it to the instructions file
    started, reasons = len(box.started()), {}
    for leave, cause in NOTHING_TO_RESUME.values():
        leave(box)
        before = box.files_and_contents()
        for options in ([option], [option, "--dry-run"]):
            code, output, _ = start(*options)
            assert (code, output["output_state"], output["changed"]) == (1, "nothing_to_resume", False) and output["reasons"]
            assert box.files_and_contents() == before and len(box.started()) == started
            reasons.setdefault(cause, set()).add(" ".join(output["reasons"]))
    causes = list(reasons.values())
    assert len(causes) == 3 and not (causes[0] & causes[1] or causes[0] & causes[2] or causes[1] & causes[2]), reasons


# --- a session that belongs to another Claude account


OLD, NEW, THIRD = ((account, ORGANIZATION) for account in (FIRST_ACCOUNT, SECOND_ACCOUNT, THIRD_ACCOUNT))
OLD_IN_ANOTHER_ORGANIZATION = (FIRST_ACCOUNT, "eeeeeeee-1111-4111-8111-111111111111")


def move(old, new):
    """The key with which Claude Code notes that the user approved this change of account."""
    return f"login:{old[0]}:{old[1]}>login:{new[0]}:{new[1]}"


OWNERS = {  # the owners in the transcript, who is signed in, which changes the user approved, and whether the session is resumed
    "another account": ([OLD], NEW, {}, False),
    "another organization": ([OLD], OLD_IN_ANOTHER_ORGANIZATION, {}, False),
    "a change that is not approved": ([OLD], NEW, {move(OLD, NEW): False}, False),
    "another change is approved": ([OLD], NEW, {move(OLD, THIRD): True}, False),
    "only the change back is approved": ([OLD], NEW, {move(NEW, OLD): True}, False),
    "another account since the last line": ([NEW, OLD], NEW, {}, False),
    "the same account": ([OLD], OLD, {}, True),
    "an approved change": ([OLD], NEW, {move(OLD, NEW): True}, True),
    "the same account since the last line": ([OLD, NEW], NEW, {}, True),
    "no owner": ([], NEW, {}, True),
    "nobody signed in": ([OLD], None, {}, True),
}


@pytest.mark.parametrize(("owners", "signed_in", "approved", "is_resumed"), OWNERS.values(), ids=OWNERS)
@pytest.mark.parametrize("agent_name", ["trial", CODER], ids=["after a crash", "a coder's parked session"])
def test_a_session_of_another_account_is_not_resumed(box, start, read_command, owners, signed_in, approved, is_resumed):
    has_crashed = box.name != CODER
    box.write_record(OLD_ID, **({} if has_crashed else {"parked": True}))
    write_noted_transcript(box, OLD_ID, after=[*(session_owner(*owner) for owner in owners), {"type": "system", "subtype": "turn_duration"}])
    account = {"oauthAccount": {"accountUuid": signed_in[0], "organizationUuid": signed_in[1]}} if signed_in else {}
    box.claude_json.write_text(json.dumps({**account, "approvedAccountMoves": approved}))
    newest = box.move_main()

    if has_crashed and not is_resumed:
        before = box.files_and_contents()
        for options in ([], ["--dry-run"]):
            code, output, _ = start("--resume_without_prompt", *options)
            assert (code, output["output_state"], output["changed"]) == (1, "nothing_to_resume", False) and output["reasons"]
            assert box.files_and_contents() == before and box.started() == []
    elif has_crashed:
        code, output, _ = start("--resume_without_prompt")
        assert (code, output["resumed"], output["session_id"]) == (0, True, OLD_ID)
        box.tmux.clear()

    code, output, _ = start()
    assert (code, output["output_state"], output["resumed"], output["session_id"] == OLD_ID) == (0, "started", is_resumed, is_resumed)
    command = read_command(output["tmux_command"])
    assert (f"--resume={OLD_ID}" if is_resumed else f"--session-id={output['session_id']}") in command
    assert json.loads(box.claude_json.read_text())["approvedAccountMoves"] == approved
    if not is_resumed:
        assert output["warnings"] and helpers(box) == [] and box.git("rev-parse", "HEAD") == newest
        assert_holds_the_last_session(box, command[-1])


# --- --first_prompt_only, for a session that is already open


FIRST_PROMPT_ONLY = "--first_prompt_only"
A, B, C, D = (f"{letter * 8}-2222-4333-8444-555555555555" for letter in "abcd")
OLD_TEXTS = pytest.mark.parametrize("has_old_texts", [False, True], ids=["no older texts", "older texts"])


@pytest.fixture
def opened(stocked, monkeypatch):
    """stocked, in a process that is no Claude Code session and has only gh's saved sign-in, whatever runs the tests. One earlier session, with a note."""
    for variable in ("CLAUDE_CODE_SESSION_ID", "NN_GITHUB_APP", *GITHUB_TOKEN_VARIABLES):
        monkeypatch.delenv(variable, raising=False)
    stocked.saved_sign_in = ACCOUNT
    stocked.transcript = write_project_transcript(stocked, OLD_ID)
    return stocked


def write_project_transcript(box, session_id, *, written_at=10_000, entrypoints=(None, "cli"), folder=None):
    """A session with a note in the worktree's project folder: one line for each entrypoint, or without one."""
    records = [
        {**types(f'THE WORDS OF {session_id}, "entrypoint": "sdk-cli"'), "entrypoint": entrypoint} if entrypoint else {"type": "mode", "mode": "normal"}
        for entrypoint in entrypoints
    ]
    transcript = (folder or box.project_folder()) / f"{session_id}.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text("".join(json.dumps(record) + "\n" for record in records))
    os.utime(transcript, (written_at, written_at))
    box.write_note(session_id, f"THE NOTE OF {session_id}")
    return transcript


def write_old_texts(box):
    box.first_prompt.write_text("AN OLDER TEXT")
    box.dialog.write_text("AN OLDER TEXT")


def everything_else(box):
    """Every folder, and every file with its content, but for the two files that the option writes."""
    folders = {str(path) for path in box.folder.rglob("*") if path.is_dir()}
    written = {str(box.first_prompt), str(box.dialog)}
    return folders, {path: content for path, content in box.files_and_contents().items() if path not in written}


def assert_wrote_the_text_about(box, output, session_id):
    text, dialog = box.first_prompt.read_text(), box.dialog.read_text()
    assert re.findall(r"THE NOTE OF (\S+)", text) == [session_id]
    assert set(re.findall(r"THE WORDS OF ([\w-]+)", dialog)) == {session_id}
    assert Path(output["previous_transcript"]).stem == session_id


@OLD_TEXTS
def test_first_prompt_only_writes_two_files_and_changes_nothing_that_a_start_changes(opened, start, has_old_texts):
    opened.claude_json.write_text("{}")
    (opened.worktree / "untracked_file").unlink()  # so that a start would move the worktree
    opened.move_main()
    if has_old_texts:
        write_old_texts(opened)
    before = everything_else(opened)
    code, output, _ = start(FIRST_PROMPT_ONLY)
    assert (code, output["output_state"], output["changed"]) == (0, "first_prompt_written", True)
    assert (output["first_prompt_file"], output["previous_transcript"]) == (str(opened.first_prompt), str(opened.transcript))
    assert everything_else(opened) == before and opened.started() == [] and opened.tmux == set()
    assert_wrote_the_text_about(opened, output, OLD_ID)
    assert "AN OLDER TEXT" not in opened.first_prompt.read_text() + opened.dialog.read_text()
    changeable = lambda: [opened.git("rev-parse", "HEAD"), author(opened), opened.instructions.read_text(), opened.claude_json.read_text()]
    unchanged = changeable()
    assert start()[0] == 0 and not any(now == then for now, then in zip(changeable(), unchanged))  # a start does change each of them


@pytest.mark.parametrize("saved_sign_in", [ACCOUNT, "someone-else", None])
def test_first_prompt_only_looks_up_pull_requests_with_the_sign_in_of_a_started_session(opened, start, monkeypatch, saved_sign_in):
    for variable, token in GIVEN_TOKENS.items():
        monkeypatch.setenv(variable, token)
    opened.logins = {GIVEN_TOKENS["GH_TOKEN"]: "someone-else"}
    opened.saved_sign_in = saved_sign_in
    code, output, _ = start(FIRST_PROMPT_ONLY)
    environments = [given for command, given in zip(opened.commands, opened.environments) if is_pr_list(command)]
    assert code == 0 and environments
    for given in environments:
        tokens = {variable: given[variable] for variable in GITHUB_TOKEN_VARIABLES & set(given)}
        assert tokens == ({} if saved_sign_in == ACCOUNT else {"GH_TOKEN": TOKEN})
    text = opened.first_prompt.read_text()
    assert PULL in text and "github_pat" not in text + opened.dialog.read_text() + json.dumps([output, opened.commands])


@pytest.mark.parametrize(
    ("token_is_of", "saved_sign_in", "is_told"),
    [(ACCOUNT, "someone-else", False), ("someone-else", ACCOUNT, True), (None, "someone-else", True)],
    ids=["a token of the account", "a token of another account", "a saved sign-in of another account"],
)
def test_first_prompt_only_says_when_the_process_is_signed_in_as_another_account(opened, start, monkeypatch, token_is_of, saved_sign_in, is_told):
    start(FIRST_PROMPT_ONLY)
    healthy = opened.first_prompt.read_text()
    opened.saved_sign_in, token = saved_sign_in, "github_pat_of_the_process" if token_is_of else None
    if token:
        opened.logins = {token: token_is_of}
        monkeypatch.setenv("GH_TOKEN", token)
    before = len(opened.commands)
    code, output, _ = start(FIRST_PROMPT_ONLY)
    new = zip(opened.commands[before:], opened.environments[before:])
    assert code == 0 and {given.get("GH_TOKEN") for command, given in new if command[:3] == ["gh", "api", "user"]} == {token}
    text = opened.first_prompt.read_text()
    told = "\n".join(line for line in text.splitlines() if line not in healthy.splitlines())
    advice = ("someone-else", ACCOUNT, "gh", "git push", "token")
    assert all(re.search(rf"\b{word}\b", told) for word in advice) if is_told else not re.search(r"\bgit push\b|\btoken\b", told), told
    assert "github_pat" not in text + opened.dialog.read_text() + json.dumps([output, opened.commands])


def test_first_prompt_only_writes_what_a_real_start_tells_claude(opened, start, start_and_read_prompt):
    opened.instruct(WITH_BOTH_PARTS)
    push_docs(opened, DOCS)
    options = ["--previous_transcript", str(opened.transcript)]
    start(*options)  # after this, a start has nothing left to change
    opened.tmux.clear()
    _, text = start_and_read_prompt(*options)
    opened.tmux.clear()
    shutil.rmtree(opened.start_docs)
    assert start(FIRST_PROMPT_ONLY, *options)[0] == 0
    assert opened.read_start_docs(opened.first_prompt.read_text()) == list(DOCS.values())
    assert all(part in text for part in (AT_THE_START, f"THE NOTE OF {OLD_ID}", "untracked_file", PULL, "OWN FREE TITLE"))
    assert without_times(opened.first_prompt.read_text()).rstrip("\n") == without_times(text).rstrip("\n")


NEEDED = {
    "no worktree": lambda box: shutil.rmtree(box.worktree),
    "no instructions": lambda box: box.instructions.unlink(),
    "blank instructions": lambda box: box.instructions.write_text(" \n"),
    "no token": lambda box: box.token.unlink(),
    "blank token": lambda box: box.token.write_text(" \n"),
    "no tmux": lambda box: box.answers.append(answer(lambda command: command[0] == "tmux", error=FileNotFoundError("tmux"))),
}


@pytest.mark.parametrize("breaking", NEEDED.values(), ids=NEEDED)
def test_first_prompt_only_writes_nothing_without_what_it_needs(opened, start, breaking):
    breaking(opened)
    code, output, err = start(FIRST_PROMPT_ONLY)
    assert (code, output["output_state"]) == (2, "error") and output["reasons"] and len(err.splitlines()) == 1
    assert not opened.first_prompt.exists() and not opened.dialog.exists()


def test_first_prompt_only_does_not_look_at_the_rest(opened, start):
    opened.answers.append(answer(lambda command: command[:3] == ["gh", "api", "user"]))  # GitHub refuses the token
    opened.git("config", "user.name", "someone-else")
    opened.claude_json.write_text("{damaged")
    code, output, _ = start(FIRST_PROMPT_ONLY)
    assert (code, output["output_state"]) == (0, "first_prompt_written")
    assert_wrote_the_text_about(opened, output, OLD_ID)
    assert not any(is_export(command) for command in opened.commands)


def test_first_prompt_only_writes_nothing_while_the_agent_runs_in_tmux(opened, start):
    opened.tmux.add(NAME)
    code, output, err = start(FIRST_PROMPT_ONLY)
    assert (code, output["output_state"], output["changed"]) == (1, "already_running", False) and output["reasons"] and len(err.splitlines()) == 1
    assert not opened.first_prompt.exists() and not opened.dialog.exists()


def test_first_prompt_only_makes_the_agents_folder_if_it_is_missing_and_a_dry_run_does_not(opened, start):
    shutil.rmtree(opened.record.parent)
    assert start(FIRST_PROMPT_ONLY, "--dry-run")[0] == 0 and not opened.record.parent.exists()
    assert start(FIRST_PROMPT_ONLY)[0] == 0 and opened.first_prompt.is_file() and opened.dialog.is_file()


def test_first_prompt_only_ignores_tmux_sessions_whose_names_only_begin_with_the_name(opened, start):
    opened.tmux |= {f"{NAME}-quiet-park", f"{NAME}2"}
    assert start(FIRST_PROMPT_ONLY)[0] == 0 and opened.first_prompt.exists()


@pytest.mark.parametrize(("has_old_texts", "is_running"), [(False, False), (True, True)], ids=["no older texts, not running", "older texts, running"])
def test_a_dry_run_of_first_prompt_only_reports_what_a_real_run_would_do_and_writes_nothing(opened, start, has_old_texts, is_running):
    push_docs(opened, DOCS)
    if has_old_texts:
        write_old_texts(opened)
        write_older_copy(opened)
    if is_running:
        opened.tmux.add(NAME)
    before = everything_else(opened), opened.files_and_contents()
    code, output, _ = start(FIRST_PROMPT_ONLY, "--dry-run")
    assert (everything_else(opened), opened.files_and_contents()) == before and output["changed"] is not is_running
    planned = ("/first_prompt.md", "/previous_dialog.md", "/start_docs/")
    assert is_running or all(NAME + path in json.dumps(output["planned_actions"]) for path in planned)
    real_code, real_output, _ = start(FIRST_PROMPT_ONLY)
    same = lambda fields: {key: value for key, value in fields.items() if key not in ("dry_run", "planned_actions")}
    assert code == real_code and same(output) == same(real_output)


# Of the sessions A, B and C, B was written last, then C. The session list names A.
PREVIOUS = {
    "written last": (lambda box, patch: None, B),
    "the running session was written last": (lambda box, patch: patch.setenv("CLAUDE_CODE_SESSION_ID", B), C),
    "claude -p was written last": (lambda box, patch: write_project_transcript(box, B, written_at=30_000, entrypoints=["sdk-cli"]), C),
    "claude -p, not in its first line": (lambda box, patch: write_project_transcript(box, B, written_at=30_000, entrypoints=[None, "sdk-cli"]), C),
    "the desktop app, and claude -p later": (lambda box, patch: write_project_transcript(box, B, written_at=30_000, entrypoints=["claude-desktop", "sdk-cli"]), B),
    "another worktree's was written last": (lambda box, patch: write_project_transcript(box, D, written_at=40_000, folder=box.project_folder(f"{NAME}_2")), B),
    "a subagent's was written last": (lambda box, patch: write_project_transcript(box, D, written_at=40_000, folder=box.project_folder() / B / "subagents"), B),
}  # fmt: skip


def write_three_sessions(box):
    for session_id, written_at in ((A, 9_000), (B, 30_000), (C, 20_000)):
        write_project_transcript(box, session_id, written_at=written_at)
    line = {"event": "start", "at": "2026-12-08T16:00:00-08:00", "session_id": A, "resumed": False, "previous_session_id": None}
    box.session_list_file.write_text(json.dumps(line) + "\n")


@pytest.mark.parametrize(("change", "previous"), PREVIOUS.values(), ids=PREVIOUS)
def test_first_prompt_only_takes_the_session_that_was_written_last_as_the_previous_one(opened, start, monkeypatch, change, previous):
    write_three_sessions(opened)
    change(opened, monkeypatch)
    code, output, _ = start(FIRST_PROMPT_ONLY)
    assert code == 0 and output["previous_transcript"] == str(opened.project_folder() / f"{previous}.jsonl")
    assert_wrote_the_text_about(opened, output, previous)


def test_first_prompt_only_with_a_previous_transcript_takes_that_one(opened, start):
    write_three_sessions(opened)
    code, output, _ = start(FIRST_PROMPT_ONLY, "--previous_transcript", str(opened.transcript))
    assert code == 0 and output["previous_transcript"] == str(opened.transcript)
    assert_wrote_the_text_about(opened, output, OLD_ID)


@pytest.mark.parametrize("has_folder", [False, True], ids=["no project folder", "only the running session and claude -p"])
def test_first_prompt_only_says_when_there_is_no_previous_session(opened, start, monkeypatch, has_folder):
    shutil.rmtree(opened.project_folder())
    if has_folder:
        write_project_transcript(opened, A)
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", A)
        write_project_transcript(opened, B, entrypoints=["sdk-cli"])
    code, output, _ = start(FIRST_PROMPT_ONLY)
    assert (code, output["output_state"], output["previous_transcript"]) == (0, "first_prompt_written", None)
    text = opened.first_prompt.read_text()
    assert_says_that_there_is_no_earlier_session(text)
    assert "THE NOTE OF" not in text and PULL in text


@A_CODER
def test_first_prompt_only_is_about_a_new_session_even_after_a_coders_park(opened, start):
    record = json.dumps({"session_id": OLD_ID, "resumed_at": None, "parked": True})
    opened.record.write_text(record)
    code, output, _ = start(FIRST_PROMPT_ONLY)
    assert code == 0 and opened.first_prompt.read_text().startswith(f"Start up as {CODER}.") and opened.record.read_text() == record
    assert_wrote_the_text_about(opened, output, OLD_ID)


def test_first_prompt_only_fails_when_its_text_cannot_be_written(opened, start):
    opened.first_prompt.mkdir()
    before = everything_else(opened)
    code, output, err = start(FIRST_PROMPT_ONLY)
    assert (code, output["output_state"]) == (2, "error") and output["reasons"] and len(err.splitlines()) == 1
    assert everything_else(opened) == before  # nor is a temporary file left behind


@pytest.mark.parametrize("case", ["the dialog can't be written", "no such transcript"])
def test_first_prompt_only_says_when_there_is_no_dialog(opened, start, case):
    start(FIRST_PROMPT_ONLY)
    healthy, options, transcript = opened.first_prompt.read_text(), [], opened.transcript
    opened.dialog.unlink()
    if case == "no such transcript":
        transcript = opened.folder / f"{NEW_ID}.jsonl"
        options = ["--previous_transcript", str(transcript)]
    else:
        opened.dialog.mkdir()
    before = everything_else(opened)
    code, output, _ = start(FIRST_PROMPT_ONLY, *options)
    assert (code, output["output_state"]) == (0, "first_prompt_written") and everything_else(opened) == before
    assert_says_that_there_is_no_dialog(opened.first_prompt.read_text(), healthy, transcript)


@BUILDING_FAILS
def test_first_prompt_only_writes_the_shorter_prompt_after_an_unexpected_failure(opened, start, match):
    build_fails(opened, match)
    code, output, _ = start(FIRST_PROMPT_ONLY)
    text = opened.first_prompt.read_text()
    assert (code, output["output_state"]) == (0, "first_prompt_written")
    assert text.startswith("Start up as trial.") and "launch command" in text.splitlines()[-1] and re.search(r"\bpreloaded\b", text)
    assert str(opened.transcript) in text and str(opened.note_file(OLD_ID)) in text


# --- the start docs


KINDS = ("nn-leader", "test_manager", "test_coder", "coder", "manager", "other")
FIRST, SECOND = "docs/FIRST.md", "src/nn/SECOND.md"
DOCS = {FIRST: "# First\n\nTHE FIRST DOC.\n", SECOND: "# Second\n\nTHE SECOND DOC.\n"}


def push_docs(box, docs, sections=None):
    """Every kind of agent gets these docs, whole or only these sections of a doc."""
    entries = [{"file": path, **({"sections": sections[path]} if sections and path in sections else {})} for path in docs]
    box.push_start_docs(docs, dict.fromkeys(KINDS, entries))


def write_older_copy(box):
    box.start_docs.mkdir(parents=True)
    (box.start_docs / "older.md").write_text("AN OLDER COPY")


NO_KEY = object()


@pytest.mark.parametrize(
    ("agents", "gets_them", "is_usable"),
    [
        ("all", True, True),
        (["other", NAME], True, True),
        (["other"], False, True),
        ([], False, True),
        (NO_KEY, False, True),
        (None, False, False),
        (5, False, False),
        (NAME, False, False),
        ([NAME, 5], False, False),
    ],
)
def test_only_the_agents_that_the_config_names_get_the_start_docs(box, start_and_read_prompt, agents, gets_them, is_usable):
    push_docs(box, DOCS)
    if agents is NO_KEY:
        box.write_config()
    else:
        box.give_start_docs_to(agents)
    output, text = start_and_read_prompt()
    assert any("start_docs_agents" in warning for warning in output["warnings"]) is not is_usable
    assert box.read_start_docs(text) == (list(DOCS.values()) if gets_them else [])
    if not gets_them:
        assert not re.search(r"\bstart.docs?\b", text, re.IGNORECASE) and not box.start_docs.exists()


@pytest.mark.parametrize("case", ["new", "resumed", "--dry-run", FIRST_PROMPT_ONLY])
def test_an_unusable_list_of_agents_in_the_config_is_a_warning_at_every_start(opened, start, read_command, case):
    if case == "resumed":
        crash(opened)
    opened.write_config(start_docs_agents=5, claude_ai_plugins_agents=5)
    code, output, _ = start(*([case] if case.startswith("--") else []))
    assert code == 0 and output.get("resumed", False) is (case == "resumed")
    for key in ("start_docs_agents", "claude_ai_plugins_agents"):
        assert any(key in warning for warning in output["warnings"])
    if not case.startswith("--"):
        assert read_settings(read_command(output["tmux_command"])) == [ALL_AGENT_SETTINGS | NO_CLAUDE_AI_PLUGINS | NO_UNUSED_TOOLS | NO_ARTIFACTS]


@pytest.mark.parametrize(
    ("agent_name", "kind"),
    [
        ("nn-leader", "nn-leader"),
        ("trial_test_manager", "test_manager"),
        ("trial_test_coder", "test_coder"),
        ("trial_test_coder_2", "test_coder"),
        ("trial_coder", "coder"),
        ("trial_coder_3", "coder"),
        ("trial_manager", "manager"),
        ("trial", "other"),
        ("trial_coder_x", "other"),
        ("trial_tester", "other"),
    ],
)
def test_each_kind_of_agent_gets_its_own_docs(box, start_and_read_prompt, kind):
    box.push_start_docs({f"{each}.md": f"FOR {each}\n" for each in KINDS}, {each: [{"file": f"{each}.md"}] for each in KINDS})
    assert box.read_start_docs(start_and_read_prompt()[1]) == [f"FOR {kind}\n"]


SECTIONS = [  # the parts of a doc, and whether a copy with the listed sections holds each
    ("# A Doc\n\nABOVE ALL SECTIONS.\n\n", True),
    ("## 1. Speak up\n\nSPEAK UP TEXT.\n\n### A smaller heading\n\nSMALLER TEXT.\n\n```\n## in code\n```\n\nSTILL SPEAKING.\n\n", True),
    ("## 2. Out one\n\nOUT ONE TEXT.\n\n", False),
    ("## 3. Fix the [root cause](causes.md) first\n\nCAUSE TEXT.\n\n", True),
    ("# A new part\n\nNEW PART TEXT.\n\n", False),
    ("## 10. The key a\\_b\n\nKEY TEXT.\n\n", True),
    ("## Out two\n\nOUT TWO TEXT.\n", False),
]
LISTED = ["Speak up", "Fix the root cause first", "The key a_b"]


def filled_lines(text):
    return [line for line in text.splitlines() if line.strip()]


def test_a_doc_with_listed_sections_is_copied_without_the_others_which_one_line_names(box, start_and_read_prompt):
    push_docs(box, {FIRST: "".join(part for part, _ in SECTIONS)}, {FIRST: LISTED})
    [copy] = box.read_start_docs(start_and_read_prompt()[1])
    kept = "".join(part for part, is_kept in SECTIONS if is_kept).replace("[root cause](causes.md)", "root cause").replace("\\_", "_")
    *body, last = filled_lines(copy)
    assert body == filled_lines(kept)
    assert all(name in last for name in ("Out one", "Out two", FIRST)) and not any(name in last for name in LISTED)


@pytest.mark.parametrize("is_reachable", [True, False], ids=["origin answers", "origin can't be reached"])
def test_the_copies_hold_the_text_of_origins_main_whatever_the_worktree_holds(box, start_and_read_prompt, is_reachable):
    box.push_to_main({FIRST: "AN OLDER TEXT\n"})
    box.git("switch", "-q", "-c", f"{NAME}/task", "origin/main")
    box.commit("own")
    push_docs(box, DOCS)
    if not is_reachable:
        box.git("remote", "set-url", "origin", str(box.folder / "gone"), folder=box.repository)
    text = start_and_read_prompt()[1]
    assert box.read_start_docs(text) == list(DOCS.values())
    assert (box.worktree / FIRST).read_text() == "AN OLDER TEXT\n" and not (box.worktree / SECOND).exists()


def test_a_copy_has_no_relative_links_to_md_files_and_no_escaped_underscores_outside_code(box, start_and_read_prompt):
    stays = "[a page](https://example.com/page.md), [a site](https://example.com), [a program](tool.py), [below](#below), `[code](code.md) a\\_b`.\n"
    code = "\n```\n[more code](code.md) c\\_d\n```\n"
    push_docs(box, {FIRST: f"See [the rules](../docs/rules.md), [one rule](rules.md#3-speak-up) and d\\_e.\n{stays}{code}"})
    assert box.read_start_docs(start_and_read_prompt()[1]) == [f"See the rules, one rule and d_e.\n{stays}{code}"]


def long_doc(size):
    """A text of this many bytes, in lines of 99 bytes and a shorter last one."""
    return ("é" * 49 + "\n") * ((size - 1) // 99) + "z" * ((size - 1) % 99) + "\n"


@pytest.mark.parametrize(("size", "parts"), [(50_000, 1), (50_001, 2), (120_000, 3)])
def test_a_copy_of_more_than_50000_bytes_is_split_at_line_ends(box, start_and_read_prompt, size, parts):
    push_docs(box, {FIRST: long_doc(size)})
    copies = box.read_start_docs(start_and_read_prompt()[1])
    assert "".join(copies) == long_doc(size) and len(long_doc(size).encode()) == size
    assert len(copies) == parts and all(len(copy.encode()) <= 50_000 and copy.endswith("\n") for copy in copies)


def test_long_start_docs_and_long_other_parts_leave_every_copy_named(parked, start_and_read_prompt):
    for _, make_long in LONG.values():
        make_long(parked)
    push_docs(parked, {FIRST: long_doc(120_000), SECOND: DOCS[SECOND]})
    text = start_and_read_prompt()[1]
    assert len(text.encode()) < 48_000 and "".join(parked.read_start_docs(text)) == long_doc(120_000) + DOCS[SECOND]
    sentences = re.split(r"(?<=[.:])\s+", text)
    assert any(
        re.search(r"\bread\b", part, re.IGNORECASE) and re.search(r"\bfiles?\b", part) and re.search(r"n't\b|\bnot\b|\bmissing\b", part) for part in sentences
    )


def test_a_second_new_session_has_only_its_own_copies(box, start_and_read_prompt):
    push_docs(box, {FIRST: long_doc(120_000), SECOND: DOCS[SECOND]})
    start_and_read_prompt()
    box.tmux.clear()
    push_docs(box, {FIRST: DOCS[FIRST]})
    text = start_and_read_prompt("--fresh")[1]
    assert box.read_start_docs(text) == [DOCS[FIRST]]
    assert [file for file in box.start_docs.rglob("*") if file.is_file()] == box.start_doc_copies(text)


START_DOCS_LIST = "src/nn/agent_systems/agent_instructions/agent_start_files.json"
OWNER = "agent_systems_manager"


def list_another_section(box):
    push_docs(box, {FIRST: "ABOVE\n\n## Here\n\nHERE\n", SECOND: DOCS[SECOND]}, {FIRST: ["Here", "Renamed"]})


def put_a_file_in_place_of_the_copies(box):
    shutil.rmtree(box.start_docs)
    box.start_docs.write_text("a file")


INCOMPLETE = {  # what breaks, what the prompt then names, and what stands in the copies
    "no list": (lambda box: box.push_to_main({START_DOCS_LIST: None}), [START_DOCS_LIST, OWNER], []),
    "a list that isn't JSON": (lambda box: box.push_to_main({START_DOCS_LIST: "{"}), [START_DOCS_LIST, OWNER], []),
    "a list without the kind": (lambda box: box.push_start_docs({}, {"coder": [{"file": FIRST}]}), [START_DOCS_LIST, OWNER], []),
    "a doc that isn't there": (lambda box: box.push_to_main({SECOND: None}), [SECOND], ["THE FIRST DOC."]),
    "a section that isn't there": (list_another_section, [FIRST, "Renamed", OWNER], ["HERE", "THE SECOND DOC."]),
    "no folder for the copies": (put_a_file_in_place_of_the_copies, [FIRST, SECOND], []),
}


@pytest.mark.parametrize(("breaking", "named", "copied"), INCOMPLETE.values(), ids=INCOMPLETE)
def test_what_is_missing_from_the_start_docs_is_said_and_the_rest_is_there(box, start_and_read_prompt, breaking, named, copied):
    push_docs(box, DOCS)
    healthy = start_and_read_prompt()[1]
    box.tmux.clear()
    breaking(box)
    text = start_and_read_prompt("--fresh")[1]
    told = "\n".join(line for line in text.splitlines() if line not in healthy.splitlines() and not line.startswith("@/"))
    assert all(name in told for name in named) and re.search(r"\b(read|report|tell)\b", told, re.IGNORECASE), told
    copies = box.read_start_docs(text)
    assert len(copies) == len(copied) and all(words in copy for words, copy in zip(copied, copies))
    assert sorted(file for file in box.start_docs.rglob("*") if file.is_file()) == sorted(box.start_doc_copies(text))


GLOSSARIES_LIST = "src/nn/pinfo/glossaries/glossaries_list.json"
SHARED = "src/nn/pinfo/glossaries/docs/NN_glossary.md"
OF_TRIAL, OF_OTHER, OF_PINFO = "src/nn/trial/docs/trial__glossary.md", "src/nn/other/docs/other__glossary.md", "src/nn/pinfo/docs/pinfo__glossary.md"
GLOSSARIES = {SHARED: "THE SHARED GLOSSARY\n", OF_TRIAL: "OF TRIAL, see [the rules](../rules.md).\n", OF_OTHER: "OF OTHER\n", OF_PINFO: "OF PINFO\n"}
STARTS = {SHARED: [], OF_TRIAL: ["trial_"], OF_OTHER: ["other_", "trial_co"], OF_PINFO: ["pinfo_"]}
GETS = {  # which start docs each agent gets, in this order. Only the kind test_manager doesn't get the shared glossary
    "trial_manager": [FIRST, SHARED, OF_TRIAL, SECOND],
    "trial_coder": [FIRST, SHARED, OF_TRIAL, OF_OTHER, SECOND],
    "trial": [FIRST, SHARED, SECOND],
    "nn-leader": [FIRST, SHARED, OF_TRIAL, OF_OTHER, OF_PINFO, SECOND],
    "pinfo_manager": [FIRST, SHARED, OF_TRIAL, OF_OTHER, OF_PINFO, SECOND],
    "glossaries_manager": [FIRST, SHARED, OF_TRIAL, OF_OTHER, OF_PINFO, SECOND],
    "trial_test_manager": [FIRST, SECOND, OF_TRIAL],
}
WITHOUT_GLOSSARIES = {  # what breaks, and what the prompt then names
    "no list": ({GLOSSARIES_LIST: None}, [GLOSSARIES_LIST, "glossaries_manager"]),
    "a list that isn't JSON": ({GLOSSARIES_LIST: "{"}, [GLOSSARIES_LIST, "glossaries_manager"]),
    "glossaries that aren't a list": ({GLOSSARIES_LIST: '{"glossaries": {}}'}, [GLOSSARIES_LIST, "glossaries_manager"]),
    "a glossary that isn't there": ({OF_TRIAL: None}, [OF_TRIAL]),
}


@pytest.mark.parametrize(("agent_name", "gets"), GETS.items(), ids=GETS)
def test_an_agent_gets_the_glossary_of_its_own_subsystem_too(box, start_and_read_prompt, agent_name, gets):
    box.push_to_main({GLOSSARIES_LIST: json.dumps({"glossaries": [{"file": SHARED, "agent_name_starts": []}]})})
    box.git("switch", "-q", "-c", f"{agent_name}/task", "origin/main")  # the worktree keeps this older list
    box.commit("own")
    kinds = {kind: [{"file": path} for path in (FIRST, SHARED, SECOND) if (kind, path) != ("test_manager", SHARED)] for kind in KINDS}
    docs = {**DOCS, **GLOSSARIES}
    copies = {**docs, OF_TRIAL: "OF TRIAL, see the rules.\n"}
    glossaries = [{"file": path, "agent_name_starts": starts} for path, starts in STARTS.items()]
    box.push_start_docs(docs, kinds, glossaries)
    healthy = start_and_read_prompt()[1]
    assert box.read_start_docs(healthy) == [copies[path] for path in gets]
    if agent_name != "trial_manager":
        return
    for broken, named in WITHOUT_GLOSSARIES.values():
        box.tmux.clear()
        box.push_start_docs({**docs, **broken}, kinds, glossaries)
        text = start_and_read_prompt("--fresh")[1]
        told = "\n".join(line for line in text.splitlines() if line not in healthy.splitlines() and not line.startswith("@/"))
        assert all(name in told for name in named), told
        assert box.read_start_docs(text) == [copies[path] for path in (FIRST, SHARED, SECOND)]


ROSTER_PATH = "src/nn/agent_systems/named_agents/agents_roster.md"
ROSTER_HEAD = "# agents_roster\n\nAbout the agents.\n\n| **Agent Name** | **Area of responsibility (matches name)** | **Live?** |\n| --- | --- | --- |\n"
ROSTER = {  # each agent's area, which begins with a word of its own, and whether it is live
    "trial_manager": ("Apples, see [the trial\\_page](../docs/trial.md).", "yes"),
    "trial_test_manager": ("Bananas.", "yes"),
    "trial_coder": ("Cherries.", "yes"),
    "trial_test_coder": ("Dates.", "yes"),
    "part_coder": ("Elderberries. Works for trial\\_manager.", "yes"),
    "part_test_coder": ("Figs. Works for trial\\_test\\_manager.", "yes"),
    "gone_coder": ("Grapes. Works for trial\\_manager.", "not yet"),
    "other_manager": ("Hazelnuts.", "yes"),
    "other_coder": ("Ivy.", "yes"),
}
AREA_WORDS = {re.match(r"\w+", area).group(): name for name, (area, _) in ROSTER.items()}
TEAM = {"trial_manager", "trial_test_manager", "trial_coder", "trial_test_coder", "part_coder", "part_test_coder"}


def make_roster(rows):
    return ROSTER_HEAD + "".join(f"| `{name}` | {area} | {is_live} |\n" for name, (area, is_live) in rows.items())


def push_docs_and_own_team(box, roster):
    entries = [{"file": FIRST}, {"generated": "own_team"}, {"file": SECOND}]
    box.push_start_docs({**DOCS, ROSTER_PATH: roster}, dict.fromkeys(("coder", "test_manager", "test_coder"), entries))


@pytest.mark.parametrize("agent_name", ["trial_test_coder", "part_test_coder", "trial_test_manager", "trial_coder_2", "lone_coder"])
def test_an_agent_is_told_its_manager_and_its_team_from_the_roster_on_main(box, start_and_read_prompt, agent_name):
    box.push_to_main({ROSTER_PATH: make_roster(ROSTER | {"other_coder": ("Ivy. Works for trial\\_manager.", "yes")})})
    box.git("switch", "-q", "-c", f"{agent_name}/task", "origin/main")  # the worktree keeps this older roster
    box.commit("own")
    push_docs_and_own_team(box, make_roster(ROSTER))
    prompt = start_and_read_prompt()[1]
    first, text, second = box.read_start_docs(prompt)
    assert [first, second] == list(DOCS.values()) and ROSTER_PATH not in prompt  # the prompt gives this path only if the text is missing
    assert ROSTER_PATH in text
    parts = re.findall(r"\w+", text.replace(ROSTER_PATH, ""))
    named = {part for part in parts if re.fullmatch(r"[a-z]+(_[a-z]+)*_(manager|coder)(_\d+)?", part)}
    has_area_of = {}  # each agent whose area is there, and the last agent named before it
    for place, part in enumerate(parts):
        if part in AREA_WORDS:
            has_area_of[AREA_WORDS[part]] = next(name for name in reversed(parts[:place]) if name in named)
    team = {"lone_manager"} if agent_name == "lone_coder" else TEAM - {agent_name}
    assert named - {agent_name} == team
    called_manager = next(part for part in parts[parts.index("manager") :] if part in named)  # the first agent named after the word itself
    assert called_manager == ("lone_manager" if agent_name == "lone_coder" else "trial_manager")
    assert {name for name in has_area_of if name != agent_name} == team & set(ROSTER)
    assert all(name == last_named for name, last_named in has_area_of.items())
    assert "trial_manager" not in team or ("the trial_page" in text and "trial.md" not in text)


@pytest.mark.parametrize("agent_name", ["trial_test_coder"])
def test_without_a_text_on_its_team_the_agent_gets_its_other_start_docs_and_is_told(box, start_and_read_prompt):
    push_docs_and_own_team(box, make_roster(ROSTER))
    start_and_read_prompt()
    assert len(list(box.start_docs.iterdir())) == 3

    def start_again():
        box.tmux.clear()
        prompt = start_and_read_prompt("--fresh")[1]
        assert box.read_start_docs(prompt) == list(DOCS.values())
        assert sorted(box.start_docs.iterdir()) == sorted(box.start_doc_copies(prompt))
        return prompt

    works_for_no_manager = make_roster(ROSTER | {"trial_test_coder": ("Dates. Works for nn-leader.", "yes")})
    for roster in (None, "# agents_roster\n\nNo table.\n", works_for_no_manager):
        push_docs_and_own_team(box, roster)
        assert ROSTER_PATH in start_again()
    box.push_start_docs(DOCS, {"test_coder": [{"file": FIRST}, {"generated": "own_teem"}, {"file": SECOND}]})
    assert any("own_teem" in line and OWNER in line for line in start_again().splitlines())


@pytest.mark.parametrize(("agent_name", "leave"), [(NAME, crash), (CODER, park_with_room)], ids=["after a crash", "reopened"])
def test_a_session_that_goes_on_gets_no_start_docs_and_its_copies_stay_as_they_are(box, start_and_read_prompt, leave):
    push_docs(box, DOCS)
    start_and_read_prompt()
    before = {file: file.read_text() for file in box.start_docs.iterdir()}
    box.tmux.clear()
    leave(box)
    push_docs(box, {FIRST: "A NEWER TEXT\n"})
    output, text = start_and_read_prompt()
    assert output["resumed"] is True and box.start_doc_copies(text) == [] and not re.search(r"\bstart.docs?\b", text, re.IGNORECASE)
    assert before and {file: file.read_text() for file in box.start_docs.iterdir()} == before


# --- the last messages between the agent and other agents


NOON = datetime(2026, 12, 29, 20, 0, tzinfo=UTC)  # 12:00 in Pacific time
MINUTE = timedelta(minutes=1)
LAST_MESSAGES = "last_agent_messages.md"


def of_time(moment, *records):
    return [{**record, "timestamp": moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")} for record in records]


def is_heard_at_work(text, sender):
    """A message that came while the agent worked: it stands in the queue, and then in the turn."""
    heard = hears(text, sender)
    queued = heard["message"]["content"].split("\n", 1)[1]
    in_turn = {"type": "queued_command", "prompt": queued, "commandMode": "prompt", "origin": heard["origin"], "isMeta": True}
    return [{"type": "queue-operation", "operation": operation, "content": queued} for operation in ("enqueue", "remove")] + [
        {"type": "attachment", "attachment": in_turn}
    ]


def sends(text, to, *, is_sent=True, error=None, **result):
    """A SendMessage and its result: a JSON object, or an error in plain text."""
    call = {"type": "tool_use", "id": f"toolu_{uuid.uuid4().hex}", "name": "SendMessage", "input": {"to": to, "summary": "A summary", "message": text}}
    result = {"success": is_sent, "message": "in that session's inbox" if is_sent else "Failed to send", **result}
    block = {"type": "tool_result", "tool_use_id": call["id"], "content": [{"type": "text", "text": json.dumps(result)}]}
    if error:
        block, result = {**block, "content": error, "is_error": True}, f"Error: {error}"
    return [says([call]), {"type": "user", "message": {"role": "user", "content": [block]}, "toolUseResult": result}]


def starts_a_subagent(agent_id):
    call = {"type": "tool_use", "id": f"toolu_{uuid.uuid4().hex}", "name": "Agent", "input": {"description": "Check links", "prompt": "GONE"}}
    block = {
        "type": "tool_result",
        "tool_use_id": call["id"],
        "content": [{"type": "text", "text": f"Async agent launched successfully.\nagentId: {agent_id}"}],
    }
    result = {"isAsync": True, "status": "async_launched", "agentId": agent_id, "description": "Check links", "prompt": "GONE"}
    return [says([call]), {"type": "user", "message": {"role": "user", "content": [block]}, "toolUseResult": result}]


def write_session(box, session_id, records, note=NOTE):
    """The transcript of a session that ended with a note."""
    if note:
        box.write_note(session_id, note)
    return box.write_transcript(session_id, text="".join(json.dumps(record) + "\n" for record in records))


def origin_of(content):
    """How Claude Code records where a message came from that send_named_agent_message wrote to the socket."""
    sender, body = re.fullmatch(r'<cross-session-message from-name="([^"]+)">\n(.*)\n</cross-session-message>', content, re.DOTALL).groups()
    return {"kind": "peer", "from": "unknown", "name": sender, "body": body}


def starts_a_turn_with(content, moment):
    """The record of a message that send_named_agent_message wrote to the socket of an idle session."""
    text = f"Another Claude session sent a message:\n{content}\n\nThis came from another Claude session, not typed by your user."
    message = {"type": "user", "isMeta": True, "message": {"role": "user", "content": text}, "origin": origin_of(content)}
    return {**message, "promptSource": "system", "turnOrigin": "peer", "sentAtMs": int(moment.timestamp() * 1000)}


def gets_at_work(content):
    """The records of such a message that came during a turn."""
    in_turn = {"type": "queued_command", "prompt": content, "commandMode": "prompt", "origin": origin_of(content), "isMeta": True}
    queue = [{"type": "queue-operation", "operation": operation, "content": content} for operation in ("enqueue", "remove")]
    return [*queue, {"type": "attachment", "attachment": in_turn}]


def send_to_the_agent(box, sender, text, moment):
    """What send_named_agent_message writes to the agent's socket, and the file with the text."""
    content, file = send_with_the_command(box, sender, box.name, text, moment)
    return content, Path(file)


def send_what_is_due(box, moment, *rows):
    """The same for the one message that due_agent_messages_send sends the agent, with these rows in the task table."""
    head = "| ID | Title | Owner | $task_progress | #blocked_by | NN_savings | NN_cost | Next step |\n|" + " --- |" * 8 + "\n"
    sent = []

    def run(command, **options):
        answer = "{}"
        if "read" in command:
            assert without_mark_option(command)
            answer = json.dumps({"text": head + "".join(f"{row}\n" for row in rows)})
        elif "doc_change_list_apply" not in command:
            assert "nn.agent_systems.named_agents.send_named_agent_message" in command and command[command.index("--to") + 1] == box.name
            sent.append(send_to_the_agent(box, "due_agent_messages_send", options["input"], moment))
        return subprocess.CompletedProcess(command, 0, answer, "")

    state_folder = box.start_paths.state_folder
    due_paths = DueAgentMessagesSendPaths(config=box.config, state_folder=box.folder / "due_agent_messages_send", agents_state_folder=state_folder)
    assert run_due_agent_messages_send(due_paths, moment, run=run)["output_state"] == "told"
    [message] = sent
    return message


def hears_what_waited(box, **options):
    """The record of a prompt with which the agent gets the messages that waited for it."""
    added = {"type": "hook_additional_context", "content": [deliver_at_a_prompt(box, box.name, **options)], "hookEvent": "UserPromptSubmit"}
    return {"type": "attachment", "attachment": added}


def read_last_messages(box):
    """Time, FROM or TO, name, whether it says NOT SENT, and text of each message in the file."""
    messages = []
    for line in (box.record.parent / LAST_MESSAGES).read_text().splitlines():
        if head := re.search(r"(\d{4}-\d\d-\d\d \d\d:\d\d P[SD]T)\W+(?:NOT SENT\W+)?(FROM|TO) (.+?)(?:\W+NOT SENT)?\W*$", line):
            messages.append([head[1], head[2], head[3], "NOT SENT" in line, ""])
        elif messages and ".jsonl" not in line:
            messages[-1][-1] += line + "\n"
    return [(*head, text.strip()) for *head, text in messages]


def test_without_a_note_the_dialog_holds_all_that_agents_said_and_no_text_of_the_desktop_app(box, read_dialog):
    at = lambda minutes: NOON + minutes * MINUTE
    box.write_config(agents={name: {"github_account": ACCOUNT} for name in (NAME, "other_manager", "third_manager")})
    said = [  # who, and what, in order of time
        ("MESSAGE FROM other_manager", "WAITED ONE\n\nwith a second paragraph"),
        ("MESSAGE FROM third_manager", "WAITED TWO\n\n".ljust(12_000, "é")),
        ("USER", "TYPED before the two were delivered."),
        ("USER", "TYPED when they were delivered."),
        ("AGENT TO other_manager", "KEPT FOR TWO\n\nwith a second paragraph"),
        ("AGENT TO third_manager", "KEPT FOR TWO\n\nwith a second paragraph"),
        ("MESSAGE FROM third_manager", "AT WORK ONE\n\nwith a second paragraph"),
        ("MESSAGE FROM other_manager", "AT WORK TWO\n\nwith a second paragraph"),
        ("MESSAGE FROM other_manager", "JOINED ONE\n\nwith a second paragraph"),
        ("MESSAGE FROM other_manager", "JOINED TWO\n\nwith a second paragraph"),
        ("AGENT", "WROTE the end."),
    ]
    waited_one, waited_two, typed_before, typed_then, sent, _, work_one, work_two, *joined, wrote = (text for _, text in said)
    keep(box, "other_manager", NAME, waited_one, at(1))
    keep(box, "user_decision_check", NAME, "GONE, from a program", at(1))
    keep(box, "third_manager", NAME, waited_two, at(2))
    waited = hears_what_waited(box)
    assert waited_one in str(waited["attachment"]["content"][0]) and waited_two not in waited["attachment"]["content"][0]
    keep(box, NAME, "other_manager,third_manager", sent, at(5))
    at_work = [(work_one, "third_manager"), (work_two, "other_manager")]
    copies = [{"type": "text", "text": f"<system-reminder>\n{hears(*each)['message']['content']}\n</system-reminder>"} for each in at_work]
    result = {"type": "tool_result", "tool_use_id": "toolu_1", "content": "It ran."}
    records = [
        *of_time(at(0), types("Go.")),
        *of_time(at(3), types(typed_before)),
        *of_time(at(4), types(typed_then), waited, works("I begin.")),
        *of_time(at(6), *is_heard_at_work(*at_work[0]), *is_heard_at_work(*at_work[1])),
        {"type": "api-request-blob", "hash": "f0", "message": {"role": "user", "content": [result, *copies]}},  # what Claude Code sent to the model
        *of_time(at(7), *(is_never_read(hears(text, "other_manager")["message"]["content"].split("\n", 1)[1]) for text in joined)),  # but then it is
        *of_time(at(7), hears_joined(joined, "other_manager")),
        *of_time(at(7), is_never_read("GONE, queued first"), desktop_app_puts_in("GONE, queued first"), desktop_app_puts_in("GONE")),
        *of_time(at(7), is_never_read("GONE two\nGONE three"), desktop_app_puts_in("GONE one\nGONE two\nGONE three\nGONE four")),
        *of_time(at(8), writes(wrote)),
    ]

    def assert_holds(expected, *, whatever_it_sent=False):
        dialog = read_dialog(*records)
        lines = [line for line in dialog.splitlines() if line]
        writers = [re.search(r"\b(USER|MESSAGE FROM \w+|AGENT( TO \w+)?)\b", above) for above in lines]
        starts = {text.splitlines()[0] for _, text in said}
        found = [(writer and writer[0], line) for writer, line in zip(writers, lines[1:], strict=False) if line in starts]
        if whatever_it_sent:
            found = [(writer, line) for writer, line in found if "AGENT TO" not in writer]
        wanted = [(writer, text.splitlines()[0]) for writer, text in expected]
        assert [line for _, line in found] == [line for _, line in wanted], dialog[:3_000]
        assert set(found) == set(wanted)  # which of two recipients of one message comes first isn't promised
        assert all(dialog.count(text) == [each for _, each in expected].count(text) for _, text in expected) and "GONE" not in dialog

    assert_holds(said)
    box.write_note(OLD_ID, NOTE)
    with_a_note = read_dialog(*records)
    assert typed_before in with_a_note and not re.search("WAITED|KEPT FOR TWO|AT WORK|JOINED|GONE", with_a_note)
    box.note_file(OLD_ID).unlink()
    (box.start_paths.state_folder / "waiting_messages_log.jsonl").unlink()
    assert_holds([each for each in said if "AGENT TO" not in each[0]], whatever_it_sent=True)


def shows(moment):
    return f"{moment.astimezone(ZoneInfo('America/Los_Angeles')):%Y-%m-%d %H:%M %Z}"


def test_the_last_messages_with_other_agents_are_listed_with_time_name_and_text(box, start_and_read_prompt):
    """Whatever begins with GONE may not be there."""
    at = lambda minutes: NOON + minutes * MINUTE
    box.write_config(agents={name: {"github_account": ACCOUNT} for name in (NAME, "other_manager", "third_manager")})
    of_program, file = send_what_is_due(box, at(0), f"| a-row | GONE | {NAME} | $agent_task_proposed | 2026-12-28 | | | GONE |")
    about_rows = file.read_text()
    assert "a-row" in about_rows
    waited_a_day = "WAITED A DAY\n\nwith a second paragraph\n".ljust(900, "é")
    keep(box, "other_manager", NAME, waited_a_day, at(4 - 25 * 60))
    keep(box, "user_decision_check", NAME, "GONE", at(4 - 90))
    keep(box, "third_manager", NAME, "WAITED AN HOUR", at(4 - 60))
    after_a_day, file = send_what_is_due(box, at(4))
    assert "user_decision_check" in file.read_text() and waited_a_day.rstrip() in after_a_day
    keep(box, "other_manager", NAME, "WAITED ONE", at(2))
    keep(box, "third_manager", NAME, "WAITED TWO\n\nwith a second paragraph", at(3))
    keep(box, "due_agent_messages_send", NAME, about_rows, at(4))
    waited = hears_what_waited(box, a_park_waits=True)
    keep(box, "other_manager", NAME, "GONE, it still waits", at(16))
    keep(box, NAME, "other_manager", "KEPT AND DELIVERED", at(14))
    assert "KEPT AND DELIVERED" in deliver_at_a_prompt(box, "other_manager")
    keep(box, NAME, "other_manager,third_manager", "STILL WAITS", at(15))
    keep(box, NAME, "third_manager", "GONE, before the session", at(-1))
    keep(box, NAME, "third_manager", "GONE, after the session", at(31))
    keep(box, "other_manager", "third_manager", "GONE, between two others", at(16))
    whole, _ = send_to_the_agent(box, "other_manager", "A WHOLE TEXT\n\nwith a second paragraph", at(10))
    long_text = "A LONG TEXT ".ljust(9_001, "ø")
    long, file_of_long = send_to_the_agent(box, "third_manager", long_text, at(10))
    without_file, file = send_to_the_agent(box, "third_manager", "GONE".ljust(9_001), at(11))
    file.unlink()
    long_of_program, _ = send_to_the_agent(box, "user_dialog_idea_check", "GONE".ljust(9_001, "ø"), at(12))

    a_subagent = "a8b4186155596a805"
    transcript = write_session(
        box,
        OLD_ID,
        [
            *of_time(at(0), types("GONE, the user typed it")),
            *of_time(at(4), starts_a_turn_with(after_a_day, at(4))),
            *of_time(at(5), *is_heard_at_work("CAME AT WORK", "third_manager")),
            *of_time(at(6), *sends("SENT", "other_manager")),
            *of_time(at(7), *sends("FAILED", "third_manager", is_sent=False)),
            *of_time(at(7), *sends("REFUSED", "other_manager", error="Message not sent. other_manager can't be reached.")),
            *of_time(at(7), *sends("TO AN ADDRESS", "uds:/tmp/3.sock")),
            *of_time(at(8), {**hears("STARTED A TURN", "other_manager"), "sentAtMs": int(at(1).timestamp() * 1000)}),
            *of_time(at(9), hears("FROM AN ADDRESS", None, "uds:/tmp/2.sock")),
            *of_time(at(9), hears("FROM A SESSION WITH A TITLE", "Compare the two drafts", "bridge:session_01AbCdEfGhJkLmNpQrStUvWx")),
            *of_time(at(10), starts_a_turn_with(whole, at(10)), *gets_at_work(long)),
            *of_time(at(11), starts_a_turn_with(without_file, at(11))),
            *of_time(at(12), starts_a_turn_with(of_program, at(12)), *gets_at_work(long_of_program)),
            *of_time(at(13), waited),
            *of_time(at(16), *starts_a_subagent(a_subagent)),
            *of_time(at(17), *sends("GONE", a_subagent, resumedAgentId=a_subagent, pin={"id": a_subagent, "name": a_subagent, "ref": "d8e8e3"})),
            *of_time(at(18), A_REPORT),
            *of_time(at(19), *({**record, "isSidechain": True} for record in sends("GONE", "other_manager"))),
            *of_time(at(29), is_never_read(of_agent("GONE"))),
            *of_time(at(30), writes("Done.")),
        ],
    )
    start_and_read_prompt("--previous_transcript", str(transcript))
    listed = read_last_messages(box)
    assert [message[0] for message in listed] == sorted(message[0] for message in listed)
    (*head, text), *others = listed
    assert head == [shows(at(4 - 25 * 60)), "FROM", "other_manager", False]
    assert text.startswith(waited_a_day[:800]) and text.count("é") == waited_a_day[:800].count("é")
    assert "CUT" in text
    [long_one] = [message for message in others if "A LONG TEXT" in message[-1]]
    others.remove(long_one)
    assert long_one[:-1] == (shows(at(10)), "FROM", "third_manager", False)
    assert long_one[-1].startswith(long_text[:800]) and long_one[-1].count("ø") == long_text[:800].count("ø") and str(file_of_long) in long_one[-1]
    assert sorted(others) == sorted(
        [
            (shows(at(4 - 60)), "FROM", "third_manager", False, "WAITED AN HOUR"),
            (shows(at(1)), "FROM", "other_manager", False, "STARTED A TURN"),
            (shows(at(2)), "FROM", "other_manager", False, "WAITED ONE"),
            (shows(at(3)), "FROM", "third_manager", False, "WAITED TWO\n\nwith a second paragraph"),
            (shows(at(5)), "FROM", "third_manager", False, "CAME AT WORK"),
            (shows(at(6)), "TO", "other_manager", False, "SENT"),
            (shows(at(7)), "TO", "third_manager", True, "FAILED"),
            (shows(at(7)), "TO", "other_manager", True, "REFUSED"),
            (shows(at(7)), "TO", "uds:/tmp/3.sock", False, "TO AN ADDRESS"),
            (shows(at(9)), "FROM", "uds:/tmp/2.sock", False, "FROM AN ADDRESS"),
            (shows(at(9)), "FROM", "Compare the two drafts", False, "FROM A SESSION WITH A TITLE"),
            (shows(at(10)), "FROM", "other_manager", False, "A WHOLE TEXT\n\nwith a second paragraph"),
            (shows(at(11)), "FROM", "third_manager", False, origin_of(without_file)["body"]),
            (shows(at(14)), "TO", "other_manager", False, "KEPT AND DELIVERED"),
            (shows(at(15)), "TO", "other_manager", False, "STILL WAITS"),
            (shows(at(15)), "TO", "third_manager", False, "STILL WAITS"),
        ]
    )
    assert not re.search("GONE|a-row", (box.record.parent / LAST_MESSAGES).read_text())

    box.tmux.clear()
    box.record.unlink()
    only_messages = [
        starts_a_turn_with(of_program, at(12)),
        *gets_at_work(whole),
        *gets_at_work(without_file),
        starts_a_turn_with(long, at(12)),
        writes("Done."),
    ]
    assert_the_file_holds_only_the_users_talk(box, start_and_read_prompt, of_time(at(12), *only_messages))  # the user typed nothing, so there is no file


@pytest.mark.parametrize("agent_name", ["agent_systems_manager"])
def test_messages_passed_on_for_an_agent_that_left_the_config_are_listed_with_that_agents_name(box, start_and_read_prompt):
    """Otherwise agent_systems_manager would take a request to another agent for its own."""
    a_day_ago = NOON - 25 * 60 * MINUTE
    agents = {name: {"github_account": ACCOUNT} for name in (box.name, "other_manager", "third_manager")}
    box.write_config(agents={**agents, "renamed_manager": {"github_account": ACCOUNT}})
    keep(box, "other_manager", "renamed_manager", "PLEASE REVIEW IT", a_day_ago)
    keep(box, "third_manager", "renamed_manager", "IT IS MERGED", a_day_ago + MINUTE)
    box.write_config(agents=agents)
    message, _ = send_what_is_due(box, NOON)
    keep(box, "other_manager", box.name, "FOR YOU", NOON + MINUTE)
    records = [
        *of_time(NOON, starts_a_turn_with(message, NOON)),
        *of_time(NOON + 2 * MINUTE, hears_what_waited(box), writes("Done.")),
    ]
    start_and_read_prompt("--previous_transcript", str(write_session(box, OLD_ID, records)))
    expected = [
        (a_day_ago, "other_manager", "PLEASE REVIEW IT", True),
        (a_day_ago + MINUTE, "third_manager", "IT IS MERGED", True),
        (NOON + MINUTE, "other_manager", "FOR YOU", False),
    ]
    for listed, (moment, sender, text, is_passed_on) in zip(read_last_messages(box), expected, strict=True):
        assert listed[:2] == (shows(moment), "FROM") and listed[2].startswith(sender) and text in listed[-1]
        assert ("renamed_manager" in str(listed)) is is_passed_on


def write_message_sessions(box, sessions, unlisted=()):
    """Sessions with a note and these messages, {ID: {time: text}}, and the session list, oldest first.

    A record can stand in place of a text. With None as a text, the transcript is missing."""
    lines, count = [], 0
    for session_id, messages in sessions.items():
        records = []
        for moment, text in messages.items():
            count += 1
            message = [text] if isinstance(text, dict) else [hears(text, "other_manager")] if count % 2 else sends(text, "other_manager")
            records += of_time(moment, *message)
        if None not in messages.values():
            write_session(box, session_id, records)
        if session_id not in unlisted:
            start, end = ((moment + minutes * MINUTE).isoformat() for moment, minutes in ((min(messages), -1), (max(messages), 1)))
            lines.append({"event": "start", "at": start, "session_id": session_id, "resumed": False, "previous_session_id": None})
            lines.append({"event": "end", "at": end, "session_id": session_id, "reason": "parked"})
    box.write_state(box.session_list_file, "".join(json.dumps(line) + "\n" for line in lines))


def test_the_newest_40_messages_of_the_last_24_hours_are_listed_and_long_ones_are_cut(box, start_and_read_prompt):
    lengths = {23: 300, 24: 301, 25: 801, 26: 800}  # the newest 20 are 25 to 44
    texts = [f"m{number:02} ".ljust(lengths.get(number, 10), "é") for number in range(45)]
    times = [NOON + number * 10 * MINUTE for number in range(45)]
    parts = {A: slice(0, 10), B: slice(10, 30), C: slice(30, 45)}
    write_message_sessions(box, {session_id: dict(zip(times[part], texts[part])) for session_id, part in parts.items()})
    start_and_read_prompt()
    listed = read_last_messages(box)
    assert [message[0] for message in listed] == [shows(moment) for moment in times[5:]]
    for number, (*_, text) in enumerate(listed, start=5):
        kept = texts[number][: 800 if number >= 25 else 300]
        assert text.startswith(kept) and text.count("é") == kept.count("é") and ("CUT" in text) is (kept != texts[number])
        assert "/" not in text and (kept != texts[number] or text == kept)  # no path, because the whole text is in the transcript
    places = re.findall(r"([abc]{8})-2222-4333-8444-555555555555\.jsonl|\b(m\d\d) ", (box.record.parent / LAST_MESSAGES).read_text())
    numbers = {session_id[:8]: [f"m{number:02}" for number in range(45)[part] if number >= 5] for session_id, part in parts.items()}
    assert [session or number for session, number in places] == [each for session, own in numbers.items() for each in (session, *own)]

    def list_after(sessions, *options, **more):
        """The texts in the file, after these sessions."""
        write_message_sessions(box, sessions, **more)
        box.record.unlink(missing_ok=True)  # of the session that the last start began
        box.tmux.clear()
        start_and_read_prompt(*options)
        return [text for *_, text in read_last_messages(box)]

    before = lambda hours: NOON - hours * 60 * MINUTE
    older, missing, last = {before(25): "25 HOURS", before(23): "23 HOURS"}, {before(22): None}, {NOON: "NEWEST"}
    box.write_transcript(B).unlink()
    assert list_after({A: older, B: missing, C: last}) == ["23 HOURS", "NEWEST"]
    assert list_after({C: {before(30): "FIRST", **last}}) == ["FIRST", "NEWEST"]
    received = "R ".ljust(9500, "é")  # too long for the hook, which gives only its first line and its path
    keep(box, "other_manager", NAME, "LONG ".ljust(8500, "é"), before(2.1))
    keep(box, "other_manager", NAME, "KEPT EARLY", before(2))
    keep(box, "other_manager", NAME, received, before(1.9))  # still waits after the next prompt, which has no room left even for its path
    sessions = {A: {before(3): "OF A", before(1): "LAST OF A"}, C: {before(0.5): hears_what_waited(box), **last}}
    assert [text.split(" é")[0] for text in list_after(sessions)] == ["OF A", "LAST OF A", "LONG", "KEPT EARLY", "NEWEST"]  # by time only within a session
    names_c = ["--previous_transcript", str(box.write_transcript(C))]
    assert list_after({A: older, C: last, D: {before(-1): "LATER"}}, *names_c, unlisted=[C]) == ["23 HOURS", "NEWEST"]
    write_message_sessions(box, {A: older, C: last})
    box.session_list_file.unlink()
    box.tmux.clear()
    start_and_read_prompt(*names_c)
    assert [text for *_, text in read_last_messages(box)] == ["NEWEST"]

    box.write_config(agents={name: {"github_account": ACCOUNT} for name in (NAME, "other_manager")})
    sent, in_a_file, in_transcript = (f"{start} ".ljust(length, "é") for start, length in (("S", 900), ("F", 9_001), ("T", 900)))
    keep(box, NAME, "other_manager", sent, before(1.5))
    deliver_at_a_prompt(box, "other_manager")
    message, _ = send_to_the_agent(box, "other_manager", in_a_file, before(1))
    with_a_path = {before(1.7): hears_what_waited(box), before(1): starts_a_turn_with(message, before(1))}
    *cut, last_text = list_after({C: {**with_a_path, NOON: in_transcript}})
    assert last_text.startswith(in_transcript[:800]) and "CUT" in last_text and "/" not in last_text
    assert all(text.startswith(whole[:800]) for text, whole in zip(cut[1:], (sent, in_a_file), strict=True))
    paths = [re.search(r"CUT\b.*?(/\S+\.\w+)", text, re.DOTALL)[1] for text in cut]
    assert [Path(path).read_text().removesuffix("\n") for path in paths] == [received, sent, in_a_file]


@pytest.mark.parametrize("case", ["a message", "no message", "the file can't be made", "no transcript", "no note"])
def test_the_prompt_names_the_file_with_the_last_messages_only_if_it_was_made(opened, start, start_and_read_prompt, case):
    file = opened.record.parent / LAST_MESSAGES
    with_a_message = of_time(NOON, hears("A MESSAGE", "other_manager"), writes("Done."))
    options = ["--previous_transcript", str(write_session(opened, OLD_ID, with_a_message))]
    opened.write_state(file, "FROM AN EARLIER START")
    if case == "the file can't be made":
        file.unlink()
        (file / "a folder in its place").mkdir(parents=True)
    if case == "no message":
        write_session(opened, OLD_ID, of_time(NOON, types("Go."), writes("Done.")))
    if case == "no transcript":  # although the session before it has a message
        write_message_sessions(opened, {A: {NOON - 60 * MINUTE: "OF A"}, OLD_ID: {NOON: None}})
        Path(options[1]).unlink()
    if case == "no note":
        opened.note_file(OLD_ID).unlink()
    before = opened.files_and_contents()
    code, output, _ = start(FIRST_PROMPT_ONLY, "--dry-run", *options)
    assert code == 0 and opened.files_and_contents() == before
    assert (LAST_MESSAGES in json.dumps(output["planned_actions"])) is (case == "a message") or case == "the file can't be made"

    for is_real_start in (False, True):
        if is_real_start:
            text = start_and_read_prompt(*options)[1]
        else:
            assert start(FIRST_PROMPT_ONLY, *options)[0] == 0
            text = opened.first_prompt.read_text()
        if case == "a message":
            assert f"@{file}" in text.splitlines() and [message[-1] for message in read_last_messages(opened)] == ["A MESSAGE"]
            about = next(paragraph for paragraph in re.split(r"\n\s*\n", text) if f"@{file}" in paragraph.splitlines())
            assert re.search(r"\bread\b", about) and re.search(r"n't\b|\bnot there\b|\bmissing\b", about)
            assert re.search(r"\brecords?\b", about) and re.search(r"\bnot (new )?requests?\b", about)
            file.write_text("FROM AN EARLIER START")
        else:
            assert f"@{file}" not in text.splitlines() and not file.is_file()
            assert case != "no note" or LAST_MESSAGES not in text


# --- a note that is older than the last time its session was opened again


def opens(minute, *, resumed, session_id=OLD_ID):
    """A start line of the session list."""
    at = (NOON + minute * MINUTE).isoformat()
    return {"event": "start", "at": at, "session_id": session_id, "resumed": resumed, "previous_session_id": None}


def parks_at(minute):
    return {"event": "end", "at": (NOON + minute * MINUTE).isoformat(), "session_id": OLD_ID, "reason": "parked"}


# The session is opened at minute 0 and talks with the user, and works from minute 21 to 29.
REOPENED = [opens(0, resumed=False), parks_at(11), opens(20, resumed=True), parks_at(30)]
REOPENED_TWICE = [opens(0, resumed=False), parks_at(3), opens(5, resumed=True), parks_at(11), opens(20, resumed=True), parks_at(30)]
NEVER_REOPENED = [opens(20, resumed=False), parks_at(30)]
ANOTHER_WAS_REOPENED = [opens(0, resumed=False), parks_at(11), opens(20, resumed=True, session_id=NEW_ID)]
NOTES = {  # when the note was written, the session list, the option, whether the user typed something, and whether the note is outdated
    "opened again later, --fresh": (10, REOPENED, "--fresh", True, True),
    "opened again later, --previous_transcript": (10, REOPENED, "--previous_transcript", True, True),
    "opened again later, --first_prompt_only": (10, REOPENED, FIRST_PROMPT_ONLY, True, True),
    "the user typed nothing, --fresh": (10, REOPENED, "--fresh", False, True),
    "written between two openings": (10, REOPENED_TWICE, "--fresh", True, True),
    "changed after the last opening": (25, REOPENED, "--fresh", True, False),
    "another session was opened again": (10, ANOTHER_WAS_REOPENED, "--previous_transcript", True, False),
    "never opened again": (10, NEVER_REOPENED, "--fresh", True, False),
    "no session list": (10, None, "--previous_transcript", True, False),
}


@A_CODER
@pytest.mark.parametrize(("written_at", "session_list", "option", "user_typed", "is_outdated"), NOTES.values(), ids=NOTES)
def test_a_note_from_before_its_session_was_opened_again_is_called_old_and_the_dialog_holds_what_came_later(
    opened, start, read_prompt, written_at, session_list, option, user_typed, is_outdated
):
    """The test's name leaves out the word that the prompt must hold: the temporary folder has that name, and its path is in the prompt."""
    talk = [types("THE USER ASKED"), writes("THE ANSWER")] if user_typed else []
    records = [
        *of_time(NOON + 1 * MINUTE, *talk),
        *of_time(NOON + 21 * MINUTE, hears("A LATER MESSAGE", "other_manager"), works("LATER WORK")),
        *of_time(NOON + 29 * MINUTE, writes("THE LATER END")),
    ]
    opened.transcript.write_text("".join(json.dumps(record) + "\n" for record in records))
    note, moment = opened.write_note(OLD_ID, NOTE), (NOON + written_at * MINUTE).timestamp()
    os.utime(note, (moment, moment))
    opened.write_record(OLD_ID, parked=True)
    last_messages = opened.record.parent / LAST_MESSAGES
    last_messages.write_text("FROM AN EARLIER START")
    if session_list:
        opened.session_list_file.write_text("".join(json.dumps(line) + "\n" for line in session_list))

    code, output, _ = start(option, *([str(opened.transcript)] if option == "--previous_transcript" else []))
    assert code == 0
    text = opened.first_prompt.read_text() if option == FIRST_PROMPT_ONLY else read_prompt(output["tmux_command"])
    dialog = opened.dialog.read_text()
    assert NOTE in text and "THE LATER END" not in text and str(opened.dialog) in text
    assert bool(re.search(r"\boutdated\b", text)) is is_outdated
    assert all((said in dialog) is user_typed for said in ("THE USER ASKED", "THE ANSWER"))
    if is_outdated:
        assert all(said in dialog for said in ("A LATER MESSAGE", "LATER WORK", "THE LATER END"))
        assert not last_messages.exists() and str(last_messages) not in text
    else:
        assert "LATER WORK" not in dialog and "A LATER MESSAGE" in last_messages.read_text()


# --- a previous session in which the agent never answered

SESSIONS_BEFORE_A_SILENT_ONE = {  # the sessions, oldest first, whose note or last text the prompt holds, and which transcripts it names
    "one silent session after a note": ({A: "note", B: "silent"}, "THE NOTE OF aaaaaaaa", [A]),
    "one without a transcript after a note": ({A: "note", B: "no transcript"}, "THE NOTE OF aaaaaaaa", [A]),
    "two silent sessions after a note": ({A: "note", B: "silent", C: "silent"}, "THE NOTE OF aaaaaaaa", [A, B]),
    "a session that answered but left no note is newer": ({A: "note", B: "answer", C: "silent"}, "THE LAST TEXT OF bbbbbbbb", [B]),
    "nothing before it": ({A: "silent"}, None, []),
}


@pytest.mark.parametrize(("sessions", "held", "named"), SESSIONS_BEFORE_A_SILENT_ONE.values(), ids=SESSIONS_BEFORE_A_SILENT_ONE)
def test_a_session_that_never_answered_does_not_hide_the_note_of_an_earlier_one(box, start_and_read_prompt, sessions, held, named):
    lines, transcripts = [], {}
    for number, (session_id, left) in enumerate(sessions.items()):
        lines.append(opens(10 * number, resumed=False, session_id=session_id))
        if left in ("note", "answer"):
            note = f"THE NOTE OF {session_id[:8]}" if left == "note" else None
            transcripts[session_id] = write_noted_transcript(box, session_id, note=note, last_text=f"THE LAST TEXT OF {session_id[:8]}")
            lines.append({**parks_at(10 * number + 5), "session_id": session_id})
        elif left == "silent":
            records = [types(f"THE WORDS TO {session_id[:8]}"), api_error()]
            transcripts[session_id] = box.write_transcript(session_id, text="".join(json.dumps(record) + "\n" for record in records))
    box.write_state(box.session_list_file, "".join(json.dumps(line) + "\n" for line in lines))

    _, text = start_and_read_prompt("--fresh")
    assert set(re.findall(r"THE (?:NOTE|LAST TEXT) OF \w{8}", text)) == ({held} if held else set())
    assert all(str(transcripts[session_id]) in text for session_id in named)
    previous = list(sessions)[-1]
    if sessions[previous] == "silent":  # the dialog is still that of the previous session
        assert str(box.dialog) in text and re.findall(r"THE WORDS TO \w{8}", box.dialog.read_text()) == [f"THE WORDS TO {previous[:8]}"]


# --- the trials whose share of the sessions is in the config


def test_the_start_line_says_which_trials_the_session_is_in_and_a_bad_percentage_is_only_a_warning(opened, start):
    percentages = {"at_none": 0, "at_all": 100, "at_half": 50, "with_a_text": "25"}

    def start_with(trial_percentages, *options):
        """The session's ID, the trials in its start line, and the warnings about trials."""
        opened.write_config(trial_percentages=trial_percentages)  # None leaves the key out
        opened.tmux.clear()
        code, output, _ = start(*options)
        assert code == 0
        line = opened.session_list()[-1] if not options else {}
        assert line.get("session_id") == (None if options else output["session_id"])
        return output, line.get("trials", "no key"), [text for text in output["warnings"] if "with_a_text" in text or "trial_percentages" in text]

    for options in (["--dry-run"], [FIRST_PROMPT_ONLY]):
        assert any("with_a_text" in warning for warning in start_with(percentages, *options)[2])
    output, trials, warnings = start_with(percentages)
    session_id = output["session_id"]
    assert output["resumed"] is False and any("with_a_text" in warning for warning in warnings)
    at_half = {"percentage": 50, "is_in": find_trial_number("at_half", session_id) < 50}
    assert trials == {"at_none": {"percentage": 0, "is_in": False}, "at_all": {"percentage": 100, "is_in": True}, "at_half": at_half}

    write_noted_transcript(opened, session_id)
    output, trials, warnings = start_with(percentages | {"at_half": 100})
    assert (output["resumed"], output["session_id"]) == (True, session_id) and any("with_a_text" in warning for warning in warnings)
    assert trials["at_half"] == {"percentage": 100, "is_in": True} and set(trials) == {"at_none", "at_all", "at_half"}

    _, trials, warnings = start_with(["at_all"])
    assert trials == "no key" and warnings
    assert start_with(None)[1:] == ("no key", [])
