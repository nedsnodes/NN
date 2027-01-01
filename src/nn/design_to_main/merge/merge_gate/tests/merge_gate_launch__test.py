from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from nn.design_to_main.merge.merge_gate import merge_gate_launch as launch

# Left from before. Nothing uses it any more.
OLD_TOKEN = Path(".config/nn-merge-gate/claude-oauth-token")
SIGN_IN = Path(".claude/.credentials.json")
CODEX_TOKEN = Path(".config/nn-codex/github-token")
# For each review by another AI: its reviewer, then the files it needs in the gate's home, its GitHub token first.
# agy's own sign-in isn't here, so every test of agy_review also shows that it runs without that file.
REVIEW_LOGINS = {
    "codex_review": ("codex", (CODEX_TOKEN, Path(".codex/auth.json"))),
    "agy_review": ("agy", (Path(".config/nn-agy/github-token"),)),
}


class FakeRunner:
    """Records each command; fails the first one that contains fail_on."""

    def __init__(self, fail_on: str | None = None, tool_exit: int = 0) -> None:
        self.calls: list[tuple[list[str], dict]] = []
        self.fail_on = fail_on
        self.tool_exit = tool_exit

    def __call__(self, cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
        self.calls.append((cmd, kwargs))
        if self.fail_on and self.fail_on in cmd:
            return subprocess.CompletedProcess(cmd, 128, "", "fatal: boom\n")
        if "-m" in cmd:
            return subprocess.CompletedProcess(cmd, self.tool_exit)
        return subprocess.CompletedProcess(cmd, 0, "", "")


def sign_the_gate_in(home: Path) -> Path:
    sign_in = home / SIGN_IN
    sign_in.parent.mkdir(mode=0o755, exist_ok=True)
    sign_in.write_text("{half-written")
    sign_in.chmod(0o600)
    return sign_in


def leave_an_old_token(home: Path) -> None:
    token = home / OLD_TOKEN
    token.parent.mkdir(parents=True, exist_ok=True)
    token.write_text("old-token-of-the-gate\n")


def run(tmp_path: Path, argv: list[str], runner: FakeRunner, user: str = "nn-merge-gate", claude_login: bool = True) -> int:
    """claude_login signs the gate in to claude, unless a test has already put a sign-in there."""
    (tmp_path / "NN").mkdir(exist_ok=True)
    if claude_login and not os.path.lexists(tmp_path / SIGN_IN):
        sign_the_gate_in(tmp_path)
    return launch.run_merge_gate_launch(argv, runner=runner, user=user, home=tmp_path)


def find_tool_call(runner: FakeRunner) -> tuple[list[str], dict]:
    return next(call for call in runner.calls if "-m" in call[0])


def test_review_runs_main_review_tool_in_fresh_worktree(tmp_path):
    runner = FakeRunner()
    assert run(tmp_path, ["claude_review", "12"], runner) == 0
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
    ]
    assert cmd[:6] == ["uv", "run", "--frozen", "--project", str(worktree), "python"] and "-P" in cmd
    git_steps = [c for c, _ in runner.calls if c[0] == "git"]
    assert ["git", "-C", str(tmp_path / "NN"), "fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main"] in git_steps
    assert ["git", "-C", str(tmp_path / "NN"), "worktree", "add", "--quiet", "--detach", str(worktree), "origin/main"] in git_steps
    assert git_steps[-1] == ["git", "-C", str(tmp_path / "NN"), "worktree", "remove", "--force", str(worktree)]


def test_review_replay_passes_the_commit_and_effort_to_the_review_tool(tmp_path):
    runner = FakeRunner()
    assert run(tmp_path, ["review_replay", "118", "--head", "a" * 40, "--effort", "high"], runner) == 0
    cmd, _ = find_tool_call(runner)
    assert cmd[cmd.index("--repo-dir") + 2 :] == [
        f"--review_past_commit={'a' * 40}",
        "--effort=high",
    ]


def test_merge_runs_merge_tool_as_nn_merge_and_passes_exit_code(tmp_path):
    runner = FakeRunner(tool_exit=1)
    assert run(tmp_path, ["merge", "7"], runner) == 1
    cmd, kwargs = find_tool_call(runner)
    assert cmd[cmd.index("-m") + 1 :] == ["nn.design_to_main.merge.pull_request_merge", "nedsnodes/NN", "7", "--app", "nn-merge"]
    assert kwargs["timeout"] == 3300  # 2,700, after which the launcher stops the tool, and 600 for the tool to end


def test_environment_is_clean(tmp_path, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "caller-token")
    runner = FakeRunner()
    run(tmp_path, ["validate_app_keys", "nn-review1"], runner)
    cmd, kwargs = find_tool_call(runner)
    assert cmd[-2:] == ["nn.design_to_main.merge.merge_gate.merge_gate_app_keys_validate", "nn-review1"]
    assert set(kwargs["env"]) == {"HOME", "USER", "LOGNAME", "PATH", "LANG", "GIT_TERMINAL_PROMPT"}
    assert kwargs["env"]["HOME"] == str(tmp_path)


REPLAY_ARGV = ["review_replay", "5", "--head", "a" * 40]


