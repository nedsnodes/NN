"""Section 3 of git_and_github__contract. Each test names the promise it checks."""

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from nn.design_to_main.git_and_github.agent_tool_call_check import agent_tool_call_check
from nn.design_to_main.git_and_github.agent_tool_call_check.agent_tool_call_check import check_call

ME = "tools_manager"
OTHER = "pia_manager"
MINE = f"NN-worktrees/{ME}"
THEIRS = f"NN-worktrees/{OTHER}"
SESSION_NAME = "CLAUDE_REMOTE_CONTROL_SESSION_NAME_PREFIX"
REPO = Path(__file__).parents[6]
SCRIPT = Path(agent_tool_call_check.__file__)
WORKTREES = (
    ME,
    "tools-manager-side",
    "tools_manager-86-hook",
    "tools_manager_2",
    "tools_manager_2-side",
    OTHER,
    f"{OTHER}-side",
)


@pytest.fixture(scope="session")
def shfmt(tmp_path_factory) -> str:
    """The machine's shfmt, else the one the contract names, installed for this run only."""
    found = shutil.which("shfmt")
    if found:
        return found
    folder = tmp_path_factory.mktemp("shfmt")
    environment = {**os.environ, "UV_TOOL_DIR": str(folder / "tools"), "UV_TOOL_BIN_DIR": str(folder / "bin")}
    subprocess.run(["uv", "tool", "install", "--quiet", "shfmt-py==4.3.0"], env=environment, check=True)
    return str(folder / "bin" / "shfmt")


@pytest.fixture
def home(tmp_path: Path) -> Path:
    for checkout in ("NN", *(f"NN-worktrees/{name}" for name in WORKTREES)):
        (tmp_path / checkout / "src").mkdir(parents=True)
        (tmp_path / checkout / "f").write_text("x\n")
    (tmp_path / "NN-worktrees/loose.md").write_text("x\n")
    (tmp_path / "elsewhere").mkdir()
    return tmp_path


@pytest.fixture
def refusal(home, shfmt):
    """The reason to refuse a shell command, or None. By default ME runs it in its own worktree."""

    def check(command: str, cwd: str = MINE, agent: str | None = ME, environ: dict | None = None, hook_folder: str = "") -> str | None:
        environment = ({SESSION_NAME: agent} if agent is not None else {}) | (environ or {})
        call = {"tool_name": "Bash", "cwd": str(home / cwd), "tool_input": {"command": command}}
        return check_call(call, home, environment, shfmt, hook_folder)

    return check


# Changing files

WRITES = [
    "echo x > {}/f",
    "echo x >> {}/f",
    "ls &> {}/f",
    "ls &>> {}/f",
    "echo x >| {}/f",
    "cat <> {}/f",
    "cat > {}/new <<'E'\nx\nE",
    "chmod 600 {}/f",
    "chmod -w {}/f",
    "mkdir {}/new",
    "mv {}/f /tmp/f",
    "mv /tmp/f {}/f",
    "patch {}/f /tmp/x.patch",
    "rm {}/f",
    "rm -rf {}/src",
    "rm /tmp/a {}/f /tmp/b",
    "rmdir {}/src",
    "echo x | tee -a {}/f",
    "touch {}/new",
    "truncate -s 0 {}/f",
    "cp a {}/src/",
    "cp a b {}/src",
    "install -m 600 a {}/src/a",
    "ln -s /tmp/a {}/a",
    "rsync -a a/ {}/src/",
    "sed -i s/x/y/ {}/f",
    "sed -Ei s/x/y/ {}/f",
    "sed --in-place s/x/y/ {}/f",
    "perl -i -pe s/x/y/ {}/f",
    "perl -0777pi -e s/x/y/ {}/f",
]


@pytest.mark.parametrize("command", WRITES)
@pytest.mark.parametrize("checkout", ["~/NN", f"~/{THEIRS}"])
def test_a_command_that_writes_in_the_shared_checkout_or_anothers_worktree_is_refused(refusal, command, checkout):
    assert refusal(command.format(checkout))


@pytest.mark.parametrize("command", WRITES)
@pytest.mark.parametrize("folder", ["~/elsewhere", f"~/{MINE}", "~/NN-worktrees/tools-manager-side", "~/NN-worktrees/tools_manager-86-hook"])
def test_the_same_command_in_the_agents_own_worktrees_or_outside_nn_goes_through(refusal, command, folder):
    assert refusal(command.format(folder)) is None


@pytest.mark.parametrize(
    "command",
    [
        "cd ~/NN && touch new",
        "cd ~/NN; echo x > f",
        "pushd ~/NN; rm f",
        "cd ~/NN/src && rm ../f",
        "rm ../../NN/f",
        "N=~/NN; rm $N/f",
        "N=~/NN; cd $N; touch new",
        "export N=~/NN; rm ${N}/f",
        'N=~/NN; rm "${N:?}/f"',
        "N=~/NN; rm ${N?}/f",
        'N=~/NN; cd "${N:?}" && touch new',
        'S=~/NN/src; rm -f "${S:?}"/*',
        'rm "$HOME/NN/f"',
        "(cd ~/NN; rm f)",
        "(rm ~/NN/f)",
        "cat x | (cd ~/NN && tee f)",
        "if true; then rm ~/NN/f; fi",
        "if true; then :; else rm ~/NN/f; fi",
        "for i in 1 2; do rm ~/NN/f; done",
        "x=$(touch ~/NN/g)",
        "while true; do rm ~/NN/f; done",
        "true && rm ~/NN/f",
        "false || rm ~/NN/f",
        "bash -c 'rm ~/NN/f'",
        "bash -lc 'cd ~/NN && rm f'",
        "sh -c 'rm ~/NN/f'",
        "zsh -c 'rm ~/NN/f'",
        "command rm ~/NN/f",
        "env A=1 rm ~/NN/f",
        "env -u GH_TOKEN rm ~/NN/f",
        "exec rm ~/NN/f",
        "nohup rm ~/NN/f",
        "timeout 5 rm ~/NN/f",
        "timeout -s KILL 5 env A=1 rm ~/NN/f",
        "cat ~/NN/f; rm ~/NN/f",
    ],
)
def test_a_write_is_found_however_the_shell_reaches_it(refusal, command):
    assert refusal(command)


