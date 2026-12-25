"""Sections 1 and 2 of git_and_github__contract, with the real git in scratch repos laid out like ~/NN and ~/NN-worktrees."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from nn.design_to_main.git_and_github.git_hooks_install.git_hooks_install import install_git_hooks, run_git_hooks_install_cli
from nn.design_to_main.git_and_github.tests.scratch_repo_copy__common import copy_scratch_repos

ME, OTHER = "tools_manager", "pia_manager"
SESSION_NAME = "CLAUDE_REMOTE_CONTROL_SESSION_NAME_PREFIX"
MODULE = "nn.design_to_main.git_and_github.git_hooks_install"
FOLDER = Path(__file__).parents[1]
CHECK = "src/nn/design_to_main/git_and_github/git_hooks_install/git_hook_check.py"
HOOKS = ("pre-commit", "pre-merge-commit", "pre-push")
OURS = "Written by nn.design_to_main.git_and_github.git_hooks_install"
FOREIGN = "#!/bin/sh\nexit 0\n"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch, tmp_path):
    """No Git settings, session name or home folder of the machine that runs the tests."""
    for key in [key for key in os.environ if key.startswith(("GIT_", "CLAUDE"))]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_EDITOR", "true")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "t")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "t@example.invalid")


class Machine:
    """A home folder with a shared checkout on main, its bare origin, and one agent's worktree on a branch."""

    def __init__(self, home: Path, shared: str = "NN"):
        self.home, self.nn, self.origin = home, home / shared, home / "origin.git"
        self.hooks, self.worktree = self.nn / ".git/hooks", home / "NN-worktrees" / ME

    def build(self) -> None:
        self.git(self.home, "init", "-q", "--template=", "--bare", "-b", "main", str(self.origin))
        self.git(self.home, "init", "-q", "--template=", "-b", "main", str(self.nn))
        self.git(self.nn, "remote", "add", "origin", str(self.origin))
        (self.nn / CHECK).parent.mkdir(parents=True)
        shutil.copy(FOLDER / "git_hook_check.py", self.nn / CHECK)
        (self.nn / "f").write_text("0\n")
        self.git(self.nn, "add", ".")
        self.git(self.nn, "commit", "-qm", "first")
        self.git(self.nn, "push", "-q", "origin", "main")
        self.add_worktree(f"NN-worktrees/{ME}", f"{ME}/task")

    def git(self, cwd: Path, *arguments: str, agent: str | None = None, check: bool = True, **environment: str) -> subprocess.CompletedProcess:
        environment = {**os.environ, **environment} | ({SESSION_NAME: agent} if agent is not None else {})
        done = subprocess.run(["git", *arguments], cwd=cwd, env=environment, capture_output=True, text=True, check=False)
        assert done.returncode == 0 or not check, done.stderr
        return done

    def add_worktree(self, path: str, branch: str | None, start: str = "main") -> Path:
        self.git(self.nn, "worktree", "add", "-q", *(["-b", branch] if branch else ["--detach"]), str(self.home / path), start)
        return self.home / path

    def commit(self, cwd: Path, text: str = "x", *options: str, agent: str | None = ME, check: bool = True, **environment: str) -> subprocess.CompletedProcess:
        (cwd / "f").write_text(text + "\n")
        return self.git(cwd, "commit", "-qam", text, *options, agent=agent, check=check, **environment)

    def push(self, *arguments: str, agent: str | None = ME, check: bool = True, cwd: Path | None = None) -> subprocess.CompletedProcess:
        return self.git(cwd or self.worktree, "push", "origin", *arguments, agent=agent, check=check)

    def remote(self, ref: str = f"{ME}/task") -> str:
        return self.git(self.origin, "rev-parse", "--verify", "-q", ref, check=False).stdout.strip()

    def remote_has(self, commit: str, branch: str = f"{ME}/task") -> bool:
        return self.git(self.origin, "merge-base", "--is-ancestor", commit, branch, check=False).returncode == 0

    def head(self, cwd: Path) -> str:
        return self.git(cwd, "rev-parse", "HEAD").stdout.strip()


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    """Where the first test that needs a machine builds the one that every test gets a copy of."""
    return tmp_path_factory.mktemp("built")