def assert_stopped_for_the_sign_in(home: Path, stdout: str) -> str:
    """Returns the reasons, which must name the sign-in file and whom to tell."""
    output = json.loads(stdout)
    reasons = " ".join(output["reasons"])
    assert output["output_state"] == "error" and output["tool"] == "merge_gate_launch"
    assert str(SIGN_IN) in reasons and "nn-leader" in reasons
    return reasons.replace(str(home), "")


@pytest.mark.parametrize("argv", [["claude_review", "5"], REPLAY_ARGV])
@pytest.mark.parametrize("has_old_token", [True, False])
def test_without_a_claude_sign_in_a_review_runs_nothing_and_says_what_to_do(tmp_path, capsys, argv, has_old_token):
    if has_old_token:
        leave_an_old_token(tmp_path)
    runner = FakeRunner()
    assert run(tmp_path, argv, runner, claude_login=False) == 2
    assert runner.calls == []
    reasons = assert_stopped_for_the_sign_in(tmp_path, capsys.readouterr().out)
    # The gate isn't signed in, no PR can be reviewed until the user signs it in, and the reader's own sign-in doesn't help.
    for named in (r"signed in to claude", r"\breview", r"\buser\b", r"\byourself\b"):
        assert re.search(named, reasons, re.IGNORECASE), (named, reasons)


@pytest.mark.parametrize("argv", [["claude_review", "5"], REPLAY_ARGV])
def test_a_sign_in_is_left_to_claude_unread(tmp_path, argv):
    """claude itself refreshes the sign-in, in the gate's real home."""
    sign_in = sign_the_gate_in(tmp_path)
    runner = FakeRunner()
    assert run(tmp_path, argv, runner) == 0
    env = find_tool_call(runner)[1]["env"]
    assert set(env) == {"HOME", "USER", "LOGNAME", "PATH", "LANG", "GIT_TERMINAL_PROMPT"}
    assert env["HOME"] == str(tmp_path)
    assert sign_in.read_text() == "{half-written"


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
    assert run(tmp_path, ["claude_review", "5"], runner) == 2
    assert runner.calls == []
    assert_stopped_for_the_sign_in(tmp_path, capsys.readouterr().out)
    assert run(tmp_path, ["merge", "5"], runner) == 0


def test_a_sign_in_owned_by_someone_else_stops_review(tmp_path, capsys, monkeypatch):
    sign_the_gate_in(tmp_path)
    monkeypatch.setattr(launch.os, "geteuid", lambda: 999_999)
    assert run(tmp_path, ["claude_review", "5"], FakeRunner()) == 2
    assert_stopped_for_the_sign_in(tmp_path, capsys.readouterr().out)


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
        ["claude_review", "5", "--repo-dir", "/tmp"],
        ["claude_review", "5", "--rep", "nedsnodes/NN"],
        ["claude_review", "5", "--effort", "low"],
        ["review_replay", "5"],
        ["review_replay", "5", "--head", "a", "--effort", "--bare"],
        ["validate_app_keys", "nn-tools"],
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


def test_launcher_imports_only_the_standard_library():
    source = Path(launch.__file__).read_text(encoding="utf-8")
    assert "from nn" not in source and "import nn" not in source
    assert source.startswith("#!/usr/bin/python3 -I\n")


def test_dry_run_passes_through_to_both_tools(tmp_path):
    for sub in ("claude_review", "merge"):
        runner = FakeRunner()
        run(tmp_path, [sub, "4", "--dry-run"], runner)
        assert find_tool_call(runner)[0][-1] == "--dry-run"


def test_failed_worktree_removal_warns_but_keeps_the_tools_exit_code(tmp_path, capsys):
    runner = FakeRunner(fail_on="remove")
    assert run(tmp_path, ["merge", "5"], runner) == 0
    assert "merge_gate_launch: warning: couldn't remove" in capsys.readouterr().err


def tool_args(runner: FakeRunner) -> list[str]:
    cmd, _ = find_tool_call(runner)
    return cmd[cmd.index("-m") + 1 :]


class RealGit(FakeRunner):
    """Really runs git, in a clone at HOME/NN whose origin has one commit on main. The rest is as in FakeRunner."""

    def __init__(self, home: Path) -> None:
        super().__init__()
        if not (home / "NN").exists():
            origin = home / "origin"
            identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
            for cmd in (
                ["git", "init", "--quiet", "-b", "main", str(origin)],
                ["git", "-C", str(origin), *identity, "commit", "--quiet", "--allow-empty", "-m", "first"],
                ["git", "clone", "--quiet", str(origin), str(home / "NN")],
            ):
                subprocess.run(cmd, check=True, capture_output=True)

    def __call__(self, cmd, **kwargs):
        if cmd[0] != "git":
            return super().__call__(cmd, **kwargs)
        self.calls.append((cmd, kwargs))
        return subprocess.run(cmd, check=kwargs.pop("check", False), **kwargs)


class TimedOutTool(RealGit):
    def __call__(self, cmd, **kwargs):
        if "-m" in cmd:
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        return super().__call__(cmd, **kwargs)


def find_checkouts(home: Path) -> list[Path]:
    return sorted((home / "runs").glob("checkout-*"))