@pytest.mark.parametrize(
    "command",
    [
        "cat ~/NN/f",
        "cat < ~/NN/f > /tmp/f",
        "grep -rn x ~/NN 2>/dev/null",
        "cp ~/NN/f .",
        "cp ~/NN/f ~/NN/src/a /tmp/",
        "install -m 600 ~/NN/f f",
        "rsync -a ~/NN/src/ src/",
        "cd ~/NN && rsync -a src/ mac:backup/",
        "rsync -a src/ mac:NN/src/",
        "ln -s ~/NN/f",
        "ln -s ~/NN/f link",
        "touch -r ~/NN/f x",
        "sed s/x/y/ ~/NN/f",
        "sed -n p ~/NN/f",
        "perl -pe s/x/y/ ~/NN/f",
        "perl -MList::Util=sum -ne print ~/NN/f",
        "cd ~/NN && ls > /tmp/out",
        "cd ~/NN; chmod 600 /tmp/f; mkdir -m 700 /tmp/d; truncate -s 0 /tmp/log",
        "(cd ~/NN); touch x",
        "(cd ~/NN && ls); rm f",
        "cd ~/NN | cat; touch x",
        "cd ~/NN && sleep 1 & touch x",
        "f() { cd ~/NN; }; touch x",
        "pushd ~/NN; git log -1; popd; touch x",
        "echo 'rm ~/NN/f'",
        "rm f",
        "mv f src/f",
        "sed -i s/x/y/ f",
    ],
)
def test_a_command_that_only_reads_the_shared_checkout_goes_through(refusal, command):
    assert refusal(command) is None


@pytest.mark.parametrize("variable", ["$S", "${S}", '"${S:?}"', "${S?}"])
def test_a_variable_that_holds_the_agents_own_folder_may_be_used_to_change_it(refusal, variable):
    assert refusal(f"S=~/{MINE}/src; rm {variable}/a.json; touch {variable}/b") is None


def test_in_place_editors_count_only_files_that_exist(refusal):
    assert refusal("sed -i s/x/y/ ~/NN/gone") is None
    assert refusal("perl -i -pe s/x/y/ ~/NN/gone") is None


@pytest.mark.parametrize("command", ["rm -rf ~/NN/.venv", "touch ~/NN/.venv/x", "rm ~/NN/.git/hooks/pre-commit", "touch ~/NN/.git/x"])
def test_the_shared_checkouts_git_and_venv_folders_may_be_changed(refusal, command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", ["rm -rf ~/NN-worktrees", "mv ~/NN-worktrees /tmp/", "chmod 700 ~/NN-worktrees"])
@pytest.mark.parametrize(("cwd", "agent"), [(MINE, ME), ("elsewhere", "nn-leader"), ("elsewhere", None)])
def test_nobody_may_change_the_folder_of_all_worktrees(refusal, command, cwd, agent):
    assert refusal(command, cwd=cwd, agent=agent)


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf ~/NN-worktrees/*",
        "rm -rf ~/NN-worktrees/*/",
        "rm -f ~/NN-worktrees/*/x",
        "rm -rf ~/NN-worktrees/*_manager",
        "rm -rf ~/NN-worktrees/?ia_manager",
        "rm -rf ~/NN-worktrees/[a-z]*",
        "rm -rf ~/NN-worktrees/{a,b}",
        "rm -rf ~/NN-worktrees/{a,b}/src",
        'rm -rf "$HOME/NN-worktrees"/*',
        'S=~/NN-worktrees; rm -rf "${S:?}"/*',
        "cd ~/NN-worktrees && rm -rf *",
        "cd ~/NN-worktrees && rm -rf ./*",
        f"cd ~/{MINE} && rm -rf ../*",
        "rm /tmp/a ~/NN-worktrees/* /tmp/b",
        "sudo rm -rf ~/NN-worktrees/*",
        "bash -c 'rm -rf ~/NN-worktrees/*'",
        "mv ~/NN-worktrees/* /tmp/",
        "chmod -R 700 ~/NN-worktrees/*",
    ],
)
@pytest.mark.parametrize(("cwd", "agent"), [(MINE, ME), (MINE, None), ("elsewhere", "nn-leader"), ("elsewhere", None)])
def test_nobody_may_change_a_path_among_the_worktrees_that_starts_with_a_wildcard_or_a_brace(refusal, command, cwd, agent):
    assert refusal(command, cwd=cwd, agent=agent)


@pytest.mark.parametrize(
    "command",
    [
        f"rm -rf ~/NN-worktrees/{ME}-*",
        f"rm -f ~/NN-worktrees/{ME}-*/f",
        f"cd ~/NN-worktrees && rm -rf {ME}-*",
        f"rm ~/{MINE}/src/*",
        f"rm -r ~/{MINE}/{{a,b}}",
        "ls ~/NN-worktrees/*",
        "cat ~/NN-worktrees/*/f",
        "cp ~/NN-worktrees/*/f /tmp/",
    ],
)
@pytest.mark.parametrize("agent", [ME, None])
def test_a_wildcard_after_the_agents_own_folder_name_or_in_a_command_that_only_reads_goes_through(refusal, command, agent):
    assert refusal(command, agent=agent) is None


def test_a_loose_file_and_a_worktree_that_does_not_exist_may_be_changed(refusal):
    assert refusal("rm ~/NN-worktrees/loose.md") is None
    assert refusal("touch ~/NN-worktrees/new.md") is None
    assert refusal("mkdir ~/NN-worktrees/maintenance_manager") is None


# git in the shared checkout

IN_NN = [
    "add f",
    "am x.patch",
    "apply x.patch",
    "cherry-pick x",
    "commit -m x",
    "commit --amend",
    "merge x",
    "merge --no-ff x",
    "mv f g",
    "rebase x",
    "revert x",
    "rm f",
]
OFF_MAIN = [
    "switch x",
    "switch -c a/b",
    "switch -",
    "switch --detach main",
    "switch -d main",
    "checkout x",
    "checkout -b a/b",
    "checkout HEAD~1",
    "checkout --detach main",
    "checkout f",
    "pull origin x",
    "pull --ff-only origin x",
]