@pytest.fixture
def bare_machine(tmp_path, built) -> Machine:
    """No hooks yet."""
    if not any(built.iterdir()):
        Machine(built).build()
    copy_scratch_repos(built, tmp_path)
    return Machine(tmp_path)


@pytest.fixture
def machine(bare_machine) -> Machine:
    install_git_hooks(bare_machine.nn, dry_run=False)
    return bare_machine


def install(capsys, *arguments: str) -> tuple[int, dict]:
    capsys.readouterr()
    code = run_git_hooks_install_cli([str(argument) for argument in arguments])
    printed = capsys.readouterr()
    result = json.loads(printed.out)
    assert isinstance(result["reasons"], list) and "Traceback" not in printed.err
    if code:
        assert result["reasons"] and printed.err
    return code, result


def snapshot(folder: Path) -> dict[str, tuple[int, bytes]]:
    return {str(path.relative_to(folder)): (path.stat().st_mode, path.read_bytes()) for path in folder.rglob("*") if path.is_file()}


# The installer


def test_missing_hooks_are_installed_and_nothing_else_changes(bare_machine, capsys):
    before = snapshot(bare_machine.home)
    code, result = install(capsys, "--repo", bare_machine.nn)
    assert (code, result["output_state"], result["changed"], result["dry_run"]) == (0, "installed", True, False)
    assert sorted(result["written"]) == sorted(str(bare_machine.hooks / hook) for hook in HOOKS)
    after = snapshot(bare_machine.home)
    assert {path for path in after if after[path] != before.get(path)} == {f"NN/.git/hooks/{hook}" for hook in HOOKS}
    assert before.keys() <= after.keys()
    for hook in HOOKS:
        assert os.access(bare_machine.hooks / hook, os.X_OK) and OURS in (bare_machine.hooks / hook).read_text()


def test_right_hooks_are_left_alone(machine, capsys):
    before = snapshot(machine.home)
    code, result = install(capsys, "--repo", machine.nn)
    assert (code, result["output_state"], result["changed"], result["written"]) == (0, "installed", False, [])
    assert snapshot(machine.home) == before


@pytest.mark.parametrize("hook", HOOKS)
@pytest.mark.parametrize("fault", ["missing", "out of date", "not executable"])
def test_a_hook_that_is_not_right_is_put_right(machine, capsys, hook, fault):
    path = machine.hooks / hook
    right = (path.stat().st_mode, path.read_bytes())
    if fault == "missing":
        path.unlink()
    elif fault == "out of date":
        path.write_text(f"#!/bin/sh\n# {OURS}\nexit 0\n")
    else:
        path.chmod(0o644)
    code, result = install(capsys, "--repo", machine.nn)
    assert (code, result["output_state"], result["changed"], result["written"]) == (0, "installed", True, [str(path)])
    assert (path.stat().st_mode, path.read_bytes()) == right


@pytest.mark.parametrize("hook", HOOKS)
@pytest.mark.parametrize("others", ["missing", "right"])
@pytest.mark.parametrize("options", [[], ["--dry-run"]])
def test_another_programs_hook_blocks_the_install_and_nothing_is_written(bare_machine, capsys, hook, others, options):
    if others == "right":
        install_git_hooks(bare_machine.nn, dry_run=False)
    bare_machine.hooks.mkdir(exist_ok=True)
    (bare_machine.hooks / hook).write_text(FOREIGN)
    before = snapshot(bare_machine.home)
    code, result = install(capsys, "--repo", bare_machine.nn, *options)
    assert (code, result["output_state"], result["changed"], result["written"]) == (1, "blocked", False, [])
    assert snapshot(bare_machine.home) == before


@pytest.mark.parametrize("scope", ["--local", "--global"])
@pytest.mark.parametrize("value", ["elsewhere", ".git/hooks"])
def test_a_hooks_path_setting_blocks_the_install(bare_machine, capsys, scope, value):
    bare_machine.git(bare_machine.nn, "config", scope, "core.hooksPath", value)
    code, result = install(capsys, "--repo", bare_machine.nn)
    assert (code, result["output_state"], result["changed"]) == (1, "blocked", False)
    assert not bare_machine.hooks.exists()