def test_a_run_first_deletes_every_checkout_left_behind_and_no_other_folder(tmp_path):
    assert run(tmp_path, ["merge", "5"], TimedOutTool(tmp_path)) == 2
    [left_by_a_time_out] = find_checkouts(tmp_path)
    left_before_git_knew_it = tmp_path / "runs" / "checkout-unknown"
    others = [tmp_path / "runs" / "run-4242", tmp_path / "runs" / "notes"]
    for folder in (left_before_git_knew_it, *others):
        folder.mkdir()
        (folder / "file.txt").write_text("left")
    seen_by_the_tool = []

    class Looking(RealGit):
        def __call__(self, cmd, **kwargs):
            if "-m" in cmd:
                seen_by_the_tool.extend(find_checkouts(tmp_path))
                assert seen_by_the_tool == [kwargs["cwd"]]
            return super().__call__(cmd, **kwargs)

    assert run(tmp_path, ["claude_review", "12"], Looking(tmp_path)) == 0
    assert len(seen_by_the_tool) == 1 and left_by_a_time_out not in seen_by_the_tool
    assert find_checkouts(tmp_path) == []
    assert all((folder / "file.txt").exists() for folder in others)
    worktrees = subprocess.run(["git", "-C", str(tmp_path / "NN"), "worktree", "list"], check=True, capture_output=True, text=True).stdout
    assert len(worktrees.splitlines()) == 1, worktrees


def test_a_run_never_deletes_the_checkout_of_a_launcher_that_still_runs(tmp_path):
    survived = []

    class Outer(RealGit):
        def __call__(self, cmd, **kwargs):
            if "sync" in cmd or "-m" in cmd:
                [checkout] = find_checkouts(tmp_path)
                assert run(tmp_path, ["claude_review", "6"], RealGit(tmp_path)) == 0
                survived.append((checkout / ".git").exists())
            return super().__call__(cmd, **kwargs)

    assert run(tmp_path, ["merge", "5"], Outer(tmp_path)) == 0
    assert survived == [True, True]  # while its packages are installed, and while its tool runs


def test_a_left_behind_checkout_that_cannot_be_deleted_stops_no_run(tmp_path):
    locked = tmp_path / "runs" / "checkout-locked" / "folder"
    locked.mkdir(parents=True)
    (locked / "file.txt").touch()
    locked.chmod(0o500)
    try:
        assert run(tmp_path, ["merge", "5"], FakeRunner(tool_exit=1)) == 1
    finally:
        locked.chmod(0o700)


def test_a_run_goes_on_when_the_callers_folder_is_deleted(tmp_path, monkeypatch):
    runner = RealGit(tmp_path)
    callers_folder = tmp_path / "callers_folder"
    callers_folder.mkdir()
    monkeypatch.chdir(callers_folder)
    callers_folder.rmdir()
    assert run(tmp_path, ["merge", "5"], runner) == 0
    assert {str(kwargs["cwd"]) for cmd, kwargs in runner.calls if "-m" not in cmd} == {str(tmp_path)}


class GitWithoutGitHub(RealGit):
    """As RealGit, but a command that would ask GitHub fails the test before it runs."""

    def __call__(self, cmd, **kwargs):
        if cmd[0] == "git" and any("github.com" in part or "/repos/" in part for part in cmd):
            assert not {"clone", "fetch", "pull", "ls-remote"} & set(cmd), cmd
        return super().__call__(cmd, **kwargs)


def test_the_claude_review_of_another_repo_gets_that_repos_own_clone_which_stays(tmp_path):
    clone, git = tmp_path / "repos" / "nedsnodes-wiki", ["git", "-C", str(tmp_path / "repos" / "nedsnodes-wiki")]

    class FetchingTool(GitWithoutGitHub):
        """Looks at the clone as the review tool finds it, and leaves a commit there, as a fetch would."""

        commits_found: str | None = None

        def __call__(self, cmd, **kwargs):
            if "-m" in cmd:
                folder = subprocess.run([*git, "rev-parse", "--absolute-git-dir"], check=True, capture_output=True, text=True).stdout.strip()
                assert Path(folder) in (clone, clone / ".git")
                assert "nedsnodes/wiki" in subprocess.run([*git, "remote", "-v"], check=True, capture_output=True, text=True).stdout
                self.commits_found = subprocess.run([*git, "for-each-ref"], check=True, capture_output=True, text=True).stdout
                subprocess.run([*git, "fetch", "--quiet", str(tmp_path / "origin"), "main:refs/heads/fetched"], check=True)
            return super().__call__(cmd, **kwargs)

    for argv in (ARGV["claude_review"], ARGV["review_replay"]):
        runner = FetchingTool(tmp_path)
        assert run(tmp_path, [*argv, "--repo", "nedsnodes/wiki"], runner) == 0
        arguments = tool_args(runner)
        assert arguments[arguments.index("--repo") + 1] == "nedsnodes/wiki" and arguments[arguments.index("--repo-dir") + 1] == str(clone)
        assert ("refs/heads/fetched" in runner.commits_found) is (argv[0] == "review_replay")  # which came second
        assert_checkout_deleted(runner)  # NN's, whose tool it runs