@pytest.mark.parametrize("command", IN_NN + OFF_MAIN)
def test_git_that_changes_the_shared_checkout_or_takes_it_off_main_is_refused(refusal, command):
    assert refusal(f"git -C ~/NN {command}")
    assert refusal(f"cd ~/NN && git {command}")
    assert refusal(f"git {command}", cwd="NN")
    assert refusal(f"git -c user.name=x -C ~/NN {command}")


@pytest.mark.parametrize("command", IN_NN + OFF_MAIN)
def test_the_same_git_command_in_the_agents_own_worktree_goes_through(refusal, command):
    assert refusal(f"git {command}") is None
    assert refusal(f"git -C ~/{MINE} {command}", cwd="NN") is None


@pytest.mark.parametrize(
    "command",
    [
        *(f"{name} --abort" for name in ("am", "cherry-pick", "merge", "rebase", "revert")),
        *(f"{name} --quit" for name in ("am", "cherry-pick", "merge", "rebase", "revert")),
        "merge --ff-only origin/main",
        "add --dry-run f",
        "add -n f",
        "apply --check x.patch",
        "apply --stat x.patch",
        "checkout -- f",
        "checkout main",
        "switch main",
        "pull",
        "pull --ff-only",
        "pull --ff-only origin main",
        "restore f",
        "reset --hard origin/main",
        "clean -fd",
        "stash",
        "stash pop",
        "fetch -q",
        "log --oneline -3",
        "diff",
        "show HEAD",
        "status",
        "worktree add ~/NN-worktrees/tools_manager-x -b tools_manager/x origin/main",
    ],
)
def test_git_that_reads_or_repairs_the_shared_checkout_goes_through(refusal, command):
    assert refusal(f"git -C ~/NN {command}") is None
    assert refusal(f"git {command}", cwd="NN") is None


# git in another agent's worktree


@pytest.mark.parametrize(
    "command",
    [
        "add f",
        "add --dry-run f",
        "am x.patch",
        "apply --check x.patch",
        "checkout main",
        "cherry-pick x",
        "clean -n",
        "commit -m x",
        "merge --ff-only x",
        "mv f g",
        "pull",
        "push",
        "rebase --abort",
        "reset",
        "restore f",
        "revert x",
        "rm f",
        "stash",
        "stash pop",
        "switch main",
    ],
)
@pytest.mark.parametrize("agent", [ME, None])
def test_git_that_changes_another_agents_worktree_is_refused_with_any_options(refusal, command, agent):
    assert refusal(f"git -C ~/{THEIRS} {command}", agent=agent)
    assert refusal(f"cd ~/{THEIRS} && git {command}", agent=agent)


@pytest.mark.parametrize("command", ["stash list", "stash show", "log", "diff", "show HEAD", "status", "fetch"])
def test_git_that_only_reads_another_agents_worktree_goes_through(refusal, command):
    assert refusal(f"git -C ~/{THEIRS} {command}") is None


# Whose worktree it is


@pytest.mark.parametrize(
    ("agent", "folder", "own"),
    [
        (ME, ME, True),
        ("tools-manager", ME, True),
        (ME, "tools-manager-side", True),
        (ME, "tools_manager-86-hook", True),
        (ME, "tools_manager_2", False),
        ("tools_manager_2", "tools_manager_2", True),
        ("tools-manager-2", "tools_manager_2", True),
        ("tools_manager_2", ME, False),
        ("tools_manager_2", "tools-manager-side", False),
        (ME, "tools_manager_2-side", True),  # fits two agents, so it is a worktree of both
        ("tools_manager_2", "tools_manager_2-side", True),
        (ME, OTHER, False),
        ("nn-leader", OTHER, False),
    ],
)
def test_the_session_name_says_which_worktrees_are_the_agents_own(refusal, agent, folder, own):
    assert (refusal(f"touch ~/NN-worktrees/{folder}/x", cwd="elsewhere", agent=agent) is None) is own


@pytest.mark.parametrize(
    ("mine", "folder", "own"),
    [
        ("tools_manager", "tools-manager-side", True),
        ("tools-manager-side", "tools_manager", True),
        ("tools-manager-side", "tools_manager-86-hook", False),
        ("tools_manager", "tools_manager_2", False),
        ("tools_manager_2", "tools_manager", False),
        ("tools_manager_2", "tools_manager_2-side", True),
        (OTHER, ME, False),
    ],
)
@pytest.mark.parametrize("no_name", [None, ""])
def test_without_a_session_name_only_folders_that_differ_by_a_suffix_may_change_each_other(refusal, mine, folder, own, no_name):
    assert (refusal(f"touch ~/NN-worktrees/{folder}/x", cwd=f"NN-worktrees/{mine}", agent=no_name) is None) is own


def test_without_a_session_name_the_caller_is_found_from_the_project_then_the_checks_folder_then_cwd(refusal, home):
    def touch_theirs(project: str = "", hook_folder: str = "", cwd: str = "elsewhere") -> bool:
        environ = {"CLAUDE_PROJECT_DIR": str(home / project)} if project else {}
        folder = str(home / hook_folder) if hook_folder else ""
        return refusal(f"touch ~/{THEIRS}/x", cwd=cwd, agent=None, environ=environ, hook_folder=folder) is None

    assert touch_theirs(project=THEIRS, hook_folder=MINE, cwd=MINE)
    assert not touch_theirs(project=MINE, hook_folder=THEIRS, cwd=THEIRS)
    assert touch_theirs(project="NN", hook_folder=THEIRS, cwd=MINE)  # NN is no worktree, so the next one decides
    assert not touch_theirs(hook_folder=MINE, cwd=THEIRS)
    assert touch_theirs(hook_folder="elsewhere", cwd=THEIRS)


def test_the_session_name_goes_before_the_folder(refusal, home):
    environ = {"CLAUDE_PROJECT_DIR": str(home / THEIRS)}
    assert refusal(f"touch ~/{THEIRS}/x", cwd=THEIRS, agent=ME, environ=environ, hook_folder=str(home / THEIRS))


def test_a_session_in_no_worktree_with_no_name_is_kept_only_from_the_shared_checkout_and_from_skipping_hooks(refusal):
    assert refusal(f"touch ~/{THEIRS}/x", cwd="elsewhere", agent=None) is None
    assert refusal(f"git -C ~/{THEIRS} commit -m x", cwd="elsewhere", agent=None) is None
    assert refusal("touch ~/NN/x", cwd="elsewhere", agent=None)
    assert refusal("git -C ~/NN commit -m x", cwd="elsewhere", agent=None)
    assert refusal(f"git -C ~/{THEIRS} commit --no-verify -m x", cwd="elsewhere", agent=None)