def test_a_dry_run_gives_the_result_but_writes_nothing(bare_machine, capsys):
    before = snapshot(bare_machine.home)
    code, result = install(capsys, "--repo", bare_machine.nn, "--dry-run")
    assert (code, result["output_state"], result["changed"], result["dry_run"]) == (0, "installed", True, True)
    assert sorted(result["written"]) == sorted(str(bare_machine.hooks / hook) for hook in HOOKS)
    assert snapshot(bare_machine.home) == before and not bare_machine.hooks.exists()


def test_a_worktree_may_be_given_instead_of_the_main_checkout(bare_machine, capsys):
    assert install(capsys, "--repo", bare_machine.worktree)[0] == 0
    assert all((bare_machine.hooks / hook).exists() for hook in HOOKS)


def test_the_install_does_not_need_the_check_file(bare_machine, capsys):
    (bare_machine.nn / CHECK).unlink()
    assert install(capsys, "--repo", bare_machine.nn)[0] == 0


def test_not_a_git_checkout_is_an_error(tmp_path, capsys):
    code, result = install(capsys, "--repo", tmp_path)
    assert (code, result["output_state"], result["changed"]) == (2, "error", False)


def test_a_hook_that_cannot_be_written_is_an_error(bare_machine, capsys):
    bare_machine.hooks.write_text("a file where the hooks folder should be")
    code, result = install(capsys, "--repo", bare_machine.nn)
    assert (code, result["output_state"]) == (2, "error")