@pytest.mark.parametrize("subcommand", ["merge", "codex_review", "agy_review", "run_reviews"])
def test_the_other_tools_get_the_name_of_another_repo(tmp_path, subcommand):
    give_the_gate_review_logins(tmp_path)
    started = []
    for repo in ("nedsnodes/NN", "nedsnodes/wiki"):
        runner = GitWithoutGitHub(tmp_path)
        assert run(tmp_path, [*ARGV[subcommand], "--repo", repo], runner) == 0
        started.append(tool_args(runner))
    assert started[1] == [part.replace("nedsnodes/NN", "nedsnodes/wiki") for part in started[0]] != started[0]


def give_the_gate_review_logins(home: Path, left_out: tuple[Path, ...] = ()) -> None:
    for path in (path for _, paths in REVIEW_LOGINS.values() for path in paths if path not in left_out):
        (home / path).parent.mkdir(parents=True, exist_ok=True)
        (home / path).write_text("secret\n")


@pytest.mark.parametrize("subcommand", REVIEW_LOGINS)
def test_a_review_by_another_ai_runs_mains_tool_with_its_own_token_file(tmp_path, subcommand):
    reviewer, (token_file, *_) = REVIEW_LOGINS[subcommand]
    give_the_gate_review_logins(tmp_path)
    runner = FakeRunner(tool_exit=1)
    assert run(tmp_path, [subcommand, "9", "--dry-run"], runner) == 1
    cmd, kwargs = find_tool_call(runner)
    module, *arguments = " ".join(cmd[cmd.index("-m") + 1 :]).replace("--reviewer=", "--reviewer ").split()
    assert module.split(".")[-1] == "pull_request_second_family_review"
    assert arguments == [
        "--reviewer",
        reviewer,
        "9",
        "--repo",
        "nedsnodes/NN",
        "--token-file",
        str(tmp_path / token_file),
        "--dry-run",
    ]
    assert kwargs["timeout"] == 3600
    assert "GH_TOKEN" not in kwargs["env"] and not any("secret" in value for value in kwargs["env"].values())


@pytest.mark.parametrize("dry_run", [[], ["--dry-run"]])
def test_run_reviews_runs_mains_tool(tmp_path, dry_run):
    runner = FakeRunner()
    assert run(tmp_path, ["run_reviews", "9", *dry_run], runner) == 0
    module = "nn.design_to_main.code_review.pull_request_needed_reviews"
    assert tool_args(runner) == [module, "9", "--repo", "nedsnodes/NN", *dry_run]


@pytest.mark.parametrize(("subcommand", "missing"), [("codex_review", (0,)), ("codex_review", (1,)), ("codex_review", (0, 1)), ("agy_review", (0,))])
def test_a_review_by_another_ai_without_its_logins_names_each_missing_one_and_runs_nothing(tmp_path, capsys, subcommand, missing):
    """The other AI's logins are there, and don't help."""
    _, paths = REVIEW_LOGINS[subcommand]
    give_the_gate_review_logins(tmp_path, left_out=tuple(paths[i] for i in missing))
    runner = FakeRunner()
    assert run(tmp_path, [subcommand, "9"], runner) == 2
    assert runner.calls == []
    output = json.loads(capsys.readouterr().out)
    assert output["output_state"] == "error" and output["tool"] == "merge_gate_launch"
    assert [str(path) in " ".join(output["reasons"]) for path in paths] == [i in missing for i in range(len(paths))]
    assert "nn-leader" in " ".join(output["reasons"])  # whom the agent must tell


ARGV = {
    "merge": ["merge", "5"],
    "claude_review": ["claude_review", "5"],
    "codex_review": ["codex_review", "5"],
    "agy_review": ["agy_review", "5"],
    "run_reviews": ["run_reviews", "5"],
    "review_replay": ["review_replay", "5", "--head", "a" * 40],
    "validate_app_keys": ["validate_app_keys"],
    "store_agy_token": ["store_agy_token"],
    "store_codex_token": ["store_codex_token"],
}
# Every other name that a subcommand still has.
OLD_NAMES = {
    "claude_review": ["review", "claude-review"],
    "codex_review": ["codex-review"],
    "agy_review": ["agy-review"],
    "run_reviews": ["needed-reviews", "run-reviews"],
    "review_replay": ["review-replay"],
    "validate_app_keys": ["validate-app-keys"],
    "store_agy_token": ["store-agy-token"],
    "store_codex_token": ["store-codex-token"],
}


@pytest.mark.parametrize(("subcommand", "old_name"), [(name, old) for name, old_names in OLD_NAMES.items() for old in old_names])
def test_an_old_name_starts_the_same_tool(tmp_path, subcommand, old_name):
    give_the_gate_review_logins(tmp_path)
    started = []
    for name in (subcommand, old_name):
        runner = FakeRunner()
        assert run(tmp_path, [name, *ARGV[subcommand][1:]], runner) == 0
        cmd, kwargs = find_tool_call(runner)
        started.append(([part.replace(str(kwargs["cwd"]), "CHECKOUT") for part in cmd], kwargs["timeout"], kwargs["env"]))
    assert started[0] == started[1]