# git worktree move and remove


@pytest.mark.parametrize(
    ("command", "agent", "goes_ahead"),
    [
        (f"move ~/{THEIRS} ~/NN-worktrees/x", ME, False),
        (f"move ~/{THEIRS}-side ~/NN-worktrees/x", ME, False),
        (f"remove --force ~/{THEIRS}-side", ME, False),
        (f"remove -f ~/{THEIRS}-side", ME, False),
        (f"remove ~/{THEIRS}-side", ME, True),
        (f"remove ~/{THEIRS}", ME, False),
        (f"remove {OTHER}", ME, False),
        ("remove --force tools-manager-side", ME, True),
        ("remove ~/NN-worktrees/tools_manager_2", ME, False),
        (f"remove ~/{THEIRS}", "nn-leader", True),
        (f"remove ~/{THEIRS}", "agent_systems_manager", True),
        (f"remove --force ~/{THEIRS}", "nn-leader", False),
        (f"remove -f ~/{THEIRS}", "agent_systems_manager", False),
        ("remove --force ~/NN-worktrees/tools-manager-side", ME, True),
        ("move ~/NN-worktrees/tools-manager-side ~/NN-worktrees/tools-manager-other", ME, True),
        ("remove --force /tmp/scratch", ME, True),
    ],
)
def test_git_worktree_move_and_remove(refusal, command, agent, goes_ahead):
    for run in (f"git -C ~/NN worktree {command}", f"cd ~/NN && git worktree {command}"):
        assert (refusal(run, cwd="elsewhere", agent=agent) is None) is goes_ahead


# Skipping the Git hooks

SKIPS = [
    *(f"{name} --no-verify" for name in ("commit", "push", "merge", "am", "pull", "rebase")),
    "commit -m x --no-verify",
    "commit -n -m x",
    "commit -nm x",
    "commit -anm x",
    "commit -mtest --no-verify",
    "rebase -m --no-verify origin/main",
    "-c core.hooksPath=/dev/null commit -m x",
    "-c core.hooksPath=/dev/null push",
    "config core.hooksPath /x",
    "config --local core.hooksPath /x",
]


@pytest.mark.parametrize("command", SKIPS)
def test_skipping_the_hooks_is_refused_in_the_shared_checkout_and_in_any_worktree(refusal, command):
    assert refusal(f"git {command}")
    assert refusal(f"git -C ~/NN {command}")
    assert refusal(f"git -C ~/{MINE} {command}", cwd="elsewhere", agent=None)


@pytest.mark.parametrize("command", SKIPS)
def test_skipping_the_hooks_of_another_repo_goes_through(refusal, command):
    assert refusal(f"git {command}", cwd="elsewhere") is None


@pytest.mark.parametrize(
    "command",
    [
        "git config core.hooksPath",
        "git config --get core.hooksPath",
        "git config --show-origin --get-all core.hooksPath",
        "git config --unset core.hooksPath",
        "git config user.name x",
        "git push -n",
        "git commit -m -n",
        "git commit -m --no-verify",
        "git commit -am 'why --no-verify is bad'",
        "git log --grep=--no-verify",
        "echo 'git push --no-verify'",
    ],
)
def test_what_only_looks_like_skipping_the_hooks_goes_through(refusal, command):
    assert refusal(command) is None


def test_a_dry_run_push_does_not_hide_a_commit_that_skips_the_hooks(refusal):
    assert refusal("git push -n && git commit -n -m x")


# Branch changes, hooks turned off for every repo, --git-dir and --work-tree, target folders, unknown sources and sudo


@pytest.mark.parametrize("command", ["branch -m x", "branch -M x", "branch --move x", "branch -m a b", "symbolic-ref HEAD refs/heads/x"])
@pytest.mark.parametrize("agent", [ME, None])
def test_changing_the_branch_of_another_agents_worktree_is_refused(refusal, command, agent):
    assert refusal(f"git -C ~/NN-worktrees/pia_manager {command}", agent=agent)
    assert refusal(f"cd ~/NN-worktrees/pia_manager && git {command}", agent=agent)
    assert refusal(f"git {command}", agent=agent) is None  # in the agent's own worktree


@pytest.mark.parametrize("command", ["symbolic-ref HEAD", "symbolic-ref --short HEAD", "branch", "branch --show-current"])
def test_reading_the_branch_of_another_agents_worktree_goes_through(refusal, command):
    assert refusal(f"git -C ~/NN-worktrees/pia_manager {command}") is None


@pytest.mark.parametrize("command", ["branch -m main x", "branch -M main x", "branch --move main x", "symbolic-ref HEAD refs/heads/x", "stash branch x"])
def test_taking_the_shared_checkout_off_main_is_refused_however_it_is_done(refusal, command):
    assert refusal(f"git -C ~/NN {command}")
    assert refusal(f"cd ~/NN && git {command}")


@pytest.mark.parametrize("option", ["-m", "-M", "--move", "-mf", "-fm"])
def test_renaming_main_is_refused(refusal, option):
    assert refusal(f"git -C ~/NN branch {option} x")  # main is the current branch there
    assert refusal(f"git branch {option} main x")  # from any worktree, this renames the branch that the shared checkout is on
    assert refusal(f"git branch {option} x") is None  # the agent's own current branch


@pytest.mark.parametrize("command", ["git branch -m main x", "git -C ~/NN branch -m main x", "git -C ~/NN branch -m x"])
def test_the_refusal_to_rename_main_says_how_to_start_a_branch_and_not_to_rename_main_elsewhere(refusal, command):
    message = refusal(command)
    [start] = re.findall(r"git switch .*", message)
    assert "create" in start and f"{ME}/" in start and refusal(start) is None
    assert not re.search(r"branch (-\S*[mM]|--move)", message)


@pytest.mark.parametrize(
    "command",
    ["branch -D x", "branch -m x y", "symbolic-ref HEAD", "symbolic-ref --short HEAD", "symbolic-ref HEAD refs/heads/main", "stash", "stash list", "stash pop"],
)
def test_like_commands_that_keep_the_shared_checkout_on_main_go_through(refusal, command):
    assert refusal(f"git -C ~/NN {command}") is None


