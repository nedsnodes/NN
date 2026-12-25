"""Runs the installed hooks through real git, in scratch repos laid out like ~/NN and ~/NN-worktrees."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from nn.design_to_main.git_and_github.git_hooks_install import git_hook_check
from nn.design_to_main.git_and_github.git_hooks_install.git_hooks_install import CHECK_PATH_IN_REPO, HOOK_NAMES, run_git_hooks_install_cli

AGENT = "tools_manager"


class Machine:
    """A home folder with NN on main, its bare origin, and one agent's worktree on a branch."""

    def __init__(self, home: Path):
        self.home, self.nn, self.origin = home, home / "NN", home / "origin.git"
        self.worktree = home / "NN-worktrees" / AGENT
        self.git(home, "init", "-q", "--bare", str(self.origin))
        self.git(home, "init", "-q", str(self.nn))
        self.git(self.nn, "remote", "add", "origin", str(self.origin))
        check = self.nn / CHECK_PATH_IN_REPO
        check.parent.mkdir(parents=True)
        shutil.copy(git_hook_check.__file__, check)
        (self.nn / "f").write_text("0\n")
        self.git(self.nn, "add", ".")
        self.git(self.nn, "commit", "-qm", "first")
        self.git(self.nn, "push", "-q", "origin", "main")
        self.git(self.nn, "worktree", "add", "-q", "-b", f"{AGENT}/task", str(self.worktree))

    def git(self, cwd: Path, *arguments: str, agent: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
        environment = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "CLAUDE"))}
        environment |= {"HOME": str(self.home), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_EDITOR": "true"}
        for role in ("AUTHOR", "COMMITTER"):
            environment |= {f"GIT_{role}_NAME": "t", f"GIT_{role}_EMAIL": "t@example.invalid"}
        if agent:
            environment[git_hook_check.AGENT_NAME_VARIABLE] = agent
        done = subprocess.run(["git", "-c", "init.defaultBranch=main", *arguments], cwd=cwd, env=environment, capture_output=True, text=True, check=False)
        assert done.returncode == 0 or not check, done.stderr
        return done

    def commit(self, cwd: Path, text: str, *options: str, agent: str | None = AGENT, check: bool = True) -> subprocess.CompletedProcess:
        (cwd / "f").write_text(text + "\n")
        return self.git(cwd, "commit", "-qam", text, *options, agent=agent, check=check)

    def push(self, *arguments: str, agent: str | None = AGENT, check: bool = True, cwd: Path | None = None) -> subprocess.CompletedProcess:
        return self.git(cwd or self.worktree, "push", *arguments, agent=agent, check=check)

    def remote_head(self, branch: str = f"{AGENT}/task") -> str:
        return self.git(self.origin, "rev-parse", branch).stdout.strip()


@pytest.fixture
def machine(tmp_path: Path, capsys) -> Machine:
    machine = Machine(tmp_path)
    assert run_git_hooks_install_cli(["--repo", str(machine.nn)]) == 0
    capsys.readouterr()
    return machine


def refused(done: subprocess.CompletedProcess, *lines: str) -> None:
    assert done.returncode != 0
    assert "refused by NN's" in done.stderr
    for line in lines:
        assert line in done.stderr


def run_advice(machine: Machine, stderr: str) -> None:
    """Run the refusal's own indented git commands, as an agent would."""
    commands = [line.strip() for line in stderr.splitlines() if line.startswith("  git ")]
    assert commands
    for command in commands:
        done = subprocess.run(
            ["bash", "-c", command],
            cwd=machine.worktree,
            env={**os.environ, "HOME": str(machine.home), "GIT_EDITOR": "true", git_hook_check.AGENT_NAME_VARIABLE: AGENT}
            | {f"GIT_{role}_{key}": "t@example.invalid" for role in ("AUTHOR", "COMMITTER") for key in ("NAME", "EMAIL")},
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode == 0, (command, done.stderr)


# Commits


def test_commit_in_the_shared_checkout_is_refused(machine):
    done = machine.commit(machine.nn, "x", check=False)  # commit -a, whose staging git discards when the hook refuses
    refused(done, "stays on main", f"on a branch named {AGENT}/TASK")
    move, clear = (line.partition(": ")[2] for line in done.stderr.splitlines()[-2:])
    subprocess.run(["bash", "-c", f"set -o pipefail; {move} && {clear.replace('FILES', 'f')}"], check=True)
    assert (machine.worktree / "f").read_text() == "x\n"
    assert (machine.nn / "f").read_text() == "0\n"


def test_merge_commit_in_the_shared_checkout_is_refused(machine):
    machine.commit(machine.worktree, "x")
    refused(machine.git(machine.nn, "merge", "--no-ff", "--no-edit", f"{AGENT}/task", check=False), f"git -C {machine.nn} merge --abort")
    machine.git(machine.nn, "merge", "--abort")


def test_fast_forward_of_the_shared_checkout_goes_through(machine):
    machine.commit(machine.worktree, "x")
    machine.git(machine.nn, "merge", "--ff-only", f"{AGENT}/task")


@pytest.mark.parametrize("agent", [AGENT, "tools-manager", None])
def test_commit_on_own_branch_goes_through(machine, agent):
    machine.commit(machine.worktree, "x", agent=agent)


@pytest.mark.parametrize("agent", [AGENT, None])
@pytest.mark.parametrize("task", ["tables-wrap", "297-fix"])
def test_commit_in_own_side_worktree_with_the_old_spelling_goes_through(machine, agent, task):
    side = machine.home / "NN-worktrees" / f"tools-manager-{task}"
    machine.git(machine.nn, "worktree", "add", "-q", "-b", f"tools-manager/{task}", str(side))
    machine.commit(side, "x", agent=agent)


def test_commit_on_another_agents_branch_is_refused(machine):
    machine.git(machine.worktree, "switch", "-qc", "pia_manager/task")
    refused(machine.commit(machine.worktree, "x", check=False), f"belongs to pia_manager, but you are {AGENT}", "SendMessage")


def test_commit_in_another_agents_worktree_is_refused_even_on_ones_own_branch(machine):
    machine.git(machine.worktree, "switch", "-qc", "pia_manager/task")
    done = machine.commit(machine.worktree, "x", agent="pia_manager", check=False)
    refused(done, "another agent's worktree, and you are pia_manager", "NN-worktrees/pia_manager")


def test_a_numbered_agents_worktree_is_another_agents(machine):
    helper = machine.home / "NN-worktrees" / f"{AGENT}_2"
    machine.git(machine.nn, "worktree", "add", "-q", "-b", f"{AGENT}/x", str(helper))
    refused(machine.commit(helper, "x", check=False), "another agent's worktree")
    machine.git(helper, "branch", "--move", f"{AGENT}/x", f"{AGENT}_2/x")
    machine.commit(helper, "x", agent=f"{AGENT}_2")


def test_without_an_agent_name_the_folder_says_whose_branch_it_must_be(machine):
    machine.git(machine.worktree, "switch", "-qc", "pia_manager/task")
    refused(machine.commit(machine.worktree, "x", agent=None, check=False), "belongs to pia_manager", "another agent's worktree")


def test_commit_on_a_detached_head_is_refused_and_its_advice_works(machine):
    machine.git(machine.worktree, "switch", "-q", "--detach")
    refused(machine.commit(machine.worktree, "x", check=False), f"git switch --create {AGENT}/TASK")
    machine.git(machine.worktree, "switch", "--create", f"{AGENT}/other")
    machine.commit(machine.worktree, "x")


def test_commit_on_a_detached_head_in_a_scratch_worktree_goes_through(machine):
    scratch = machine.home / "scratch"
    machine.git(machine.nn, "worktree", "add", "-q", "--detach", str(scratch))
    machine.commit(scratch, "x")


def test_commit_on_a_branch_without_an_agent_is_refused_and_its_advice_works(machine):
    machine.git(machine.worktree, "switch", "-qc", "fix")
    refused(machine.commit(machine.worktree, "x", check=False), f"git branch --move fix {AGENT}/TASK")
    machine.git(machine.worktree, "branch", "--move", "fix", f"{AGENT}/fix")
    machine.commit(machine.worktree, "x")


def test_rebasing_unpushed_commits_over_a_conflict_goes_through(machine):
    machine.commit(machine.worktree, "mine")
    machine.git(machine.worktree, "switch", "-qc", f"{AGENT}/base", "main")
    machine.commit(machine.worktree, "base")
    machine.git(machine.worktree, "switch", "-q", f"{AGENT}/task")
    assert machine.git(machine.worktree, "rebase", f"{AGENT}/base", agent=AGENT, check=False).returncode != 0
    (machine.worktree / "f").write_text("both\n")
    machine.git(machine.worktree, "add", "f")
    machine.git(machine.worktree, "rebase", "--continue", agent=AGENT)


# Pushes


def test_new_branch_new_commits_and_deletion_go_through(machine):
    machine.commit(machine.worktree, "x")
    machine.push("origin", f"{AGENT}/task")
    machine.commit(machine.worktree, "y")
    machine.push("origin", f"{AGENT}/task")
    machine.push("origin", "--delete", f"{AGENT}/task", agent="pia_manager")


@pytest.mark.parametrize("refspec", [f"{AGENT}/task", "HEAD", f"HEAD:{AGENT}/task"])
@pytest.mark.parametrize("how", ["--force", "-f", "--force-with-lease"])
def test_push_after_an_amend_is_refused_and_its_advice_keeps_the_files(machine, how, refspec):
    machine.commit(machine.worktree, "x")
    machine.push("origin", f"{AGENT}/task")
    pushed = machine.remote_head()
    machine.commit(machine.worktree, "y", "--amend")
    done = machine.push(how, "origin", refspec, check=False)
    refused(done, "drop commits already pushed", "never rewritten")
    assert machine.remote_head() == pushed
    run_advice(machine, done.stderr)
    assert machine.git(machine.origin, "show", f"{AGENT}/task:f").stdout == "y\n"
    machine.git(machine.origin, "merge-base", "--is-ancestor", pushed, f"{AGENT}/task")


def test_git_itself_rejects_a_plain_push_after_an_amend(machine):
    machine.commit(machine.worktree, "x")
    machine.push("origin", f"{AGENT}/task")
    machine.commit(machine.worktree, "y", "--amend")
    done = machine.push("origin", f"{AGENT}/task", check=False)
    assert done.returncode != 0 and "[rejected]" in done.stderr


def test_forced_refspec_is_refused(machine):
    machine.commit(machine.worktree, "x")
    machine.push("origin", f"{AGENT}/task")
    machine.commit(machine.worktree, "y", "--amend")
    refused(machine.push("origin", f"+{AGENT}/task", check=False), "drop commits already pushed")


def test_push_after_a_rebase_is_refused_and_its_advice_leaves_only_own_changes_in_the_pr(machine):
    (machine.worktree / "mine").write_text("mine\n")
    machine.git(machine.worktree, "add", "mine")
    machine.git(machine.worktree, "commit", "-qm", "mine", agent=AGENT)
    machine.push("origin", f"{AGENT}/task")
    machine.git(machine.worktree, "switch", "-qc", f"{AGENT}/for-main", "main")
    machine.commit(machine.worktree, "main moved")
    machine.push("origin", "HEAD:main")
    machine.git(machine.worktree, "switch", "-q", f"{AGENT}/task")
    machine.git(machine.worktree, "rebase", "-q", "origin/main", agent=AGENT)
    done = machine.push("--force", "origin", f"{AGENT}/task", check=False)
    refused(done, "drop commits already pushed")
    run_advice(machine, done.stderr)
    assert machine.git(machine.origin, "diff", "--name-only", f"main...{AGENT}/task").stdout.split() == ["mine"]


def test_push_over_commits_never_fetched_is_refused_and_its_advice_keeps_them(machine):
    machine.commit(machine.worktree, "x")
    machine.push("origin", f"{AGENT}/task")
    other = machine.home / "other"
    machine.git(machine.home, "clone", "-q", "--branch", f"{AGENT}/task", str(machine.origin), str(other))
    (other / "theirs").write_text("theirs\n")
    machine.git(other, "add", "theirs")
    machine.git(other, "commit", "-qm", "theirs")
    machine.git(other, "push", "-q")
    theirs = machine.remote_head()
    machine.commit(machine.worktree, "y z")
    no_branch = machine.push("origin", f"{AGENT}/task^{{/y z}}:refs/heads/{AGENT}/task", check=False)
    refused(no_branch, "what you are pushing doesn't have", f"git switch --create {AGENT}/TASK", f"git push origin {AGENT}/TASK:{AGENT}/task")
    done = machine.push("--force", "origin", f"{AGENT}/task", check=False)
    refused(done, f"has commits, up to {theirs[:10]}, that {AGENT}/task doesn't have", f"on {AGENT}/task")
    run_advice(machine, done.stderr)
    machine.git(machine.origin, "merge-base", "--is-ancestor", theirs, f"{AGENT}/task")


def test_push_to_another_agents_branch_is_refused(machine):
    machine.commit(machine.worktree, "x")
    refused(machine.push("origin", f"{AGENT}/task", agent="pia_manager", check=False), f"belongs to {AGENT}", "refs/heads/pia_manager/TASK")


# When the check can't run


def test_a_crashing_check_lets_git_go_on_and_says_so(machine, monkeypatch, capsys):
    def crash(*_):
        raise RuntimeError("boom")

    monkeypatch.setattr(git_hook_check, "commit_refusal", crash)
    monkeypatch.setattr("sys.argv", ["git_hook_check.py", "pre-commit"])
    assert git_hook_check.main() == 0
    assert "nothing was checked" in capsys.readouterr().err


def test_a_check_that_cannot_start_lets_git_go_on(machine):
    (machine.nn / CHECK_PATH_IN_REPO).write_text("not python (\n")
    done = machine.commit(machine.worktree, "x")
    assert "SyntaxError" in done.stderr
    machine.push("origin", f"{AGENT}/task")


def test_a_missing_check_lets_git_go_on(machine):
    (machine.nn / CHECK_PATH_IN_REPO).unlink()
    machine.commit(machine.nn, "x")


# The installer


def test_install_twice_changes_nothing(machine, capsys):
    assert run_git_hooks_install_cli(["--repo", str(machine.nn)]) == 0
    assert json.loads(capsys.readouterr().out)["changed"] is False


def test_dry_run_writes_nothing(tmp_path, capsys):
    machine = Machine(tmp_path)
    assert run_git_hooks_install_cli(["--repo", str(machine.worktree), "--dry-run"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["changed"] and result["dry_run"] and len(result["written"]) == len(HOOK_NAMES)
    assert not any((machine.nn / ".git/hooks" / hook).exists() for hook in HOOK_NAMES)


def test_another_programs_hook_is_kept(tmp_path, capsys):
    machine = Machine(tmp_path)
    hook = machine.nn / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 0\n")
    assert run_git_hooks_install_cli(["--repo", str(machine.nn)]) == 1
    assert str(hook) in json.loads(capsys.readouterr().out)["reasons"][0]
    assert hook.read_text() == "#!/bin/sh\nexit 0\n"
    assert not (machine.nn / ".git/hooks/pre-push").exists()


def test_a_hooks_path_setting_blocks_the_install(tmp_path, capsys):
    machine = Machine(tmp_path)
    machine.git(machine.nn, "config", "core.hooksPath", "elsewhere")
    assert run_git_hooks_install_cli(["--repo", str(machine.nn)]) == 1
    assert "core.hooksPath" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_not_a_repo_is_an_error(tmp_path, capsys):
    assert run_git_hooks_install_cli(["--repo", str(tmp_path)]) == 2
    assert json.loads(capsys.readouterr().out)["output_state"] == "error"