@pytest.mark.parametrize("subcommand", ARGV)
def test_the_same_job_is_refused_while_it_runs_and_others_run_beside_it(tmp_path, capsys, subcommand):
    give_the_gate_review_logins(tmp_path)
    others = [argv for name, argv in ARGV.items() if name != subcommand]
    if subcommand in ("store_agy_token", "store_codex_token"):
        same_job = [[subcommand]]
    elif subcommand != "validate_app_keys":
        same_job = [ARGV[subcommand], [*ARGV[subcommand], "--repo", "nedsnodes/NN"], [*ARGV[subcommand], "--repo", "nedsnodes/nn"]]
        others.append([subcommand, "6", *ARGV[subcommand][2:]])
        others.append([*ARGV[subcommand], "--repo", "nedsnodes/wiki"])
    else:
        same_job = [["validate_app_keys"], ["validate_app_keys", "nn-merge"]]
    same_job += [[old_name, *ARGV[subcommand][1:]] for old_name in OLD_NAMES.get(subcommand, [])]
    codes = {}

    class Outer(FakeRunner):
        def __call__(self, cmd, **kwargs):
            if "-m" in cmd:
                for argv in same_job:
                    inner = FakeRunner()
                    capsys.readouterr()
                    codes["same", *argv] = run(tmp_path, argv, inner)
                    output = json.loads(capsys.readouterr().out)
                    assert output["output_state"] == "error" and not any("-m" in call for call, _ in inner.calls)
                    assert "is still going" in " ".join(output["reasons"])  # pull_request_needed_reviews looks for these words
                for argv in others:
                    codes["other", *argv] = run(tmp_path, argv, FakeRunner(tool_exit=0))
            return super().__call__(cmd, **kwargs)

    assert run(tmp_path, ARGV[subcommand], Outer()) == 0
    assert {key: code for key, code in codes.items() if code != (2 if key[0] == "same" else 0)} == {}
    assert run(tmp_path, ARGV[subcommand], FakeRunner()) == 0  # once the first has ended, it may run again


def test_nn_in_other_letter_case_is_nn_and_two_spellings_of_another_repo_are_one_job(tmp_path, capsys):
    """Otherwise the same PR could be reviewed twice at once."""
    runner = FakeRunner()
    assert run(tmp_path, [*ARGV["claude_review"], "--repo", "nedsnodes/nn"], runner) == 0
    arguments = tool_args(runner)
    assert arguments[arguments.index("--repo") + 1 :] == ["nedsnodes/NN", "--repo-dir", str(find_tool_call(runner)[1]["cwd"])]

    inner = FakeRunner()

    class Outer(FakeRunner):
        def __call__(self, cmd, **kwargs):
            if "-m" in cmd:
                assert run(tmp_path, [*ARGV["claude_review"], "--repo", "nedsnodes/wiki"], inner) == 2
            return super().__call__(cmd, **kwargs)

    outer = Outer()
    assert run(tmp_path, [*ARGV["claude_review"], "--repo", "nedsnodes/Wiki"], outer) == 0
    assert "nedsnodes/Wiki" in tool_args(outer) and not any("-m" in cmd for cmd, _ in inner.calls)
    assert "is still going" in " ".join(json.loads(capsys.readouterr().out)["reasons"])