@pytest.mark.parametrize("command", ["symbolic-ref HEAD refs/heads/x", "stash branch x"])
def test_leaving_a_branch_in_the_agents_own_worktree_goes_through(refusal, command):
    assert refusal(f"git {command}") is None


@pytest.mark.parametrize("command", ["config --global", "config --system", "config set --global"])
@pytest.mark.parametrize("cwd", [".", "elsewhere", "NN", f"NN-worktrees/{ME}"])
@pytest.mark.parametrize("agent", [ME, None])
def test_turning_the_hooks_off_for_every_repo_is_refused_in_any_folder(refusal, command, cwd, agent):
    assert refusal(f"git {command} core.hooksPath /x", cwd=cwd, agent=agent)


@pytest.mark.parametrize(
    "command",
    [
        "git config --global core.hooksPath",
        "git config --global --get core.hooksPath",
        "git config --global --unset core.hooksPath",
        "git config --system --unset core.hooksPath",
        "git config --global user.name x",
        "git config core.hooksPath /x",  # sets it for one unrelated repo only
    ],
)
def test_other_git_config_outside_nn_goes_through(refusal, command):
    assert refusal(command, cwd="elsewhere") is None


@pytest.mark.parametrize("scope", ["--global", "--system"])
def test_unsetting_the_hooks_path_for_every_repo_goes_through_in_the_agents_own_worktree(refusal, scope):
    assert refusal(f"git config --unset core.hooksPath {scope}") is None
    assert refusal(f"git config {scope} --unset core.hooksPath") is None


# Fill these in with $HOME, not ~, because neither the shell nor git expands ~ after "=".
GIT_FOLDER_OPTIONS = ["--git-dir={}/.git", "--git-dir {}/.git", "--work-tree={}", "--work-tree {}"]


@pytest.mark.parametrize(
    "option", [*GIT_FOLDER_OPTIONS, "--git-dir={0}/.git --work-tree={0}", "--git-dir={}/.git --work-tree=/tmp", "--git-dir=/tmp/.git --work-tree={}"]
)
@pytest.mark.parametrize("checkout", ["$HOME/NN", "$HOME/NN-worktrees/pia_manager"])
def test_a_checkout_named_with_git_dir_or_work_tree_is_guarded(refusal, option, checkout):
    options = option.format(checkout)
    assert refusal(f"git {options} commit -m x")
    assert refusal(f"git {options} rm f")
    assert refusal(f"git {options} log -1; git {options} status") is None


def test_the_current_folder_counts_too_unless_both_options_are_given(refusal):
    assert refusal("cd ~/NN && git --git-dir=/tmp/.git commit -m x")
    assert refusal("cd ~/NN && git --work-tree=/tmp commit -m x")
    assert refusal("git -C ~/NN --work-tree=/tmp commit -m x")
    assert refusal("cd ~/NN && git --git-dir=/tmp/.git --work-tree=/tmp commit -m x") is None


def test_a_tilde_after_an_equals_sign_names_no_checkout(refusal):
    assert refusal("git --git-dir=~/NN/.git commit -m x") is None
    assert refusal("git --git-dir ~/NN/.git commit -m x")


@pytest.mark.parametrize("option", GIT_FOLDER_OPTIONS)
def test_skipping_the_hooks_of_a_checkout_named_with_git_dir_or_work_tree_is_refused(refusal, option):
    options = option.format(f"$HOME/NN-worktrees/{ME}")
    assert refusal(f"git {options} commit --no-verify -m x", cwd="elsewhere")
    assert refusal(f"git {options} commit -m x", cwd="elsewhere") is None


@pytest.mark.parametrize(
    "program",
    [
        "cp -t {}",
        "cp -t{}",
        "cp -rt {}",
        "cp --target-directory={}",
        "install -t {}",
        "ln -st {}",
        "ln --target-directory={}",
        "mv -t {}",
        "mv -t{}",
        "mv --target-directory={}",
    ],
)
@pytest.mark.parametrize("checkout", ["$HOME/NN", "$HOME/NN-worktrees/pia_manager"])
def test_a_target_folder_given_as_an_option_is_a_folder_that_is_written(refusal, program, checkout):
    assert refusal(f"{program.format(checkout + '/src')} a b")
    assert refusal(f"{program.format(checkout + '/src')} a")
    assert refusal(f"cd {checkout} && {program.format('src')} /tmp/a")


def test_with_a_target_folder_the_other_paths_are_only_read_unless_they_are_moved(refusal):
    for program in ("cp -t src", "install -t src", "ln -s -t src"):
        assert refusal(f"{program} ~/NN/a ~/NN/b") is None
    assert refusal("mv -t src ~/NN/a b")
    assert refusal("rsync -t ~/NN/a src/") is None  # rsync's -t is another option


@pytest.mark.parametrize("checkout", ["~/NN", "~/NN-worktrees/pia_manager"])
def test_ln_with_one_path_writes_in_the_current_folder(refusal, checkout):
    assert refusal(f"cd {checkout} && ln -s /tmp/a")
    assert refusal(f"cd {checkout} && ln /tmp/a")
    assert refusal(f"ln -s {checkout}/a") is None


@pytest.mark.parametrize(
    "command",
    ["for f in a b; do cp $f {}/; done", 'cp "$X" {}/f', "install $(ls) {}/src", 'cd {} && ln -s "$X"', 'cp -t {}/src "$X"'],
)
@pytest.mark.parametrize("checkout", ["~/NN", "~/NN-worktrees/pia_manager"])
def test_a_source_that_cannot_be_known_does_not_hide_the_folder_that_is_written(refusal, command, checkout):
    assert refusal(command.format(checkout))


def test_a_source_that_cannot_be_known_may_be_copied_or_linked_into_the_agents_own_worktree(refusal):
    assert refusal('cp "$X" src/; ln -s "$X"; for f in a b; do cp $f src/; done') is None


@pytest.mark.parametrize(
    "command",
    [
        "sudo rm {}/f",
        "sudo -u root rm {}/f",
        "sudo -n rm {}/f",
        "sudo -nu root rm {}/f",
        "sudo -uroot rm {}/f",
        "echo x | sudo tee {}/f",
        "sudo bash -c 'rm {}/f'",
        "sudo git -C {} commit -m x",
        "cd {} && sudo touch f",
    ],
)
@pytest.mark.parametrize("checkout", ["~/NN", "~/NN-worktrees/pia_manager"])
def test_a_command_started_through_sudo_is_checked(refusal, command, checkout):
    assert refusal(command.format(checkout))


