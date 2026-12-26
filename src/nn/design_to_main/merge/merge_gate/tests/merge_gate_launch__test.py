from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from nn.design_to_main.merge.merge_gate import merge_gate_launch as launch

SETUP_TOKEN = Path(".config/nn-merge-gate/claude-oauth-token")
SIGN_IN = Path(".claude/.credentials.json")
CODEX_TOKEN = Path(".config/nn-codex/github-token")
# For each review by another AI: the module that runs it, then its GitHub token and its sign-in, in the gate's home.
REVIEW_LOGINS = {
    "codex-review": ("nn.design_to_main.code_review.pull_request_codex_review", (CODEX_TOKEN, Path(".codex/auth.json"))),
    "agy-review": (
        "nn.design_to_main.code_review.pull_request_agy_review",
        (Path(".config/nn-agy/github-token"), Path(".gemini/antigravity-cli/antigravity-oauth-token")),
    ),
}


class FakeRunner:
    """Records each command; fails the first one that contains fail_on."""

    def __init__(self, fail_on: str | None = None, tool_exit: int = 0, workflows: str = ".github/workflows/ci.yml\n") -> None:
        self.calls: list[tuple[list[str], dict]] = []
        self.fail_on = fail_on
        self.tool_exit = tool_exit
        self.workflows = workflows

    def __call__(self, cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
        self.calls.append((cmd, kwargs))
        if self.fail_on and self.fail_on in cmd:
            return subprocess.CompletedProcess(cmd, 128, "", "fatal: boom\n")
        if "-m" in cmd:
            return subprocess.CompletedProcess(cmd, self.tool_exit)
        if "ls-tree" in cmd:
            return subprocess.CompletedProcess(cmd, 0, self.workflows, "")
        return subprocess.CompletedProcess(cmd, 0, "", "")


def run(tmp_path: Path, argv: list[str], runner: FakeRunner, user: str = "nn-merge-gate", claude_login: bool = True) -> int:
    (tmp_path / "NN").mkdir(exist_ok=True)
    if claude_login:
        token = tmp_path / SETUP_TOKEN
        token.parent.mkdir(parents=True, exist_ok=True)
        token.write_text("oauth-token-of-the-gate\n")
    return launch.run_merge_gate_launch(argv, runner=runner, user=user, home=tmp_path)


def find_tool_call(runner: FakeRunner) -> tuple[list[str], dict]:
    return next(call for call in runner.calls if "-m" in call[0])


def test_review_runs_main_review_tool_in_fresh_worktree_without_scratchpad_entry(tmp_path):
    runner = FakeRunner()
    assert run(tmp_path, ["review", "12"], runner) == 0
    cmd, kwargs = find_tool_call(runner)
    worktree = kwargs["cwd"]
    assert worktree.parent == tmp_path / "runs"
    assert cmd[cmd.index("-m") + 1 :] == [
        "nn.design_to_main.code_review.pull_request_mini_agent_review",
        "12",
        "--repo",
        "nedsnodes/NN",
        "--repo-dir",
        str(worktree),
        "--no-scratchpad-entry",
    ]
    assert cmd[:6] == ["uv", "run", "--frozen", "--project", str(worktree), "python"] and "-P" in cmd
    git_steps = [c for c, _ in runner.calls if c[0] == "git"]
    assert ["git", "-C", str(tmp_path / "NN"), "fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main"] in git_steps
    assert ["git", "-C", str(tmp_path / "NN"), "worktree", "add", "--quiet", "--detach", str(worktree), "origin/main"] in git_steps
    assert git_steps[-1] == ["git", "-C", str(tmp_path / "NN"), "worktree", "remove", "--force", str(worktree)]


def test_review_of_nn_gdocs_fetches_into_its_own_clone(tmp_path):
    runner = FakeRunner()
    run(tmp_path, ["review", "3", "--repo", "nedsnodes/nn-gdocs"], runner)
    cmd, _ = find_tool_call(runner)
    assert cmd[cmd.index("--repo-dir") + 1] == str(tmp_path / "nn-gdocs")


def test_review_replay_passes_the_commit_and_effort_to_the_review_tool(tmp_path):
    runner = FakeRunner()
    assert run(tmp_path, ["review-replay", "118", "--head", "a" * 40, "--effort", "high", "--empty-home", "--capture-requests"], runner) == 0
    cmd, _ = find_tool_call(runner)
    assert cmd[cmd.index("--no-scratchpad-entry") :] == [
        "--no-scratchpad-entry",
        f"--replay-head={'a' * 40}",
        "--effort=high",
        "--empty-home",
        "--capture-requests",
    ]


def test_merge_runs_merge_tool_as_nn_merge_and_passes_exit_code(tmp_path):
    runner = FakeRunner(tool_exit=1)
    assert run(tmp_path, ["merge", "7"], runner) == 1
    cmd, kwargs = find_tool_call(runner)
    assert cmd[cmd.index("-m") + 1 :] == ["nn.design_to_main.merge.pull_request_merge", "nedsnodes/NN", "7", "--app", "nn-merge"]
    assert kwargs["timeout"] == 2700


def test_environment_is_clean(tmp_path, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "caller-token")
    runner = FakeRunner()
    run(tmp_path, ["validate-app-keys", "nn-review1"], runner)
    cmd, kwargs = find_tool_call(runner)
    assert cmd[-2:] == ["nn.design_to_main.merge.merge_gate.merge_gate_app_keys_validate", "nn-review1"]
    assert set(kwargs["env"]) == {"HOME", "USER", "LOGNAME", "PATH", "LANG", "GIT_TERMINAL_PROMPT"}
    assert kwargs["env"]["HOME"] == str(tmp_path)


@pytest.mark.parametrize(
    ("subcommand", "gets_login"),
    [
        ("review", True),
        ("review-replay", True),
        ("merge", False),
        ("codex-review", False),
        ("agy-review", False),
        ("validate-app-keys", False),
        ("store-agy-token", False),
    ],
)
def test_only_review_gets_the_gates_claude_login(tmp_path, subcommand, gets_login):
    give_the_gate_review_logins(tmp_path)
    runner = FakeRunner()
    run(tmp_path, ARGV[subcommand], runner)
    env = find_tool_call(runner)[1]["env"]
    assert (env.get("CLAUDE_CODE_OAUTH_TOKEN") == "oauth-token-of-the-gate") is gets_login


def test_review_needs_the_gates_claude_login_but_merge_does_not(tmp_path, capsys):
    runner = FakeRunner()
    assert run(tmp_path, ["review", "5"], runner, claude_login=False) == 2
    assert runner.calls == []
    assert "the gate has no claude login" in json.loads(capsys.readouterr().out)["reasons"][0]
    runner = FakeRunner()
    assert run(tmp_path, ["merge", "5"], runner, claude_login=False) == 0
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in find_tool_call(runner)[1]["env"]


def sign_the_gate_in(home: Path, mode: int = 0o600) -> Path:
    sign_in = home / SIGN_IN
    sign_in.parent.mkdir(mode=0o755, exist_ok=True)
    sign_in.write_text("{half-written")
    sign_in.chmod(mode)
    return sign_in


REPLAY_ARGV = ["review-replay", "5", "--head", "a" * 40]


@pytest.mark.parametrize("argv", [["review", "5"], REPLAY_ARGV])
@pytest.mark.parametrize("has_token", [True, False])
def test_a_normal_sign_in_is_left_to_claude_and_the_setup_token_stays_out(tmp_path, capsys, argv, has_token):
    """claude prefers CLAUDE_CODE_OAUTH_TOKEN, and refreshes the sign-in in the gate's real home, unread by the launcher."""
    sign_in = sign_the_gate_in(tmp_path)
    runner = FakeRunner()
    assert run(tmp_path, argv, runner, claude_login=has_token) == 0
    env = find_tool_call(runner)[1]["env"]
    assert set(env) == {"HOME", "USER", "LOGNAME", "PATH", "LANG", "GIT_TERMINAL_PROMPT"}
    assert env["HOME"] == str(tmp_path)
    assert sign_in.read_text() == "{half-written"
    assert "merge_gate_launch: claude login: normal sign-in" in capsys.readouterr().err


def test_without_a_sign_in_review_says_it_uses_the_setup_token(tmp_path, capsys):
    assert run(tmp_path, ["review", "5"], FakeRunner()) == 0
    assert "merge_gate_launch: claude login: setup-token" in capsys.readouterr().err


def test_empty_home_replay_uses_the_setup_token_even_with_a_sign_in(tmp_path, capsys):
    sign_the_gate_in(tmp_path)
    runner = FakeRunner()
    assert run(tmp_path, [*REPLAY_ARGV, "--empty-home"], runner, claude_login=False) == 2
    assert runner.calls == []
    assert "no claude login this run can use" in json.loads(capsys.readouterr().out)["reasons"][0]
    assert run(tmp_path, [*REPLAY_ARGV, "--empty-home"], runner) == 0
    assert find_tool_call(runner)[1]["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == "oauth-token-of-the-gate"
    assert "claude login: setup-token" in capsys.readouterr().err


def break_sign_in_mode(sign_in: Path) -> None:
    sign_in.chmod(0o640)


def break_sign_in_folder(sign_in: Path) -> None:
    sign_in.parent.chmod(0o775)


def break_sign_in_link(sign_in: Path) -> None:
    sign_in.rename(sign_in.with_name("elsewhere.json"))
    sign_in.symlink_to("elsewhere.json")


@pytest.mark.parametrize("break_sign_in", [break_sign_in_mode, break_sign_in_folder, break_sign_in_link])
def test_a_sign_in_others_could_reach_stops_review_but_not_merge(tmp_path, capsys, break_sign_in):
    break_sign_in(sign_the_gate_in(tmp_path))
    runner = FakeRunner()
    assert run(tmp_path, ["review", "5"], runner) == 2
    assert runner.calls == []
    assert "others could read or change the gate's claude sign-in" in json.loads(capsys.readouterr().out)["reasons"][0]
    assert run(tmp_path, ["merge", "5"], runner) == 0


def test_a_sign_in_owned_by_someone_else_stops_review(tmp_path, capsys, monkeypatch):
    sign_the_gate_in(tmp_path)
    monkeypatch.setattr(launch.os, "geteuid", lambda: 999_999)
    assert run(tmp_path, ["review", "5"], FakeRunner()) == 2
    assert "others could read or change" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_unexpected_error_prints_json_and_exits_2(tmp_path, capsys):
    def runner(cmd, **kwargs):
        if "-m" in cmd:
            raise ValueError("surprise")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    (tmp_path / "NN").mkdir()
    assert launch.run_merge_gate_launch(["merge", "5"], runner=runner, user="nn-merge-gate", home=tmp_path) == 2
    assert "unexpected ValueError: surprise" in json.loads(capsys.readouterr().out)["reasons"][0]


@pytest.mark.parametrize(
    "argv",
    [
        ["merge", "abc"],
        ["merge", "5", "--repo", "evil/NN"],
        ["merge", "5", "--app", "nn-review1"],
        ["merge", "5", "--repo", "nedsnodes/nn-gdocs", "--no-checks-required"],
        ["review", "5", "--repo-dir", "/tmp"],
        ["review", "5", "--rep", "nedsnodes/NN"],
        ["review", "5", "--effort", "low"],
        ["review", "5", "--empty-home"],
        ["review", "5", "--capture-requests"],
        ["review-replay", "5"],
        ["review-replay", "5", "--head", "a", "--effort", "--bare"],
        ["validate-app-keys", "nn-tools"],
        ["shell"],
        [],
    ],
)
def test_refuses_anything_outside_the_allowed_commands(tmp_path, capsys, argv):
    runner = FakeRunner()
    with pytest.raises(SystemExit) as exit_info:
        run(tmp_path, argv, runner)
    assert exit_info.value.code == 2
    assert runner.calls == []
    captured = capsys.readouterr()
    assert captured.out == "" and "usage: sudo -n -u nn-merge-gate" in captured.err and "merge_gate_launch: error:" in captured.err


def test_refuses_non_positive_pr_number(tmp_path, capsys):
    runner = FakeRunner()
    assert run(tmp_path, ["merge", "0"], runner) == 2
    assert not any("-m" in c for c, _ in runner.calls)
    assert "not a positive number" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_refuses_other_users(tmp_path, capsys):
    runner = FakeRunner()
    assert run(tmp_path, ["merge", "5"], runner, user="nedlern") == 2
    assert runner.calls == []
    assert "sudo -n -u nn-merge-gate" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_failed_fetch_runs_no_tool_and_reports(tmp_path, capsys):
    runner = FakeRunner(fail_on="fetch")
    assert run(tmp_path, ["merge", "5"], runner) == 2
    assert not any("-m" in c for c, _ in runner.calls)
    assert "couldn't fetch NN's main (exit 128: fatal: boom)" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_tool_timeout_reports_and_removes_worktree(tmp_path, capsys):
    def runner(cmd, **kwargs):
        calls.append(cmd)
        if "-m" in cmd:
            raise subprocess.TimeoutExpired(cmd, 1)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    calls: list[list[str]] = []
    (tmp_path / "NN").mkdir()
    assert launch.run_merge_gate_launch(["merge", "5"], runner=runner, user="nn-merge-gate", home=tmp_path) == 2
    assert "merge failed to finish: TimeoutExpired" in json.loads(capsys.readouterr().out)["reasons"][0]
    assert calls[-1][3:5] == ["worktree", "remove"]


def test_launcher_imports_only_the_standard_library():
    source = Path(launch.__file__).read_text(encoding="utf-8")
    assert "from nn" not in source and "import nn" not in source
    assert source.startswith("#!/usr/bin/python3 -I\n")


def test_dry_run_passes_through_to_both_tools(tmp_path):
    for sub in ("review", "merge"):
        runner = FakeRunner()
        run(tmp_path, [sub, "4", "--dry-run"], runner)
        assert find_tool_call(runner)[0][-1] == "--dry-run"


def test_failed_uv_sync_removes_the_worktree_it_added(tmp_path, capsys):
    runner = FakeRunner(fail_on="sync")
    assert run(tmp_path, ["merge", "5"], runner) == 2
    assert not any("-m" in c for c, _ in runner.calls)
    removes = [c for c, _ in runner.calls if c[3:5] == ["worktree", "remove"]]
    assert len(removes) == 1
    assert "couldn't uv sync" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_unreadable_claude_login_is_an_error(tmp_path, capsys):
    token = tmp_path / SETUP_TOKEN
    token.parent.mkdir(parents=True)
    token.write_text("oauth")
    token.chmod(0)  # unreadable
    runner = FakeRunner()
    assert run(tmp_path, ["review", "5"], runner, claude_login=False) == 2
    assert runner.calls == []
    assert f"couldn't read the gate's setup-token {token}: Permission denied" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_failed_worktree_removal_warns_but_keeps_the_tools_exit_code(tmp_path, capsys):
    runner = FakeRunner(fail_on="remove")
    assert run(tmp_path, ["merge", "5"], runner) == 0
    assert "merge_gate_launch: warning: couldn't remove" in capsys.readouterr().err


def test_claude_login_that_is_not_text_is_an_error(tmp_path, capsys):
    token = tmp_path / SETUP_TOKEN
    token.parent.mkdir(parents=True)
    token.write_bytes(b"\xff\xfe bad paste")
    assert run(tmp_path, ["review", "5"], FakeRunner(), claude_login=False) == 2
    message = json.loads(capsys.readouterr().out)["reasons"][0]
    assert f"couldn't read the gate's setup-token {token}: it isn't UTF-8 text" in message
    assert "bad paste" not in message  # nothing from the token itself is printed


def tool_args(runner: FakeRunner) -> list[str]:
    cmd, _ = find_tool_call(runner)
    return cmd[cmd.index("-m") + 1 :]


def test_merge_of_repo_with_ci_requires_checks(tmp_path):
    runner = FakeRunner()
    assert run(tmp_path, ["merge", "7"], runner) == 0
    assert tool_args(runner) == ["nn.design_to_main.merge.pull_request_merge", "nedsnodes/NN", "7", "--app", "nn-merge"]
    ls_tree = [c for c, _ in runner.calls if "ls-tree" in c]
    assert ls_tree == [["git", "-C", str(tmp_path / "NN"), "ls-tree", "-r", "--name-only", "origin/main", "--", ".github/workflows"]]


def test_merge_of_repo_without_ci_fetches_it_and_passes_no_checks_required(tmp_path):
    runner = FakeRunner(workflows="")
    assert run(tmp_path, ["merge", "51", "--repo", "nedsnodes/nn-gdocs", "--dry-run"], runner) == 0
    assert tool_args(runner) == [
        "nn.design_to_main.merge.pull_request_merge",
        "nedsnodes/nn-gdocs",
        "51",
        "--app",
        "nn-merge",
        "--no-checks-required",
        "--dry-run",
    ]
    clone = str(tmp_path / "nn-gdocs")
    git_steps = [c for c, _ in runner.calls if c[0] == "git" and c[2] == clone]
    assert git_steps == [
        ["git", "-C", clone, "fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main"],
        ["git", "-C", clone, "ls-tree", "-r", "--name-only", "origin/main", "--", ".github/workflows"],
    ]


def test_merge_of_repo_whose_ci_landed_requires_checks_again(tmp_path):
    runner = FakeRunner()
    assert run(tmp_path, ["merge", "60", "--repo", "nedsnodes/nn-gdocs"], runner) == 0
    assert "--no-checks-required" not in tool_args(runner)


def test_review_never_lists_workflows(tmp_path):
    runner = FakeRunner(workflows="")
    assert run(tmp_path, ["review", "51", "--repo", "nedsnodes/nn-gdocs"], runner) == 0
    assert not any("ls-tree" in c for c, _ in runner.calls)
    assert "--no-checks-required" not in tool_args(runner)


def test_merge_stops_when_workflow_check_fails(tmp_path, capsys):
    runner = FakeRunner(fail_on="ls-tree")
    assert run(tmp_path, ["merge", "51", "--repo", "nedsnodes/nn-gdocs"], runner) == 2
    assert not any("-m" in c for c, _ in runner.calls)
    assert "couldn't list nedsnodes/nn-gdocs's workflows" in json.loads(capsys.readouterr().out)["reasons"][0]
    assert next(c for c, _ in runner.calls if "remove" in c)[3:5] == ["worktree", "remove"]


def test_a_leftover_run_folder_never_collides_with_a_new_run(tmp_path, monkeypatch):
    """A killed run leaves runs/run-PID behind; a later run that gets the same PID still gets a fresh, empty folder."""
    monkeypatch.setattr(launch.os, "getpid", lambda: 4242)
    leftover = tmp_path / "runs" / "run-4242"
    leftover.mkdir(parents=True)
    (leftover / "stale.txt").write_text("from a killed run")
    runner = FakeRunner()
    assert run(tmp_path, ["review", "12"], runner) == 0
    worktree = find_tool_call(runner)[1]["cwd"]
    assert worktree != leftover and worktree.parent == tmp_path / "runs" and worktree.name.startswith("run-")
    assert (leftover / "stale.txt").exists()


def give_the_gate_review_logins(home: Path, left_out: tuple[Path, ...] = ()) -> None:
    for path in (path for _, paths in REVIEW_LOGINS.values() for path in paths if path not in left_out):
        (home / path).parent.mkdir(parents=True, exist_ok=True)
        (home / path).write_text("secret\n")


@pytest.mark.parametrize("subcommand", REVIEW_LOGINS)
def test_a_review_by_another_ai_runs_mains_tool_with_its_own_token_file(tmp_path, subcommand):
    module, (token_file, _) = REVIEW_LOGINS[subcommand]
    give_the_gate_review_logins(tmp_path)
    runner = FakeRunner(tool_exit=1)
    assert run(tmp_path, [subcommand, "9", "--repo", "nedsnodes/nn-gdocs", "--dry-run"], runner) == 1
    cmd, kwargs = find_tool_call(runner)
    assert cmd[cmd.index("-m") + 1 :] == [
        module,
        "9",
        "--repo",
        "nedsnodes/nn-gdocs",
        "--token-file",
        str(tmp_path / token_file),
        "--dry-run",
    ]
    assert kwargs["timeout"] == 3600
    assert "GH_TOKEN" not in kwargs["env"] and not any("secret" in value for value in kwargs["env"].values())
    assert not any("ls-tree" in c for c, _ in runner.calls)


@pytest.mark.parametrize("missing", [(0,), (1,), (0, 1)])
@pytest.mark.parametrize("subcommand", REVIEW_LOGINS)
def test_a_review_by_another_ai_without_its_logins_names_each_missing_one_and_runs_nothing(tmp_path, capsys, subcommand, missing):
    """The other AI's logins are there, and don't help."""
    _, paths = REVIEW_LOGINS[subcommand]
    give_the_gate_review_logins(tmp_path, left_out=tuple(paths[i] for i in missing))
    runner = FakeRunner()
    assert run(tmp_path, [subcommand, "9"], runner) == 2
    assert runner.calls == []
    output = json.loads(capsys.readouterr().out)
    assert output["output_state"] == "error" and output["tool"] == "merge_gate_launch"
    assert [str(path) in " ".join(output["reasons"]) for path in paths] == [i in missing for i in (0, 1)]


@pytest.mark.parametrize("content", ["", "\n", "  \n\n"])
@pytest.mark.parametrize("argv", [["review", "5"], REPLAY_ARGV, [*REPLAY_ARGV, "--empty-home"]])
def test_an_empty_setup_token_fails_before_anything_runs(tmp_path, capsys, argv, content):
    token = tmp_path / ".config" / "nn-merge-gate" / "claude-oauth-token"
    token.parent.mkdir(parents=True)
    token.write_text(content)
    runner = FakeRunner()
    assert run(tmp_path, argv, runner, claude_login=False) == 2
    assert runner.calls == []
    output = json.loads(capsys.readouterr().out)
    assert output["output_state"] == "error" and output["tool"] == "merge_gate_launch" and "claude-oauth-token" in output["reasons"][0]


def test_an_empty_setup_token_does_not_matter_beside_a_sign_in_or_for_a_merge(tmp_path):
    token = tmp_path / ".config" / "nn-merge-gate" / "claude-oauth-token"
    token.parent.mkdir(parents=True)
    token.write_text("")
    assert run(tmp_path, ["merge", "5"], FakeRunner(), claude_login=False) == 0
    sign_the_gate_in(tmp_path)
    assert run(tmp_path, ["review", "5"], FakeRunner(), claude_login=False) == 0


ARGV = {
    "merge": ["merge", "5"],
    "review": ["review", "5"],
    "codex-review": ["codex-review", "5"],
    "agy-review": ["agy-review", "5"],
    "review-replay": ["review-replay", "5", "--head", "a" * 40],
    "validate-app-keys": ["validate-app-keys"],
    "store-agy-token": ["store-agy-token"],
}


@pytest.mark.parametrize("subcommand", ARGV)
def test_the_same_job_is_refused_while_it_runs_and_others_run_beside_it(tmp_path, capsys, subcommand):
    give_the_gate_review_logins(tmp_path)
    others = [argv for name, argv in ARGV.items() if name != subcommand]
    if subcommand == "store-agy-token":
        same_job = [["store-agy-token"]]
    elif subcommand != "validate-app-keys":
        same_job = [ARGV[subcommand], [*ARGV[subcommand], "--repo", "nedsnodes/NN"]]
        others += [[subcommand, "6", *ARGV[subcommand][2:]], [*ARGV[subcommand], "--repo", "nedsnodes/nn-gdocs"]]
    else:
        same_job = [["validate-app-keys"], ["validate-app-keys", "nn-merge"]]
    codes = {}

    class Outer(FakeRunner):
        def __call__(self, cmd, **kwargs):
            if "-m" in cmd:
                for argv in same_job:
                    inner = FakeRunner()
                    capsys.readouterr()
                    codes["same", *argv] = run(tmp_path, argv, inner)
                    output = json.loads(capsys.readouterr().out)
                    assert output["output_state"] == "error" and output["reasons"] and not any("-m" in call for call, _ in inner.calls)
                for argv in others:
                    codes["other", *argv] = run(tmp_path, argv, FakeRunner(tool_exit=0))
            return super().__call__(cmd, **kwargs)

    assert run(tmp_path, ARGV[subcommand], Outer()) == 0
    assert {key: code for key, code in codes.items() if code != (2 if key[0] == "same" else 0)} == {}
    assert run(tmp_path, ARGV[subcommand], FakeRunner()) == 0  # once the first has ended, it may run again


@pytest.mark.parametrize(
    ("subcommand", "limit_s"),
    [
        ("merge", 2700),
        ("review", 3600),
        ("codex-review", 3600),
        ("agy-review", 3600),
        ("review-replay", 3600),
        ("validate-app-keys", 300),
        ("store-agy-token", 300),
    ],
)
def test_each_tool_has_its_time_limit_and_every_other_command_600_seconds(tmp_path, subcommand, limit_s):
    give_the_gate_review_logins(tmp_path)
    runner = FakeRunner()
    assert run(tmp_path, ARGV[subcommand], runner) == 0
    assert find_tool_call(runner)[1]["timeout"] == limit_s
    assert {kwargs["timeout"] for cmd, kwargs in runner.calls if "-m" not in cmd and "remove" not in cmd} == {600}


@pytest.mark.parametrize("exit_code", [0, 1, 2])
@pytest.mark.parametrize("subcommand", ARGV)
def test_the_tools_exit_code_is_passed_on_and_stdout_is_left_to_the_tool(tmp_path, capfd, subcommand, exit_code):
    give_the_gate_review_logins(tmp_path)

    class TalkingTool(FakeRunner):
        def __call__(self, cmd, **kwargs):
            if "-m" in cmd:
                output = {name: kwargs[name] for name in ("stdout", "stderr", "capture_output") if name in kwargs}
                subprocess.run(["echo", '{"from": "the tool"}'], check=True, **output)
            return super().__call__(cmd, **kwargs)

    assert run(tmp_path, ARGV[subcommand], TalkingTool(tool_exit=exit_code)) == exit_code
    assert capfd.readouterr().out == '{"from": "the tool"}\n'


@pytest.mark.parametrize("subcommand", ARGV)
def test_a_tool_that_runs_out_of_time_is_an_error_that_says_to_check(tmp_path, capsys, subcommand):
    give_the_gate_review_logins(tmp_path)

    class HangingTool(FakeRunner):
        def __call__(self, cmd, **kwargs):
            if "-m" in cmd:
                raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
            return super().__call__(cmd, **kwargs)

    runner = HangingTool()
    assert run(tmp_path, ARGV[subcommand], runner) == 2
    output = json.loads(capsys.readouterr().out)
    assert output["output_state"] == "error" and output["tool"] == "merge_gate_launch"
    assert subcommand != "merge" or any("check" in reason.lower() for reason in output["reasons"])
    assert_checkout_deleted(runner)


def assert_checkout_deleted(runner):
    added = [cmd[cmd.index("origin/main") - 1] for cmd, _ in runner.calls if "worktree" in cmd and "add" in cmd]
    removed = [cmd[-1] for cmd, _ in runner.calls if "worktree" in cmd and "remove" in cmd]
    assert len(added) == 1 and removed == added


@pytest.mark.parametrize("step", ["fetch", "add", "sync"])
@pytest.mark.parametrize("failure", ["exit 1", "time-out", "cannot start"])
def test_a_failed_step_before_the_tool_is_an_error_and_starts_no_tool(tmp_path, capsys, step, failure):
    class FailingStep(FakeRunner):
        def __call__(self, cmd, **kwargs):
            if step in cmd:
                self.calls.append((cmd, kwargs))
                if failure == "time-out":
                    raise subprocess.TimeoutExpired(cmd, 600)
                if failure == "cannot start":
                    raise FileNotFoundError(cmd[0])
                return subprocess.CompletedProcess(cmd, 1, "", "it failed")
            return super().__call__(cmd, **kwargs)

    runner = FailingStep()
    assert run(tmp_path, ["merge", "5"], runner) == 2
    output = json.loads(capsys.readouterr().out)
    assert output["output_state"] == "error" and output["tool"] == "merge_gate_launch" and output["reasons"]
    assert not any("-m" in cmd for cmd, _ in runner.calls)
    if step == "sync":
        assert_checkout_deleted(runner)


def test_two_runs_never_share_a_checkout(tmp_path):
    folders = []
    for number in ("5", "5", "6"):
        runner = FakeRunner()
        assert run(tmp_path, ["review", number], runner) == 0
        folders.append(find_tool_call(runner)[1]["cwd"])
        assert_checkout_deleted(runner)
    assert len(set(folders)) == 3


@pytest.mark.parametrize(
    "argv",
    [
        ["merge", "5", "--dry"],
        ["merge", "5", "--no-checks-required"],
        ["merge", "5", "--token-file", "x"],
        ["merge", "5", "6"],
        ["codex-review", "5", "--token-file", "x"],
        ["agy-review", "5", "--token-file", "x"],
        ["agy-review", "5", "--dry"],
        ["agy-review"],
        ["store-agy-token", "5"],
        ["store-agy-token", "nn-agy"],
        ["store-agy-token", "--dry"],
        ["store-agy-token", "--token_file", "x"],
        ["store-agy-token", "--repo", "nedsnodes/NN"],
        ["validate-agy-sign-in", "5"],
        ["validate-agy-sign-in", "--dry-run"],
        ["validate-agy-sign-in", "--repo", "nedsnodes/NN"],
        ["review", "5", "--head", "a" * 40],
        [*ARGV["review-replay"], "--dry-run"],
        [*ARGV["review-replay"], "--effort", "extreme"],
        ["validate-app-keys", "--repo", "nedsnodes/NN"],
        ["merge", "5", "--repo", "nedsnodes/other"],
    ],
)
def test_no_other_option_reaches_a_tool(tmp_path, capsys, argv):
    runner = FakeRunner()
    with pytest.raises(SystemExit) as exit_info:
        run(tmp_path, argv, runner)
    captured = capsys.readouterr()
    assert exit_info.value.code == 2 and runner.calls == [] and captured.out == "" and "usage" in captured.err


@pytest.mark.parametrize("level", ["low", "medium", "high", "xhigh", "max"])
def test_review_replay_takes_each_effort_level(tmp_path, level):
    runner = FakeRunner()
    assert run(tmp_path, [*ARGV["review-replay"], "--effort", level], runner) == 0
    assert level in " ".join(tool_args(runner))


@pytest.mark.parametrize("subcommand", ARGV)
def test_nothing_of_the_callers_environment_reaches_any_command(tmp_path, monkeypatch, subcommand):
    give_the_gate_review_logins(tmp_path)
    for name in ("GH_TOKEN", "PYTHONPATH", "UV_INDEX_URL", "GIT_SSH_COMMAND", "SOME_VARIABLE"):
        monkeypatch.setenv(name, "of-the-caller")
    monkeypatch.setenv("PATH", "/of-the-caller")
    runner = FakeRunner()
    assert run(tmp_path, ARGV[subcommand], runner) == 0
    allowed = {"HOME", "USER", "LOGNAME", "PATH", "LANG", "GIT_TERMINAL_PROMPT", "CLAUDE_CODE_OAUTH_TOKEN"}
    for _, kwargs in runner.calls:
        assert set(kwargs["env"]) <= allowed and not any("of-the-caller" in value for value in kwargs["env"].values())


@pytest.mark.parametrize("subcommand", ["merge", "validate-app-keys", "store-agy-token"])
def test_a_job_that_needs_no_login_runs_without_any(tmp_path, subcommand):
    assert run(tmp_path, ARGV[subcommand], FakeRunner(), claude_login=False) == 0


class GateWithAgy(FakeRunner):
    """Really runs a stand-in for agy, which prints the given text and ends with the given exit code."""

    def __init__(self, home: Path, exit_code: int = 0, stdout: str = "", stderr: str = "") -> None:
        super().__init__()
        self.agy = home / ".local" / "bin" / "agy"
        self.agy.parent.mkdir(parents=True, exist_ok=True)
        (home / "agy-stdout").write_text(stdout)
        (home / "agy-stderr").write_text(stderr)
        self.agy.write_text(f"#!/bin/sh\n/bin/cat '{home}/agy-stdout'\n/bin/cat '{home}/agy-stderr' >&2\nexit {exit_code}\n")
        self.agy.chmod(0o755)

    def __call__(self, cmd, **kwargs):
        if str(cmd[0]) != str(self.agy):
            return super().__call__(cmd, **kwargs)
        self.calls.append((cmd, kwargs))
        return subprocess.run(cmd, check=kwargs.pop("check", False), **kwargs)


EMAIL = "gate@example.com"


def validate_agy_sign_in(home, capfd, runner) -> tuple[int, dict, str]:
    """The exit code, the JSON, which must be all of stdout, and everything printed.

    When agy says that the sign-in doesn't work, or gives no answer, stderr must have its one line too.
    """
    capfd.readouterr()
    code = run(home, ["validate-agy-sign-in"], runner, claude_login=False)
    captured = capfd.readouterr()
    output = json.loads(captured.out)
    assert output["tool"] == "merge_gate_launch"
    if output["output_state"] in ("not_signed_in", "no_answer"):
        [line] = captured.err.splitlines()
        assert line.startswith("merge_gate_launch") and output["output_state"] in line and output["reasons"][0] in line
    return code, output, captured.out + captured.err


def test_a_working_agy_sign_in_is_signed_in_and_only_agy_is_run(tmp_path, capfd, monkeypatch):
    """The gate has none of the login files here: agy is asked anyway."""
    monkeypatch.setenv("GH_TOKEN", "of-the-caller")
    monkeypatch.setenv("PATH", f"/of-the-caller:{os.environ['PATH']}")
    runner = GateWithAgy(tmp_path, stdout=f"Signed in as {EMAIL}\n", stderr=f"account: {EMAIL}\n")
    code, output, printed = validate_agy_sign_in(tmp_path, capfd, runner)
    assert (code, output["output_state"], output["reasons"]) == (0, "signed_in", [])
    assert EMAIL not in printed
    [(cmd, kwargs)] = runner.calls
    assert [str(part) for part in cmd] == [str(tmp_path / ".local/bin/agy"), "login", "--status"]
    assert kwargs["timeout"] == 60 and kwargs["env"]["HOME"] == str(tmp_path)
    assert set(kwargs["env"]) <= {"HOME", "USER", "LOGNAME", "PATH", "LANG", "GIT_TERMINAL_PROMPT"}
    assert not any("of-the-caller" in value for value in kwargs["env"].values())


NOT_SIGNED_IN = "Error: not signed in; run 'agy login' to sign in"
REJECTED = "Error: not signed in (saved credentials are expired or revoked); run 'agy login' to sign in"
UNREACHABLE = (
    'Error: could not verify saved credentials: Post "https://oauth2.googleapis.com/token": dial tcp: lookup '
    "oauth2.googleapis.com on 127.0.0.53:53: dial udp 127.0.0.53:53: connect: network is unreachable"
)
UNREADABLE = "Error: failed to load saved credentials: failed to unmarshal token: invalid character 'g' looking for beginning of value"


@pytest.mark.parametrize(
    ("stdout", "stderr", "reason"),
    [
        ("", f"{NOT_SIGNED_IN}\n", NOT_SIGNED_IN),
        ("", f"{REJECTED}\n", REJECTED),
        ("", f"{UNREACHABLE}\n{REJECTED}\n\n  \n", REJECTED),
        (f"checking\n{NOT_SIGNED_IN}\n\n", "", NOT_SIGNED_IN),
        (NOT_SIGNED_IN, "\n  \n", NOT_SIGNED_IN),
        (f"{UNREACHABLE}\n", f"{NOT_SIGNED_IN}\n", NOT_SIGNED_IN),
    ],
)
def test_an_agy_whose_last_line_says_not_signed_in_is_not_signed_in(tmp_path, capfd, stdout, stderr, reason):
    code, output, _ = validate_agy_sign_in(tmp_path, capfd, GateWithAgy(tmp_path, 1, stdout, stderr))
    assert (code, output["output_state"]) == (1, "not_signed_in")
    agys_line, whose_sign_in = output["reasons"]
    assert agys_line == reason
    assert "gate" in whose_sign_in and "nn-leader" in whose_sign_in


@pytest.mark.parametrize(
    ("stdout", "stderr", "reason"),
    [
        ("", f"{UNREACHABLE}\n", UNREACHABLE),
        ("", f"{UNREADABLE}\n", UNREADABLE),
        (f"{UNREACHABLE}\n", "\n  \n", UNREACHABLE),
        ("", f"{NOT_SIGNED_IN}\n{UNREACHABLE}\n\n", UNREACHABLE),
        (f"{NOT_SIGNED_IN}\n", f"{UNREACHABLE}\n", UNREACHABLE),
        ("", "not signed in\n", "not signed in"),
        ("", f"Warning: {NOT_SIGNED_IN}\n", f"Warning: {NOT_SIGNED_IN}"),
    ],
)
def test_an_agy_that_fails_with_any_other_last_line_gives_no_answer(tmp_path, capfd, stdout, stderr, reason):
    code, output, _ = validate_agy_sign_in(tmp_path, capfd, GateWithAgy(tmp_path, 1, stdout, stderr))
    assert (code, output["output_state"], output["reasons"]) == (2, "no_answer", [reason])


@pytest.mark.parametrize("blank", ["", "\n  \n"])
def test_an_agy_that_fails_and_prints_nothing_gives_no_answer_with_one_reason(tmp_path, capfd, blank):
    code, output, _ = validate_agy_sign_in(tmp_path, capfd, GateWithAgy(tmp_path, 1, blank, blank))
    assert (code, output["output_state"]) == (2, "no_answer")
    [reason] = output["reasons"]
    assert reason.strip()


@pytest.mark.parametrize("failure", ["exit 2", "exit 127", "time-out", "missing"])
def test_an_agy_that_cannot_run_or_ends_oddly_is_an_error_that_shows_nothing_agy_printed(tmp_path, capfd, failure):
    texts = {"stdout": f"stdout for {EMAIL}\n", "stderr": f"stderr for {EMAIL}\n"}

    class SlowAgy(GateWithAgy):
        def __call__(self, cmd, **kwargs):
            raise subprocess.TimeoutExpired(cmd, 60, output=texts["stdout"], stderr=texts["stderr"])

    if failure == "time-out":
        runner = SlowAgy(tmp_path)
    else:
        runner = GateWithAgy(tmp_path, int(failure.split()[1]) if failure.startswith("exit") else 0, **texts)
    if failure == "missing":
        runner.agy.unlink()
    code, output, printed = validate_agy_sign_in(tmp_path, capfd, runner)
    assert (code, output["output_state"]) == (2, "error") and output["reasons"]
    assert EMAIL not in printed and "stdout for" not in printed and "stderr for" not in printed


def test_only_one_agy_sign_in_check_runs_at_a_time_and_other_jobs_run_beside_it(tmp_path, capfd):
    give_the_gate_review_logins(tmp_path)
    codes = {}

    class Outer(GateWithAgy):
        def __call__(self, cmd, **kwargs):
            inner = GateWithAgy(tmp_path)
            code, output, _ = validate_agy_sign_in(tmp_path, capfd, inner)
            assert (code, output["output_state"], inner.calls) == (2, "error", []) and output["reasons"]
            codes.update({name: run(tmp_path, argv, FakeRunner()) for name, argv in ARGV.items()})
            capfd.readouterr()
            return super().__call__(cmd, **kwargs)

    assert validate_agy_sign_in(tmp_path, capfd, Outer(tmp_path))[0] == 0
    assert codes == dict.fromkeys(ARGV, 0)
    assert validate_agy_sign_in(tmp_path, capfd, GateWithAgy(tmp_path))[0] == 0  # once the first has ended, it may run again


def test_another_user_may_not_check_the_agy_sign_in(tmp_path, capfd):
    runner = GateWithAgy(tmp_path)
    assert run(tmp_path, ["validate-agy-sign-in"], runner, user="nedlern") == 2
    assert runner.calls == [] and json.loads(capfd.readouterr().out)["output_state"] == "error"


NEW_TOKEN = "fake-token-of-nn-agy"


@pytest.fixture
def token_on_stdin(monkeypatch):
    """Makes the token this process's real stdin, as when the user pastes or pipes it into the launcher."""
    read_end, write_end = os.pipe()
    os.write(write_end, f"{NEW_TOKEN}\n".encode())
    os.close(write_end)
    stdin_before = os.dup(0)
    os.dup2(read_end, 0)
    os.close(read_end)
    with open(0, closefd=False) as stdin:
        monkeypatch.setattr(sys, "stdin", stdin)
        yield
        monkeypatch.undo()
    os.dup2(stdin_before, 0)
    os.close(stdin_before)


class StdinReader(FakeRunner):
    """For each command, a real process reads all of the stdin that the launcher gives it."""

    def __init__(self, ending: str = "exit 0") -> None:
        super().__init__(fail_on="sync" if ending == "sync fails" else None, tool_exit=1 if ending == "exit 1" else 0)
        self.ending = ending
        self.stdins: list[tuple[str, str]] = []

    def __call__(self, cmd, **kwargs):
        given = {name: kwargs[name] for name in ("stdin", "input") if name in kwargs}
        if isinstance(given.get("input"), bytes):
            given["input"] = given["input"].decode()
        read = subprocess.run(["cat"], check=True, stdout=subprocess.PIPE, text=True, timeout=10, **given).stdout
        self.stdins.append(("tool" if "-m" in cmd else " ".join(map(str, cmd)), read))
        if "-m" in cmd and self.ending == "time-out":
            self.calls.append((cmd, kwargs))
            raise subprocess.TimeoutExpired(cmd, 300)
        return super().__call__(cmd, **kwargs)


@pytest.mark.parametrize(("ending", "exit_code"), [("exit 0", 0), ("exit 1", 1), ("time-out", 2), ("sync fails", 2)])
def test_store_agy_token_gives_the_token_on_stdin_to_the_tool_alone(tmp_path, capfd, token_on_stdin, ending, exit_code):
    runner = StdinReader(ending)
    assert run(tmp_path, ["store-agy-token"], runner, claude_login=False) == exit_code
    names = [name for name, _ in runner.stdins]
    if ending == "sync fails":
        assert "tool" not in names
    else:
        # The launcher runs commands before the tool and after it.
        assert names.count("tool") == 1 and names[0] != "tool" and names[-1] != "tool"
    assert {name: read for name, read in runner.stdins if read} == ({} if ending == "sync fails" else {"tool": f"{NEW_TOKEN}\n"})
    assert_checkout_deleted(runner)
    captured = capfd.readouterr()
    assert NEW_TOKEN not in captured.out + captured.err
    for cmd, kwargs in runner.calls:
        assert NEW_TOKEN not in " ".join(map(str, cmd)) and not any(NEW_TOKEN in value for value in kwargs["env"].values())


@pytest.mark.parametrize("options", [[], ["--dry-run"]])
def test_store_agy_token_runs_mains_tool_for_nn_agys_token_file(tmp_path, options):
    runner = FakeRunner()
    assert run(tmp_path, ["store-agy-token", *options], runner, claude_login=False) == 0
    module, *arguments = tool_args(runner)
    assert module.split(".")[-1] == "github_account_token_store"
    assert [argument for argument in arguments if argument == "--dry-run"] == options
    without_options = [argument for argument in arguments if argument != "--dry-run"]
    assert without_options == ["--token_file", str(tmp_path / ".config/nn-agy/github-token"), "nn-agy"]
    assert find_tool_call(runner)[1]["timeout"] == 300
    assert not (tmp_path / ".config" / "nn-agy").exists()  # writing the file is the tool's job