def test_without_git_it_is_an_error(bare_machine, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    code, result = install(capsys, "--repo", bare_machine.nn)
    assert (code, result["output_state"]) == (2, "error")


def test_the_function_returns_the_output_object(bare_machine, capsys):
    assert install_git_hooks(bare_machine.nn, dry_run=True) == install(capsys, "--repo", bare_machine.nn, "--dry-run")[1]


@pytest.mark.parametrize(("arguments", "code"), [(["--unknown"], 2), (["--repo"], 2), (["extra"], 2), (["--help"], 0)])
def test_a_bad_argument_and_help_print_no_json(capsys, arguments, code):
    with pytest.raises(SystemExit) as stopped:
        run_git_hooks_install_cli(arguments)
    printed = capsys.readouterr()
    assert stopped.value.code == code
    if code:
        assert "usage" in printed.err and printed.out == ""


def test_the_command_installs_into_the_home_folders_nn_by_default(bare_machine):
    done = subprocess.run([sys.executable, "-m", MODULE], cwd=bare_machine.home, capture_output=True, text=True, check=False)
    assert done.returncode == 0 and json.loads(done.stdout)["output_state"] == "installed"
    assert all((bare_machine.hooks / hook).exists() for hook in HOOKS)


def test_running_the_file_itself_says_how_to_run_it():
    done = subprocess.run([sys.executable, str(FOLDER / "git_hooks_install.py")], capture_output=True, text=True, check=False)
    assert done.returncode == 2 and MODULE in done.stdout + done.stderr


# Commits


def refused(done: subprocess.CompletedProcess, hook: str) -> bool:
    lines = [line for line in done.stderr.splitlines() if line.startswith("git_hook_check: refused by NN's ")]
    assert bool(lines) == (done.returncode != 0), done.stderr
    assert all(line.startswith(f"git_hook_check: refused by NN's {hook} hook:") for line in lines)
    return bool(lines)


# Whether a commit is refused with the session name ME, and with none.
@pytest.mark.parametrize(
    ("path", "branch", "with_name", "without_name"),
    [
        (f"NN-worktrees/{ME}-x", f"{ME}/a", False, False),
        (f"NN-worktrees/{ME}-x", f"{ME}/a/b", False, False),
        (f"NN-worktrees/{ME}-x", "tools-manager/a", False, False),
        ("NN-worktrees/tools-manager-x", f"{ME}/a", False, False),
        (f"NN-worktrees/{ME}-86-hook", f"{ME}/a", False, False),
        (f"NN-worktrees/{ME}-x", f"{OTHER}/a", True, True),
        (f"NN-worktrees/{ME}-x", f"{ME}_2/a", True, True),
        (f"NN-worktrees/{ME}-x", "fix", True, True),
        (f"NN-worktrees/{ME}-x", None, True, True),
        (f"NN-worktrees/{OTHER}", f"{ME}/a", True, True),
        (f"NN-worktrees/{OTHER}", f"{OTHER}/a", True, False),
        (f"NN-worktrees/{OTHER}", "fix", True, True),
        (f"NN-worktrees/{OTHER}", None, True, True),
        (f"NN-worktrees/{ME}_2", f"{ME}/a", True, True),
        (f"NN-worktrees/{ME}_2", f"{ME}_2/a", True, False),
        ("scratch", f"{ME}/a", False, False),
        ("scratch", "tools-manager/a", False, False),
        ("scratch", f"{OTHER}/a", True, False),
        ("scratch", "fix", True, False),
        ("scratch", None, False, False),
    ],
)
def test_who_may_commit_where(machine, path, branch, with_name, without_name):
    worktree = machine.add_worktree(path, branch)
    for text, agent, expected in (("one", ME, with_name), ("two", None, without_name)):
        before = machine.head(worktree)
        assert refused(machine.commit(worktree, text, agent=agent, check=False), "pre-commit") is expected, agent
        assert (machine.head(worktree) == before) is expected
        assert (worktree / "f").read_text() == text + "\n"


def test_an_empty_session_name_counts_as_none(machine):
    worktree = machine.add_worktree(f"NN-worktrees/{OTHER}", f"{OTHER}/a")
    machine.commit(worktree, agent="")
    machine.git(worktree, "switch", "-qc", "fix")
    assert refused(machine.commit(worktree, "y", agent="", check=False), "pre-commit")


def test_a_numbered_agent_may_not_commit_in_the_worktree_of_the_agent_without_the_number(machine):
    assert refused(machine.commit(machine.worktree, agent=f"{ME}_2", check=False), "pre-commit")


@pytest.mark.parametrize("agent", [ME, "nn-leader", None])
def test_nobody_commits_in_the_shared_checkout(machine, agent):
    before = machine.head(machine.nn)
    assert refused(machine.commit(machine.nn, agent=agent, check=False), "pre-commit")
    machine.git(machine.nn, "restore", "--staged", "--worktree", "f")
    machine.git(machine.nn, "switch", "-q", "--detach")
    assert refused(machine.commit(machine.nn, agent=agent, check=False), "pre-commit")
    assert machine.head(machine.nn) == before


def test_the_shared_checkout_is_the_main_checkout_of_whatever_repo_the_hooks_are_in(tmp_path):
    machine = Machine(tmp_path, shared="another-repo")
    machine.build()
    install_git_hooks(machine.nn, dry_run=False)
    assert refused(machine.commit(machine.nn, check=False), "pre-commit")
    machine.commit(machine.worktree)


@pytest.mark.parametrize("agent", [ME, None])
def test_a_merge_commit_follows_the_same_rules_and_a_fast_forward_goes_through(machine, agent):
    machine.commit(machine.worktree)
    before = machine.head(machine.nn)
    assert refused(machine.git(machine.nn, "merge", "--no-ff", "--no-edit", f"{ME}/task", agent=agent, check=False), "pre-merge-commit")
    assert machine.head(machine.nn) == before
    machine.git(machine.nn, "merge", "--abort")
    machine.git(machine.nn, "merge", "--ff-only", f"{ME}/task", agent=agent)
    assert machine.head(machine.nn) == machine.head(machine.worktree)
    machine.git(machine.worktree, "switch", "-qc", f"{ME}/next", "HEAD~1")
    machine.git(machine.worktree, "merge", "-q", "--no-ff", "--no-edit", f"{ME}/task", agent=agent)


@pytest.mark.parametrize("where", ["own worktree", "shared checkout"])
@pytest.mark.parametrize("agent", [ME, None])
def test_a_commit_while_a_rebase_is_under_way_goes_through(machine, where, agent):
    machine.git(machine.worktree, "switch", "-qc", f"{ME}/base")
    machine.commit(machine.worktree, "base")
    machine.git(machine.worktree, "switch", "-qc", f"{ME}/mine", "main")
    machine.commit(machine.worktree, "mine")
    place = machine.worktree
    if where == "shared checkout":
        machine.git(machine.worktree, "switch", "-q", "--detach")
        machine.git(machine.nn, "switch", "-q", f"{ME}/mine")
        place = machine.nn
    assert machine.git(place, "rebase", f"{ME}/base", agent=agent, check=False).returncode != 0
    (place / "f").write_text("both\n")
    machine.git(place, "commit", "-qam", "both", agent=agent)
    machine.git(place, "rebase", "--continue", agent=agent)
    assert machine.git(place, "show", f"{ME}/mine:f").stdout == "both\n"


# What a refused commit says to do


def run_step(machine: Machine, done: subprocess.CompletedProcess, pattern: str, cwd: Path, **words: str) -> None:
    """Run the one command of a refusal that matches pattern, with its words to fill in replaced."""
    [command] = re.findall(pattern, done.stderr)
    for word, value in words.items():
        command = command.replace(word, value)
    subprocess.run(["bash", "-c", f"set -o pipefail; {command}"], cwd=cwd, env={**os.environ, SESSION_NAME: ME}, check=True, capture_output=True)


def test_the_refusal_in_the_shared_checkout_moves_the_changes_to_the_agents_worktree(machine):
    (machine.nn / "gone").write_text("x\n")
    machine.git(machine.nn, "add", "gone")
    machine.git(machine.nn, "commit", "-qm", "gone", "--no-verify")
    machine.git(machine.worktree, "merge", "-q", "--ff-only", "main")
    (machine.nn / "gone").unlink()
    (machine.nn / "f").write_text("changed\n")
    (machine.nn / "new").write_text("new\n")
    (machine.nn / "binary").write_bytes(bytes(range(256)))
    machine.git(machine.nn, "add", "-A")
    done = machine.git(machine.nn, "commit", "-qm", "x", agent=ME, check=False)
    assert refused(done, "pre-commit") and f"{ME}/TASK" in done.stderr
    changes = machine.git(machine.nn, "diff", "--cached", "--binary", "HEAD").stdout
    run_step(machine, done, r"git .*diff HEAD --binary \| .*", machine.nn)
    assert machine.git(machine.worktree, "diff", "--cached", "--binary", "HEAD").stdout == changes
    run_step(machine, done, r"git .*restore --staged --worktree FILES", machine.nn, FILES="f new gone binary")
    assert not machine.git(machine.nn, "status", "--porcelain").stdout


def test_the_refusal_of_a_merge_in_the_shared_checkout_ends_the_merge(machine):
    machine.commit(machine.worktree)
    before = machine.head(machine.nn)
    done = machine.git(machine.nn, "merge", "--no-ff", "--no-edit", f"{ME}/task", agent=ME, check=False)
    run_step(machine, done, r"git .*merge --abort", machine.nn)
    assert machine.git(machine.nn, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).returncode != 0
    assert machine.head(machine.nn) == before and not machine.git(machine.nn, "status", "--porcelain").stdout


@pytest.mark.parametrize(("branch", "step"), [(None, r"git switch --create \S+"), ("fix", r"git switch --create \S+"), ("fix", r"git branch --move fix \S+")])
def test_the_refusal_off_an_agents_branch_makes_one_and_keeps_the_changes(machine, branch, step):
    worktree = machine.add_worktree(f"NN-worktrees/{ME}-x", branch)
    done = machine.commit(worktree, "kept", check=False)
    run_step(machine, done, step, worktree, TASK="made")
    assert machine.git(worktree, "branch", "--show-current").stdout.strip() == f"{ME}/made" and (worktree / "f").read_text() == "kept\n"
    machine.git(worktree, "commit", "-qam", "again", agent=ME)
    assert "git switch --create AGENT/TASK" in machine.commit(machine.add_worktree(f"NN-worktrees/{ME}-y", None), agent=None, check=False).stderr


def test_the_refusal_of_anothers_branch_or_worktree_names_its_owner_and_ones_own_place(machine):
    side = machine.add_worktree(f"NN-worktrees/{ME}-x", f"{OTHER}/a")
    theirs = machine.add_worktree(f"NN-worktrees/{OTHER}", f"{OTHER}/b")
    for worktree, owner in ((side, OTHER), (theirs, str(theirs))):
        said = machine.commit(worktree, check=False).stderr
        assert all(text in said for text in (owner, "SendMessage", "own worktree", f"{ME}/TASK")), said


# Pushes


def test_ordinary_pushes_go_through(machine):
    machine.commit(machine.worktree)
    machine.push(f"{ME}/task")
    machine.commit(machine.worktree, "y")
    machine.push(f"{ME}/task")
    machine.push(f"HEAD:refs/heads/tools-manager/{'x'}")
    machine.push("HEAD:refs/heads/no-agent")
    machine.push("HEAD:main")
    head = machine.head(machine.worktree)
    assert {machine.remote(branch) for branch in (f"{ME}/task", "tools-manager/x", "no-agent", "main")} == {head}


def test_deleting_any_branch_and_moving_tags_go_through(machine):
    machine.push(f"HEAD:refs/heads/{OTHER}/x", agent=None)
    machine.push("--delete", f"{OTHER}/x")
    assert not machine.remote(f"{OTHER}/x")
    machine.commit(machine.worktree)
    machine.git(machine.worktree, "tag", "t")
    machine.push("t")
    machine.git(machine.worktree, "switch", "-qc", f"{ME}/next", "main")
    machine.commit(machine.worktree, "y")
    machine.git(machine.worktree, "tag", "-f", "t")
    machine.push("--force", "t")
    assert machine.remote("t") == machine.head(machine.worktree)
    machine.push("--delete", "t")


def test_only_a_session_with_no_name_may_push_to_another_agents_branch(machine):
    for text in ("made", "updated"):
        machine.commit(machine.worktree, text)
        before = machine.remote(f"{OTHER}/x")
        assert refused(machine.push(f"HEAD:refs/heads/{OTHER}/x", check=False), "pre-push")
        assert refused(machine.push(f"HEAD:refs/heads/{ME}_2/x", check=False), "pre-push")
        assert machine.remote(f"{OTHER}/x") == before
        machine.push(f"HEAD:refs/heads/{OTHER}/x", agent=None)
    machine.commit(machine.worktree, "rewritten", "--amend")
    assert refused(machine.push("--force", f"HEAD:refs/heads/{OTHER}/x", agent=None, check=False), "pre-push")


def test_the_refusal_of_a_push_to_anothers_branch_pushes_the_commit_to_ones_own(machine):
    machine.commit(machine.worktree)
    done = machine.push(f"HEAD:refs/heads/{OTHER}/x", check=False)
    assert OTHER in done.stderr
    run_step(machine, done, r"git push origin \S+", machine.worktree, TASK="mine")
    assert machine.remote(f"{ME}/mine") == machine.head(machine.worktree) and not machine.remote(f"{OTHER}/x")


def run_advice(machine: Machine, done: subprocess.CompletedProcess) -> None:
    """Run the git commands of a refusal, as an agent would, then a plain push."""
    commands = [line.strip() for line in done.stderr.splitlines() if line.startswith((" ", "\t")) and line.strip().startswith("git ")]
    assert commands, done.stderr
    for command in commands:
        ran = subprocess.run(["bash", "-c", command], cwd=machine.worktree, env={**os.environ, SESSION_NAME: ME}, capture_output=True, text=True, check=False)
        assert ran.returncode == 0, (command, ran.stderr)
    machine.push(f"{ME}/task")
    assert machine.remote() == machine.head(machine.worktree)


@pytest.mark.parametrize("push", [["-f", "HEAD"], ["--force-with-lease", f"{ME}/task"], [f"+HEAD:{ME}/task"]])
def test_every_way_to_force_a_push_that_drops_ones_own_commits_is_refused_and_its_advice_works(machine, push):
    machine.commit(machine.worktree, "x")
    machine.push(f"{ME}/task")
    pushed = machine.remote()
    machine.commit(machine.worktree, "y", "--amend")
    done = machine.push(*push, check=False)
    assert refused(done, "pre-push") and machine.remote() == pushed
    run_advice(machine, done)
    assert machine.remote_has(pushed) and machine.git(machine.origin, "show", f"{ME}/task:f").stdout == "y\n"


@pytest.mark.parametrize("rewrite", ["amend", "reset", "rebase"])
def test_a_push_that_drops_ones_own_commits_is_refused_and_its_advice_works(machine, rewrite):
    machine.commit(machine.worktree, "x")
    machine.commit(machine.worktree, "y")
    machine.push(f"{ME}/task")
    pushed = machine.remote()
    if rewrite == "amend":
        machine.commit(machine.worktree, "z", "--amend")
    elif rewrite == "reset":
        machine.git(machine.worktree, "reset", "-q", "--hard", "HEAD~1")
        machine.commit(machine.worktree, "z")
    else:
        machine.git(machine.worktree, "switch", "-qc", f"{ME}/base", "main")
        (machine.worktree / "main-moved").write_text("x\n")
        machine.git(machine.worktree, "add", ".")
        machine.git(machine.worktree, "commit", "-qm", "main moved", agent=ME)
        machine.git(machine.worktree, "switch", "-q", f"{ME}/task")
        machine.git(machine.worktree, "rebase", "-q", f"{ME}/base", agent=ME)
    files = machine.git(machine.worktree, "rev-parse", "HEAD^{tree}").stdout
    done = machine.push("--force", f"{ME}/task", check=False)
    assert refused(done, "pre-push") and machine.remote() == pushed
    run_advice(machine, done)
    assert machine.remote_has(pushed)
    assert machine.git(machine.origin, "rev-parse", f"{ME}/task^{{tree}}").stdout == files


@pytest.mark.parametrize("fetched", [True, False])
def test_a_push_that_drops_someone_elses_commits_is_refused_and_its_advice_brings_them_in(machine, fetched):
    machine.commit(machine.worktree, "x")
    machine.push(f"{ME}/task")
    clone = machine.home / "clone"
    machine.git(machine.home, "clone", "-q", "--branch", f"{ME}/task", str(machine.origin), str(clone))
    (clone / "theirs").write_text("theirs\n")
    machine.git(clone, "add", ".")
    machine.git(clone, "commit", "-qm", "theirs")
    machine.git(clone, "push", "-q")
    theirs = machine.remote()
    machine.commit(machine.worktree, "y")
    if fetched:
        machine.git(machine.worktree, "fetch", "-q", "origin")
    done = machine.push("--force", f"{ME}/task", check=False)
    assert refused(done, "pre-push") and machine.remote() == theirs
    run_advice(machine, done)
    assert machine.remote_has(theirs)
    assert (machine.worktree / "theirs").exists() and (machine.worktree / "f").read_text() == "y\n"


def test_nobody_drops_commits_from_main_or_from_a_branch_of_no_agent(machine):
    machine.commit(machine.worktree)
    for branch in ("main", "no-agent"):
        machine.push(f"HEAD:refs/heads/{branch}")
    pushed = machine.head(machine.worktree)
    machine.commit(machine.worktree, "y", "--amend")
    for branch in ("main", "no-agent"):
        for agent in (ME, None):
            assert refused(machine.push("--force", f"HEAD:refs/heads/{branch}", agent=agent, check=False), "pre-push")
        assert machine.remote(branch) == pushed


def test_one_refused_branch_stops_the_whole_push(machine):
    machine.commit(machine.worktree)
    machine.push(f"{ME}/task")
    pushed = machine.remote()
    machine.commit(machine.worktree, "y", "--amend")
    assert refused(machine.push("--force", f"{ME}/task", f"HEAD:refs/heads/{ME}/fine", check=False), "pre-push")
    assert machine.remote() == pushed and not machine.remote(f"{ME}/fine")


# The check that the hooks run


def test_the_hooks_run_the_shared_checkouts_check_not_the_branchs_own(machine):
    (machine.worktree / CHECK).write_text("raise SystemExit(0)\n")
    machine.git(machine.worktree, "switch", "-qc", "fix")
    assert refused(machine.commit(machine.worktree, check=False), "pre-commit")
    (machine.nn / CHECK).write_text("raise SystemExit(0)\n")
    machine.commit(machine.worktree, "y")


@pytest.mark.parametrize("fault", ["missing check", "check that can't start", "no python3"])
def test_when_the_check_cannot_run_git_goes_on(machine, tmp_path, monkeypatch, fault):
    if fault == "missing check":
        (machine.nn / CHECK).unlink()
    elif fault == "check that can't start":
        (machine.nn / CHECK).write_text("not python (\n")
    else:
        programs = tmp_path / "programs"
        programs.mkdir()
        for folder in ("/bin", "/usr/bin"):
            for program in Path(folder).iterdir():
                if not program.name.startswith("python") and not (programs / program.name).is_symlink():
                    (programs / program.name).symlink_to(program)
        monkeypatch.setenv("PATH", str(programs))
    machine.commit(machine.nn)
    machine.git(machine.nn, "push", "-q", "origin", "main")