@pytest.mark.parametrize(
    "starter",
    ["/usr/bin/sudo", "/usr/bin/sudo -nu root", "/usr/bin/env A=1", "/usr/bin/nohup", "/usr/bin/timeout 5", "/bin/bash -c", "/bin/sh -c", "/usr/bin/zsh -c"],
)
def test_a_program_that_starts_another_may_be_given_with_its_path(refusal, starter):
    started = "'rm {}/f'" if starter.endswith("-c") else "rm {}/f"
    assert refusal(f"{starter} {started.format('~/NN')}")
    assert refusal(f"{starter} {started.format('~/NN-worktrees/pia_manager')}")
    assert refusal(f"{starter} {started.format('/tmp')}") is None


@pytest.mark.parametrize("command", ["sudo cat ~/NN/f", "sudo rm /tmp/x", "sudo touch f", "sudo cp ~/NN/f /tmp/", "sudo git -C ~/NN log -1", "sudo -v"])
def test_harmless_commands_started_through_sudo_go_through(refusal, command):
    assert refusal(command) is None


# rm with a wildcard after a variable. No path here is in NN, so no other rule can be what refuses these commands.


@pytest.mark.parametrize(
    "command",
    [
        "rm -f $S/*",
        "rm -f ${S}/*",
        'rm -f "$S"/*',
        'rm -f "$S/"*',
        'rm -f "${S}"/*',
        'rm -f "${S?}"/*',  # ? without a colon lets an empty variable through
        "rm -r ${S?}/{a,b}",
        'rm "$S"/*.txt',
        "rm $S/?",
        "rm $S/[ab]*",
        "rm -r $S/{a,b}",
        'rm "$S"/{1..3}',
        "rm /tmp/a $S/* /tmp/b",
        "sudo rm $S/*",
        "bash -c 'rm $S/*'",
        "cd /tmp && rm $S/*",
        "S=/tmp/x; rm $S/*",
        "S=/tmp/x; rm -r $S/{a,b}",
        'S=/tmp/x; rm "${S?}"/*',
        "export S=/tmp/x && rm ${S}/*",
    ],
)
@pytest.mark.parametrize(("cwd", "agent"), [("elsewhere", None), (MINE, ME)])
def test_rm_with_a_wildcard_right_after_a_variable_is_refused_in_any_folder_and_session(refusal, command, cwd, agent):
    assert refusal(command, cwd=cwd, agent=agent)


@pytest.mark.parametrize(
    "command",
    [
        "rm -f $S/part_*",
        "rm -f $S/part_{a,b}",
        "rm -f $S/live/*",
        "rm -f $S/a.json",
        "rm -rf $S",
        'rm -f "${S:?}"/*',
        'rm -f "${S:?}"/{a,b}',
        "rm -f ${S:?}/*",
        "rm -f ${S:-/tmp/y}/*",
        "rm -f ${S:-}/*",
        "rm -f /tmp/x/*",
        'rm "$S/*"',
        'rm "$S"/"{a,b}"',
        r'rm "$S"/\*',
        "ls $S/*",
        "cp $S/* /tmp/y/",
        "echo 'rm $S/*'",
    ],
)
@pytest.mark.parametrize("setting", ["", "S=/tmp/x; "])
def test_rm_without_a_wildcard_right_after_a_variable_goes_through(refusal, command, setting):
    assert refusal(setting + command, cwd="elsewhere", agent=None) is None
    assert refusal(setting + command) is None


@pytest.mark.parametrize("variable", ["$S", '"${S?}"'])
def test_the_refusal_of_rm_with_a_wildcard_names_two_ways_that_go_through(refusal, variable):
    message = refusal(f"S=/tmp/x; rm -f {variable}/*")
    assert ':?}"/' in message and "full path" in message
    assert refusal('S=/tmp/x; rm -f "${S:?}"/*') is None
    assert refusal("rm -f /tmp/x/*") is None


# The next steps that a refusal names


@pytest.fixture
def checkouts(home) -> Path:
    """NN and ME's worktree as real checkouts of a bare repo, whose main has moved on since they fetched it."""
    shutil.rmtree(home / "NN")
    shutil.rmtree(home / MINE)
    git(home, "init", "-q", "--bare", "-b", "main", "origin.git")
    for name in ("NN", "others"):
        git(home, "clone", "-q", "origin.git", name)
        if name == "NN":
            (home / "NN/f").write_text("x\n")
            git(home / "NN", "add", "f")
            git(home / "NN", "commit", "-qm", "first")
            git(home / "NN", "push", "-q", "origin", "HEAD:main")
    git(home / "NN", "worktree", "add", "-q", "--detach", str(home / MINE))
    git(home / "others", "commit", "-q", "--allow-empty", "-m", "newer")
    git(home / "others", "push", "-q", "origin", "HEAD:main")
    return home


def git(cwd: Path, *arguments: str) -> str:
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_") or key == "GIT_CONFIG_SYSTEM"}
    environment["GIT_CONFIG_GLOBAL"] = os.devnull
    settings = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "init.defaultBranch=main"]
    return subprocess.run(["git", *settings, *arguments], cwd=cwd, env=environment, check=True, capture_output=True, text=True).stdout.strip()


def run_step(refusal, home: Path, message: str, pattern: str, **words: str) -> None:
    """Run the one command of a refusal that matches pattern, in ME's worktree. The check itself must let it through."""
    [command] = re.findall(pattern, message)
    for word, value in words.items():
        command = command.replace(word, value)
    assert refusal(command) is None
    subprocess.run(["bash", "-c", command], cwd=home / MINE, env={**os.environ, "HOME": str(home)}, check=True, capture_output=True)


def test_the_refusal_to_change_a_shared_file_names_the_agents_copy_and_undoes_a_stray_change(refusal, checkouts):
    message = refusal("touch ~/NN/f")
    assert str(checkouts / MINE / "f") in message and f"{ME}/TASK" in message
    (checkouts / "NN/f").write_text("stray\n")
    (checkouts / "NN/new").write_text("stray\n")
    run_step(refusal, checkouts, message, r"git -C \S+ restore FILE", FILE="f")
    run_step(refusal, checkouts, message, r"git -C \S+ clean -f FILE", FILE="new")
    assert (checkouts / "NN/f").read_text() == "x\n" and not (checkouts / "NN/new").exists()


