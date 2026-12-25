from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nn.design_to_main.merge.merge_gate import merge_gate_launch as launch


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
        token = tmp_path / launch.MERGE_GATE_CLAUDE_TOKEN_FILE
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
    assert kwargs["timeout"] == launch.MERGE_GATE_TIMEOUT_S["merge"]


def test_environment_is_clean(tmp_path, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "caller-token")
    runner = FakeRunner()
    run(tmp_path, ["validate-app-keys", "nn-review1"], runner)
    cmd, kwargs = find_tool_call(runner)
    assert cmd[-2:] == ["nn.design_to_main.merge.merge_gate.merge_gate_app_keys_validate", "nn-review1"]
    assert set(kwargs["env"]) == {"HOME", "USER", "LOGNAME", "PATH", "LANG", "GIT_TERMINAL_PROMPT"}
    assert kwargs["env"]["HOME"] == str(tmp_path)


@pytest.mark.parametrize(
    ("subcommand", "gets_login"), [("review", True), ("review-replay", True), ("merge", False), ("codex-review", False), ("validate-app-keys", False)]
)
def test_only_review_gets_the_gates_claude_login(tmp_path, subcommand, gets_login):
    give_the_gate_codex_credentials(tmp_path)
    runner = FakeRunner()
    run(tmp_path, [subcommand, *{"validate-app-keys": [], "review-replay": ["5", "--head", "a" * 40]}.get(subcommand, ["5"])], runner)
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
    sign_in = home / launch.MERGE_GATE_CLAUDE_SIGN_IN_FILE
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


def test_second_run_on_the_same_pr_is_refused_while_the_first_holds_its_lock(tmp_path, capsys):
    import fcntl

    lock_dir = tmp_path / ".local" / "state" / "nn-merge-gate"
    lock_dir.mkdir(parents=True)
    with (lock_dir / "merge-nedsnodes-NN-5.lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        runner = FakeRunner()
        assert run(tmp_path, ["merge", "5"], runner) == 2
        assert runner.calls == []
        assert "another merge run for this PR" in json.loads(capsys.readouterr().out)["reasons"][0]
        assert run(tmp_path, ["merge", "6"], FakeRunner()) == 0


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
    token = tmp_path / launch.MERGE_GATE_CLAUDE_TOKEN_FILE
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
    token = tmp_path / launch.MERGE_GATE_CLAUDE_TOKEN_FILE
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


def give_the_gate_codex_credentials(home: Path, token: bool = True, login: bool = True) -> None:
    for wanted, path in ((token, launch.MERGE_GATE_CODEX_TOKEN_FILE), (login, Path(".codex") / "auth.json")):
        if wanted:
            (home / path).parent.mkdir(parents=True, exist_ok=True)
            (home / path).write_text("secret\n")


def test_codex_review_runs_main_codex_review_tool_with_the_gates_nn_codex_token(tmp_path):
    give_the_gate_codex_credentials(tmp_path)
    runner = FakeRunner(tool_exit=1)
    assert run(tmp_path, ["codex-review", "9", "--repo", "nedsnodes/nn-gdocs", "--dry-run"], runner) == 1
    cmd, kwargs = find_tool_call(runner)
    assert cmd[cmd.index("-m") + 1 :] == [
        "nn.design_to_main.code_review.pull_request_codex_review",
        "9",
        "--repo",
        "nedsnodes/nn-gdocs",
        "--token-file",
        str(tmp_path / launch.MERGE_GATE_CODEX_TOKEN_FILE),
        "--dry-run",
    ]
    assert kwargs["timeout"] == launch.MERGE_GATE_TIMEOUT_S["codex-review"]
    assert "GH_TOKEN" not in kwargs["env"] and not any("secret" in value for value in kwargs["env"].values())
    assert not any("ls-tree" in c for c, _ in runner.calls)


@pytest.mark.parametrize(("token", "login", "missing"), [(False, True, "github-token"), (True, False, "auth.json"), (False, False, "github-token")])
def test_codex_review_without_the_token_or_the_gates_codex_login_runs_nothing(tmp_path, capsys, token, login, missing):
    give_the_gate_codex_credentials(tmp_path, token=token, login=login)
    runner = FakeRunner()
    assert run(tmp_path, ["codex-review", "9"], runner) == 2
    assert runner.calls == []
    reason = json.loads(capsys.readouterr().out)["reasons"][0]
    assert "can't review as nn-codex yet" in reason and missing in reason


def test_codex_review_takes_its_own_lock_apart_from_review(tmp_path):
    args = launch.build_merge_gate_parser().parse_args(["codex-review", "9"])
    assert launch.build_merge_gate_lock_name(args) == "codex-review-nedsnodes-NN-9"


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