@pytest.mark.parametrize(
    ("subcommand", "limit_s"),
    [
        ("merge", 3300),  # when the launcher stops waiting: 600 seconds after it stopped the tool
        ("claude_review", 3600),
        ("codex_review", 3600),
        ("agy_review", 3600),
        ("run_reviews", 7500),
        ("review_replay", 3600),
        ("validate_app_keys", 300),
        ("store_agy_token", 300),
        ("store_codex_token", 300),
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
    if subcommand not in ("validate_app_keys", "store_agy_token", "store_codex_token"):  # these have no PR
        assert any(re.search(r"\bcheck\b.*\bPR\b", reason, re.IGNORECASE) for reason in output["reasons"]), output["reasons"]
    assert not any("remove" in cmd for cmd, _ in runner.calls) and len(find_checkouts(tmp_path)) == 1  # the tool may still use it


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
        assert run(tmp_path, ["claude_review", number], runner) == 0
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
        ["codex_review", "5", "--token-file", "x"],
        ["agy_review", "5", "--token-file", "x"],
        ["agy_review", "5", "--dry"],
        ["agy_review"],
        ["run_reviews"],
        ["run_reviews", "5", "--dry"],
        ["run_reviews", "5", "--token-file", "x"],
        ["store_agy_token", "5"],
        ["store_agy_token", "nn-agy"],
        ["store_agy_token", "--dry"],
        ["store_agy_token", "--token_file", "x"],
        ["store_agy_token", "--repo", "nedsnodes/NN"],
        ["store_codex_token", "nn-codex"],
        ["store_codex_token", "--dry"],
        ["store_codex_token", "--token_file", "x"],
        ["validate_agy_sign_in", "5"],
        ["validate_agy_sign_in", "--dry-run"],
        ["validate_agy_sign_in", "--repo", "nedsnodes/NN"],
        ["claude_review", "5", "--head", "a" * 40],
        [*ARGV["review_replay"], "--dry-run"],
        [*ARGV["review_replay"], "--effort", "extreme"],
        ["validate_app_keys", "--repo", "nedsnodes/NN"],
        ["merge", "5", "--repo", "wiki"],
        ["claude_review", "5", "--repo", "nedsnodes/"],
        ["claude_review", "5", "--repo", "nedsnodes/../wiki"],  # its clone would be outside the folder for clones
        ["claude_review", "5", "--repo", "nedsnodes/wiki/more"],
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
    assert run(tmp_path, [*ARGV["review_replay"], "--effort", level], runner) == 0
    assert level in " ".join(tool_args(runner))


@pytest.mark.parametrize("subcommand", ARGV)
def test_nothing_of_the_callers_environment_reaches_any_command(tmp_path, monkeypatch, subcommand):
    give_the_gate_review_logins(tmp_path)
    leave_an_old_token(tmp_path)
    for name in ("GH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "PYTHONPATH", "UV_INDEX_URL", "GIT_SSH_COMMAND", "SOME_VARIABLE"):
        monkeypatch.setenv(name, "of-the-caller")
    monkeypatch.setenv("PATH", "/of-the-caller")
    runner = FakeRunner()
    assert run(tmp_path, ARGV[subcommand], runner) == 0
    allowed = {"HOME", "USER", "LOGNAME", "PATH", "LANG", "GIT_TERMINAL_PROMPT"}
    for _, kwargs in runner.calls:
        assert set(kwargs["env"]) <= allowed and not any("of-the-caller" in value for value in kwargs["env"].values())


def test_the_help_of_run_reviews_says_that_agys_review_may_outlive_the_command(tmp_path, capsys):
    runner = FakeRunner()
    with pytest.raises(SystemExit) as exit_info:
        run(tmp_path, ["run_reviews", "--help"], runner)
    assert exit_info.value.code == 0 and runner.calls == []
    sentences = re.split(r"[.;]\s", " ".join(capsys.readouterr().out.split()))
    assert any(re.search(r"\bagy\b.*\bstill\b", sentence) for sentence in sentences), sentences


@pytest.mark.parametrize("subcommand", ["merge", "run_reviews", "validate_app_keys", "store_agy_token", "store_codex_token"])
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


def validate_agy_sign_in(home, capfd, runner, name="validate_agy_sign_in") -> tuple[int, dict, str]:
    """The exit code, the JSON, which must be all of stdout, and everything printed.

    When agy says that the sign-in doesn't work, or gives no answer, stderr must have its one line too.
    """
    capfd.readouterr()
    code = run(home, [name], runner, claude_login=False)
    captured = capfd.readouterr()
    output = json.loads(captured.out)
    assert output["tool"] == "merge_gate_launch"
    if output["output_state"] in ("not_signed_in", "step_malfunctioned"):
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
        ("", f"{UNREACHABLE}\n{REJECTED}\n", REJECTED),
        (f"checking\n{NOT_SIGNED_IN}\n", "", NOT_SIGNED_IN),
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
        (f"{UNREACHABLE}\n", "", UNREACHABLE),
        ("", f"{NOT_SIGNED_IN}\n{UNREACHABLE}\n", UNREACHABLE),
        (f"{NOT_SIGNED_IN}\n", f"{UNREACHABLE}\n", UNREACHABLE),
        ("", "not signed in\n", "not signed in"),
        ("", f"Warning: {NOT_SIGNED_IN}\n", f"Warning: {NOT_SIGNED_IN}"),
    ],
)
def test_an_agy_that_fails_with_any_other_last_line_gives_step_malfunctioned(tmp_path, capfd, stdout, stderr, reason):
    code, output, _ = validate_agy_sign_in(tmp_path, capfd, GateWithAgy(tmp_path, 1, stdout, stderr))
    assert (code, output["output_state"], output["reasons"]) == (2, "step_malfunctioned", [reason])


@pytest.mark.parametrize("failure", ["time-out", "missing"])
def test_an_agy_that_is_missing_or_hangs_is_an_error_that_shows_nothing_agy_printed(tmp_path, capfd, failure):
    texts = {"stdout": f"stdout for {EMAIL}\n", "stderr": f"stderr for {EMAIL}\n"}

    class SlowAgy(GateWithAgy):
        def __call__(self, cmd, **kwargs):
            raise subprocess.TimeoutExpired(cmd, 60, output=texts["stdout"], stderr=texts["stderr"])

    runner = SlowAgy(tmp_path)
    if failure == "missing":
        runner = GateWithAgy(tmp_path, **texts)
        runner.agy.unlink()
    code, output, printed = validate_agy_sign_in(tmp_path, capfd, runner)
    assert (code, output["output_state"]) == (2, "error") and output["reasons"]
    assert EMAIL not in printed and "stdout for" not in printed and "stderr for" not in printed


def test_only_one_agy_sign_in_check_runs_at_a_time_and_other_jobs_run_beside_it(tmp_path, capfd):
    give_the_gate_review_logins(tmp_path)
    codes = {}

    class Outer(GateWithAgy):
        def __call__(self, cmd, **kwargs):
            for name in ("validate_agy_sign_in", "validate-agy-sign-in"):
                inner = GateWithAgy(tmp_path)
                code, output, _ = validate_agy_sign_in(tmp_path, capfd, inner, name)
                assert (code, output["output_state"], inner.calls) == (2, "error", []) and "is still going" in " ".join(output["reasons"])
            codes.update({name: run(tmp_path, argv, FakeRunner()) for name, argv in ARGV.items()})
            capfd.readouterr()
            return super().__call__(cmd, **kwargs)

    assert validate_agy_sign_in(tmp_path, capfd, Outer(tmp_path))[0] == 0
    assert codes == dict.fromkeys(ARGV, 0)
    assert validate_agy_sign_in(tmp_path, capfd, GateWithAgy(tmp_path))[0] == 0  # once the first has ended, it may run again


def test_another_user_may_not_check_the_agy_sign_in(tmp_path, capfd):
    runner = GateWithAgy(tmp_path)
    assert run(tmp_path, ["validate_agy_sign_in"], runner, user="nedlern") == 2
    assert runner.calls == [] and json.loads(capfd.readouterr().out)["output_state"] == "error"


NEW_TOKEN = "fake-token-of-a-reviewer"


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


@pytest.mark.parametrize(
    ("subcommand", "ending", "exit_code"),
    [
        ("store_agy_token", "exit 0", 0),
        ("store_agy_token", "exit 1", 1),
        ("store_agy_token", "time-out", 2),
        ("store_agy_token", "sync fails", 2),
        ("store_codex_token", "exit 0", 0),
    ],
)
def test_a_token_on_stdin_goes_to_the_tool_that_stores_it_alone(tmp_path, capfd, token_on_stdin, subcommand, ending, exit_code):
    runner = StdinReader(ending)
    assert run(tmp_path, [subcommand], runner, claude_login=False) == exit_code
    names = [name for name, _ in runner.stdins]
    if ending == "sync fails":
        assert "tool" not in names
    else:
        # The launcher runs commands before the tool and, except after a time-out, after it.
        assert names.count("tool") == 1 and names[0] != "tool" and (names[-1] == "tool") == (ending == "time-out")
    assert {name: read for name, read in runner.stdins if read} == ({} if ending == "sync fails" else {"tool": f"{NEW_TOKEN}\n"})
    if ending != "time-out":
        assert_checkout_deleted(runner)
    captured = capfd.readouterr()
    assert NEW_TOKEN not in captured.out + captured.err
    for cmd, kwargs in runner.calls:
        assert NEW_TOKEN not in " ".join(map(str, cmd)) and not any(NEW_TOKEN in value for value in kwargs["env"].values())


@pytest.mark.parametrize(("subcommand", "account"), [("store_agy_token", "nn-agy"), ("store_codex_token", "nn-codex")])
@pytest.mark.parametrize("options", [[], ["--dry-run"]])
def test_a_token_is_stored_by_mains_tool_in_the_file_of_its_own_account(tmp_path, subcommand, account, options):
    runner = FakeRunner()
    assert run(tmp_path, [subcommand, *options], runner, claude_login=False) == 0
    module, *arguments = tool_args(runner)
    assert module.split(".")[-1] == "github_account_token_store"
    assert [argument for argument in arguments if argument == "--dry-run"] == options
    without_options = [argument for argument in arguments if argument != "--dry-run"]
    assert without_options == ["--token_file", str(tmp_path / f".config/{account}/github-token"), account]
    assert find_tool_call(runner)[1]["timeout"] == 300
    assert not (tmp_path / ".config" / account).exists()  # writing the file is the tool's job


# Runs the launcher with a tool that is a real process: LAUNCHER_RUN HOME TOOL ENDING SUBCOMMAND ...
LAUNCHER_RUN = '''
import os, signal, subprocess, sys, time
from pathlib import Path
from nn.design_to_main.merge.merge_gate.merge_gate_launch import run_merge_gate_launch

home, tool, ending, *argv = sys.argv[1:]
timers = []
signal.setitimer = lambda which, seconds, interval=0.0: timers.append((which, seconds)) or (0.0, 0.0)

def wait_for(name):
    while not Path(home, name).exists():
        time.sleep(0.01)

def reach_the_limit(timeout):
    """The time passes at once: the launcher's timer goes off, if it was set as promised."""
    if (timers, timeout) == ([(signal.ITIMER_REAL, 2700)], 2700 + 600):
        os.kill(os.getpid(), signal.SIGALRM)

def runner(cmd, **kwargs):
    if "-m" in cmd:
        given = {name: kwargs[name] for name in ("pass_fds", "start_new_session", "process_group", "preexec_fn") if name in kwargs}
        process = subprocess.Popen([sys.executable, "-c", tool, home, ending], **given)
        if ending == "time limit":
            wait_for("tool-started")
            if argv[0] == "merge":
                reach_the_limit(kwargs["timeout"])
                wait_for("tool-got-the-stop")
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        if ending == "stop at the limit":
            wait_for("tool-started")
            reach_the_limit(kwargs["timeout"])
        return subprocess.CompletedProcess(cmd, process.wait())
    if ending == "stop at the packages" and "sync" in cmd:
        os.kill(os.getpid(), signal.SIGTERM)
    if "remove" in cmd:
        if ending == "stop at the removal":
            os.kill(os.getpid(), signal.SIGTERM)
        Path(home, "checkout-removed").touch()
    return subprocess.CompletedProcess(cmd, 0, "", "")

sys.exit(run_merge_gate_launch(argv, runner=runner, user="nn-merge-gate", home=Path(home)))
'''

# On SIGTERM it takes a moment, as the merge tool does, prints how its own child ended, and exits with 7.
STOPPABLE_TOOL = """
import signal, subprocess, sys, time
from pathlib import Path
home, ending = sys.argv[1:]
child = subprocess.Popen(["sleep", "30"])

def stop(*_):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(0.3)
    print("its child ended with", child.wait(5), flush=True)
    sys.exit(7)

signal.signal(signal.SIGTERM, stop)
Path(home, "tool-started").touch()
if ending == "stop at the removal":
    child.terminate()
    stop()
time.sleep(30)
"""

# Ends once the test says so, whatever happens to the launcher.
LASTING_TOOL = """
import signal, sys, time
from pathlib import Path
home, _ = sys.argv[1:]
signal.signal(signal.SIGTERM, lambda *_: Path(home, "tool-got-the-stop").touch())
Path(home, "tool-started").touch()
deadline = time.monotonic() + 30
while not Path(home, "tool-may-end").exists() and time.monotonic() < deadline:
    time.sleep(0.02)
"""


@pytest.fixture
def start_launcher(tmp_path):
    """start_launcher(tool, ending, argv) starts the launcher in a session of its own, and returns once its tool runs."""
    (tmp_path / "NN").mkdir()
    sign_the_gate_in(tmp_path)
    processes = []

    def start(tool, ending, argv):
        command = [sys.executable, "-c", LAUNCHER_RUN, str(tmp_path), tool, ending, *argv]
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        processes.append(process)
        wait_until((tmp_path / "tool-started").exists)
        return process

    yield start
    for process in processes:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.communicate()


def wait_until(is_so):
    deadline = time.monotonic() + 15
    while not is_so():
        assert time.monotonic() < deadline, "it never happened"
        time.sleep(0.02)


def test_a_merge_that_is_stopped_before_its_tool_starts_never_starts_it(tmp_path):
    (tmp_path / "NN").mkdir()
    command = [sys.executable, "-c", LAUNCHER_RUN, str(tmp_path), LASTING_TOOL, "stop at the packages", "merge", "5"]
    ended = subprocess.run(command, check=False, capture_output=True, text=True, timeout=15, start_new_session=True)
    assert ended.returncode != 0 and ended.stdout == "", ended.stderr
    assert not (tmp_path / "tool-started").exists()


@pytest.mark.parametrize("ending", ["stop while the tool runs", "stop at the removal", "stop at the limit"])
def test_a_stopped_merge_ends_its_tool_and_reports_what_the_tool_said(tmp_path, start_launcher, ending):
    process = start_launcher(STOPPABLE_TOOL, ending, ["merge", "5"])
    if ending == "stop while the tool runs":
        process.send_signal(signal.SIGTERM)
        time.sleep(0.1)
        process.send_signal(signal.SIGTERM)  # changes nothing
    stdout, stderr = process.communicate(timeout=15)
    assert (process.returncode, stdout) == (7, f"its child ended with {-signal.SIGTERM}\n"), stderr
    assert (tmp_path / "checkout-removed").exists()


@pytest.mark.parametrize(
    ("argv", "again", "ending"),
    [
        (["claude_review", "5"], ["review", "5"], "stopped"),
        (["run_reviews", "5"], ["run_reviews", "5"], "stopped"),
        (["merge", "5"], ["merge", "5"], "killed"),
        (["claude_review", "5"], ["claude_review", "5"], "time limit"),
        (["merge", "5"], ["merge", "5"], "time limit"),
    ],
)
def test_a_job_cannot_start_again_until_the_tool_of_a_launcher_that_is_gone_has_ended(tmp_path, capsys, start_launcher, argv, again, ending):
    process = start_launcher(LASTING_TOOL, ending, argv)
    if ending != "time limit":
        process.send_signal(signal.SIGTERM if ending == "stopped" else signal.SIGKILL)
    assert process.wait(timeout=15) != 0
    [checkout] = find_checkouts(tmp_path)
    assert run(tmp_path, ["validate_app_keys"], FakeRunner()) == 0
    assert checkout.exists()  # its tool still runs
    runner = FakeRunner()
    assert run(tmp_path, again, runner) == 2
    assert "is still going" in " ".join(json.loads(capsys.readouterr().out)["reasons"])
    assert not any("-m" in cmd for cmd, _ in runner.calls)
    (tmp_path / "tool-may-end").touch()
    wait_until(lambda: run(tmp_path, again, FakeRunner()) == 0 and not checkout.exists())
    stdout, stderr = process.communicate(timeout=15)  # only now, because the tool had the same stdout
    if ending == "time limit":
        output = json.loads(stdout)
        assert (process.returncode, output["output_state"]) == (2, "error"), stderr
        assert any(re.search(r"\bcheck\b.*\bPR\b", reason, re.IGNORECASE) for reason in output["reasons"]), output["reasons"]