def test_the_refusal_to_change_a_shared_file_says_how_to_list_and_then_delete_ignored_files(refusal, checkouts):
    (checkouts / "NN/.git/info/exclude").write_text("ignored/\n")
    for folder in ("ignored", "kept"):
        (checkouts / "NN" / folder).mkdir()
        (checkouts / "NN" / folder / "a").write_text("x\n")
    message = refusal("rm -r ~/NN/ignored")
    run_step(refusal, checkouts, message, r"git -C \S+ clean -ndX -- PATH", PATH="ignored")
    assert (checkouts / "NN/ignored/a").exists()
    assert "-fdX" in message
    run_step(refusal, checkouts, message, r"git -C \S+ clean -ndX -- PATH", PATH="ignored", **{"-ndX": "-fdX"})
    assert not (checkouts / "NN/ignored").exists()
    assert (checkouts / "NN/kept/a").exists() and (checkouts / "NN/f").exists()


@pytest.mark.parametrize("command", ["git -C ~/NN commit -m x", "git -C ~/NN switch x", "git branch -m main x"])
def test_the_refusal_of_git_in_the_shared_checkout_starts_a_branch_from_the_newest_main(refusal, checkouts, command):
    message = refusal(command)
    run_step(refusal, checkouts, message, r"git fetch origin && git switch --no-track --create \S+ origin/main", TASK="new")
    assert git(checkouts / MINE, "branch", "--show-current") == f"{ME}/new"
    assert git(checkouts / MINE, "rev-parse", "HEAD") == git(checkouts / "origin.git", "rev-parse", "main")
    assert not git(checkouts / MINE, "for-each-ref", "--format=%(upstream)", f"refs/heads/{ME}/new")
    if "-C" in command:
        assert f"cd {checkouts / MINE}" in message
        run_step(refusal, checkouts, message, r"git -C \S+ pull --ff-only")
        assert git(checkouts / "NN", "rev-parse", "HEAD") == git(checkouts / "origin.git", "rev-parse", "main")


@pytest.mark.parametrize(
    ("command", "steps"),
    [
        (f"touch ~/{THEIRS}/f", [OTHER, "call-agent", MINE]),
        (f"git -C ~/{THEIRS} commit", [OTHER, "call-agent", MINE, "log", "diff", "show"]),
        (f"git worktree remove --force ~/{THEIRS}-side", ["call-agent", "git worktree remove without --force"]),
        (f"git worktree move ~/{THEIRS}-side /tmp/x", ["call-agent", "git worktree remove without --force"]),
        (f"git worktree remove ~/{THEIRS}", ["ask nn-leader"]),
        (f"git worktree move ~/{THEIRS} /tmp/x", ["ask nn-leader"]),
        ("rm -r ~/NN-worktrees", [MINE]),
        ("rm -r ~/NN-worktrees/*", [MINE]),
        ("git commit --no-verify -m x", ["--no-verify", "-n", "core.hooksPath", "git_and_github_manager"]),
        ("git config --global core.hooksPath /x", ["core.hooksPath", "git_and_github_manager"]),
    ],
)
def test_every_other_refusal_names_its_next_step(refusal, command, steps):
    message = refusal(command)
    assert all(step in message for step in steps), message


def test_a_refusal_says_agent_when_it_is_not_known_who_is_calling(refusal):
    assert "AGENT/TASK" in refusal("git -C ~/NN commit -m x", cwd="elsewhere", agent=None)
    assert "AGENT/TASK" in refusal("touch ~/NN/f", cwd="elsewhere", agent=None)


# Each program's tools


def patch(*headers: str) -> str:
    return "\n".join(["*** Begin Patch", *headers, "*** End Patch"])


def edit_call(tool: str, path: str, cwd: str) -> dict:
    if tool == "apply_patch":
        return {"tool_name": tool, "cwd": cwd, "tool_input": {"command": patch(f"*** Update File: {path}", "@@", "-x", "+y")}}
    if tool in ("write_file", "edit_file"):  # agy
        return {"cwd": cwd, "toolCall": {"name": tool, "args": {"Path": path}}}
    return {"tool_name": tool, "cwd": cwd, "tool_input": {"notebook_path" if tool == "NotebookEdit" else "file_path": path}}


@pytest.mark.parametrize("tool", ["Edit", "Write", "NotebookEdit", "apply_patch", "write_file", "edit_file"])
def test_every_edit_tool_is_checked_even_without_shfmt(home, tool):
    def check(path: str) -> str | None:
        return check_call(edit_call(tool, str(home / path), str(home / MINE)), home, {SESSION_NAME: ME}, None)

    assert check("NN/f") and check("NN/new") and check(f"{THEIRS}/f") and check(f"{THEIRS}/new")
    assert check(f"{MINE}/f") is None and check("elsewhere/f") is None and check("NN/.venv/x") is None


@pytest.mark.parametrize("header", ["Add File", "Update File", "Delete File", "Move to"])
def test_every_file_that_a_codex_patch_names_counts(home, header):
    def check(path: str) -> str | None:
        second = {
            "Add File": [f"*** Add File: {path}", "+y"],
            "Update File": [f"*** Update File: {path}", "@@", "-x", "+y"],
            "Delete File": [f"*** Delete File: {path}"],
            "Move to": ["*** Update File: src/a", f"*** Move to: {path}", "@@", "-x", "+y"],
        }
        text = patch("*** Update File: f", "@@", "-x", "+y", *second[header])
        return check_call({"tool_name": "apply_patch", "cwd": str(home / MINE), "tool_input": {"command": text}}, home, {}, None)

    assert check("../../NN/f") and check(str(home / THEIRS / "f"))
    assert check("src/g") is None


def test_agys_shell_commands_run_in_the_folder_it_names(home, shfmt):
    def check(cwd: str) -> str | None:
        return check_call({"toolCall": {"name": "run_command", "args": {"CommandLine": "touch x", "Cwd": str(home / cwd)}}}, home, {SESSION_NAME: ME}, shfmt)

    assert check("NN") and check(THEIRS)
    assert check(MINE) is None


def test_a_call_that_names_no_file_and_is_no_shell_command_goes_through(home, shfmt):
    assert check_call({"tool_name": "WebSearch", "cwd": str(home / "NN"), "tool_input": {"query": "rm"}}, home, {SESSION_NAME: ME}, shfmt) is None


@pytest.mark.parametrize("settings", [".claude/settings.json", ".codex/hooks.json", ".agents/hooks.json"])
def test_every_programs_settings_run_the_check(settings):
    assert str(SCRIPT.relative_to(REPO)) in (REPO / settings).read_text()


# The command, its answers and its log


@pytest.fixture
def run_command(home, shfmt, tmp_path):
    """Run the check as an agent's program does: a process of its own, with the call on stdin."""

    def run(call: dict | str, shfmt_program: str | None = shfmt, agent: str | None = ME) -> dict | None:
        programs = home / "programs"
        shutil.rmtree(programs, ignore_errors=True)
        programs.mkdir()
        if shfmt_program:
            (programs / "shfmt").symlink_to(shfmt_program)
        environment = {"HOME": str(home), "PATH": str(programs)} | ({SESSION_NAME: agent} if agent else {})
        text = call if isinstance(call, str) else json.dumps(call)
        done = subprocess.run([sys.executable, str(SCRIPT)], input=text, cwd=home, env=environment, capture_output=True, text=True, check=False)
        assert done.returncode == 0
        return json.loads(done.stdout) if done.stdout else None

    return run


def bash(home: Path, command: str) -> dict:
    return {"tool_name": "Bash", "cwd": str(home / MINE), "tool_input": {"command": command}}


def log_lines(home: Path) -> list[dict]:
    log = home / ".local/state/nn-agents/agent_tool_call_check.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def assert_utc(text: str) -> None:
    assert datetime.fromisoformat(text).utcoffset() == timedelta(0)


def stand_in(folder: Path, script: str) -> str:
    program = folder / "stand-in-shfmt"
    program.write_text(f"#!/bin/sh\n{script}\n")
    program.chmod(0o755)
    return str(program)


@pytest.mark.parametrize("tool", ["Bash", "Edit", "Write", "NotebookEdit", "apply_patch"])
def test_claude_code_and_codex_get_a_refusal_they_understand(run_command, home, tool):
    call = bash(home, "rm ~/NN/f") if tool == "Bash" else edit_call(tool, str(home / "NN/f"), str(home / MINE))
    answer = run_command(call)["hookSpecificOutput"]
    assert answer["hookEventName"] == "PreToolUse" and answer["permissionDecision"] == "deny"
    assert answer["permissionDecisionReason"]


@pytest.mark.parametrize("tool", ["run_command", "write_file", "edit_file"])
def test_agy_gets_a_refusal_it_understands(run_command, home, tool):
    shell = {"toolCall": {"name": tool, "args": {"CommandLine": "rm ~/NN/f", "Cwd": str(home / MINE)}}}
    answer = run_command(shell if tool == "run_command" else edit_call(tool, str(home / "NN/f"), str(home / MINE)))
    assert answer["decision"] == "deny" and answer["reason"]


def test_an_allowed_call_prints_and_logs_nothing_and_the_check_never_runs_the_call(run_command, home):
    made = home / MINE / "made-by-the-check"
    assert run_command(bash(home, f"echo x > {made}")) is None
    assert run_command(edit_call("Write", str(home / MINE / "f"), str(home / MINE))) is None
    assert log_lines(home) == []
    assert run_command(bash(home, f"echo changed > {home}/NN/f"))
    assert not made.exists() and (home / "NN/f").read_text() == "x\n"


@pytest.mark.parametrize("agent", [ME, None])
def test_each_refusal_adds_one_line_to_the_log(run_command, home, shfmt, agent):
    call = bash(home, "rm ~/NN/f # secret-word")
    assert run_command(call, agent=agent)
    reason = check_call(call, home, {SESSION_NAME: agent} if agent else {}, shfmt)
    [line] = log_lines(home)
    assert_utc(line["at"])
    assert (line["event"], line["agent"], line["cwd"]) == ("refused", agent, str(home / MINE))
    assert line["reason"] == reason.splitlines()[0]
    assert "secret-word" not in json.dumps(line)
    run_command(bash(home, "rm ~/NN/f"), agent=agent)
    assert len(log_lines(home)) == 2


@pytest.mark.parametrize("failure", ["not JSON", "unparsable command", "no shfmt", "failing shfmt"])
def test_when_the_check_fails_the_call_goes_ahead_and_the_failure_is_logged(run_command, home, failure):
    write = bash(home, "rm ~/NN/f # secret-word")
    if failure == "not JSON":
        answer = run_command("not json secret-word")
    elif failure == "unparsable command":
        answer = run_command(bash(home, "rm ~/NN/f; secret-word if then ("))
    elif failure == "no shfmt":
        answer = run_command(write, None)
    else:
        answer = run_command(write, stand_in(home, "exit 1"))
    assert answer is None
    [line] = log_lines(home)
    assert_utc(line["at"])
    assert line["event"] == "failed" and line["error"]
    assert "secret-word" not in json.dumps(line)


def test_shfmt_that_takes_longer_than_the_time_limit_is_a_failure(home, shfmt):
    slow = stand_in(home, f'/bin/sleep 0.3; exec {shfmt} "$@"')
    call = {"tool_name": "Bash", "cwd": str(home / MINE), "tool_input": {"command": "rm ~/NN/f"}}
    assert check_call(call, home, {SESSION_NAME: ME}, slow)
    with pytest.raises(Exception):  # noqa: B017 - the contract doesn't say which
        check_call(call, home, {SESSION_NAME: ME}, slow, shfmt_time_limit_s=0.05)


def test_shfmt_is_also_found_in_the_local_bin_folder(run_command, home, shfmt):
    (home / ".local/bin").mkdir(parents=True)
    (home / ".local/bin/shfmt").symlink_to(shfmt)
    assert run_command(bash(home, "rm ~/NN/f"), None)


def test_a_log_that_cannot_be_written_changes_no_answer(run_command, home):
    (home / ".local").write_text("a file where the log's folder should be")
    assert run_command(bash(home, "rm ~/NN/f"))
    assert run_command("not json") is None
