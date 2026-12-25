import io
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from nn.design_to_main.git_and_github.agent_tool_call_check import agent_tool_call_check as check

ME = "tools_manager"
REPO = Path(__file__).parents[6]


@pytest.fixture(scope="session")
def shfmt(tmp_path_factory) -> str:
    """The machine's shfmt, else the pinned one, installed for this run only."""
    found = shutil.which("shfmt")
    if found:
        return found
    folder = tmp_path_factory.mktemp("shfmt")
    environment = {**os.environ, "UV_TOOL_DIR": str(folder / "tools"), "UV_TOOL_BIN_DIR": str(folder / "bin")}
    subprocess.run(["uv", "tool", "install", "--quiet", "shfmt-py==4.3.0"], env=environment, check=True)
    return str(folder / "bin" / "shfmt")


@pytest.fixture
def home(tmp_path: Path) -> Path:
    for folder in ("NN/src", f"NN-worktrees/{ME}/src", "NN-worktrees/tools-manager-side", "NN-worktrees/tools-manager-86-hook", "NN-worktrees/pia_manager/src"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "NN/f").write_text("x\n")
    (tmp_path / "NN-worktrees/loose.md").write_text("x\n")
    return tmp_path


@pytest.fixture
def refusal(home, shfmt):
    def run(command: str, cwd: str = f"NN-worktrees/{ME}", agent: str | None = ME) -> str | None:
        environment = {check.AGENT_NAME_VARIABLE: agent} if agent else {}
        return check.check_call({"tool_name": "Bash", "cwd": str(home / cwd), "tool_input": {"command": command}}, home, environment, shfmt)

    return run


@pytest.mark.parametrize(
    "command",
    [
        "echo x > ~/NN/f",
        'echo x >> "$HOME/NN/f"',
        "cd ~/NN && echo x > f",
        "N=~/NN; cd $N; touch new",
        "echo x | tee -a ~/NN/f",
        "sed -i s/x/y/ ~/NN/f",
        "cd ~/NN; sed -Ei 's/x/y/' f",
        "perl -0777pi -e 's/x/y/' ~/NN/f",
        "cp a ~/NN/src/",
        "mv ~/NN/f /tmp/f",
        "rm -rf ~/NN/src",
        "cat > ../../NN/f <<'E'\nx\nE",
        "timeout 5 env A=1 rm ~/NN/f",
        "bash -c 'rm ~/NN/f'",
        "bash -lc 'rm ~/NN/f'",
        "env -u GH_TOKEN timeout -s KILL 5 rm ~/NN/f",
        "export D=~/NN; rm $D/f",
        "chmod -w ~/NN/f",
        "chmod 600 ~/NN/f",
        "if true; then rm ~/NN/f; fi",
        "x=$(touch ~/NN/g)",
    ],
)
def test_a_shell_write_in_the_shared_checkout_is_refused(refusal, command):
    message = refusal(command)
    assert "is the shared checkout" in message and f"on a branch named {ME}/TASK" in message


@pytest.mark.parametrize(
    "command",
    [
        "commit -am x",
        "switch -c a/b",
        "checkout HEAD~1",
        "add f",
        "merge origin/x",
        "pull origin some-branch",
        "switch --detach main",
        "switch -d main",
        "-c user.name=x commit -m x",
        "rebase x",
    ],
)
def test_git_that_changes_the_shared_checkout_is_refused(refusal, command):
    message = refusal(f"git -C ~/NN {command}")
    assert "stays on main" in message and f"git switch --no-track --create {ME}/TASK origin/main" in message
    assert refusal(f"cd ~/NN && git {command}")


@pytest.mark.parametrize(
    "command",
    [
        "git -C ~/NN pull --ff-only",
        "git -C ~/NN fetch -q; git -C ~/NN log --oneline -3",
        "git -C ~/NN switch main",
        "git -C ~/NN checkout -- f",
        "git -C ~/NN restore f && git -C ~/NN clean -f g",
        "git -C ~/NN merge --ff-only origin/main",
        "git -C ~/NN worktree add ~/NN-worktrees/tools_manager-x -b tools_manager/x origin/main",
        "git -C ~/NN worktree remove ~/NN-worktrees/pia_manager_old_task",
        "git -C ~/NN worktree remove --force ~/NN-worktrees/tools-manager-side",
        "git -C ~/NN branch -D tools_manager/x",
        "git config --show-origin --get-all core.hooksPath",
        "git config core.hooksPath",
        "git config --unset core.hooksPath",
        "git -C ~/NN pull --ff-only origin main",
        "pushd ~/NN; git log -1; popd; touch x",
        "f() { cd ~/NN; }; touch x",
        "cd ~/NN; truncate -s 0 /tmp/log; mkdir -m 700 /tmp/d; touch -d yesterday /tmp/x",
        "touch -r ~/NN/f x",
        "cd ~/NN && sleep 1 & touch x",
        "cd ~/NN | cat; touch x",
        "ln -s ~/NN/f",
        "perl -MList::Util=sum -ne print ~/NN/f",
        "git -C ~/NN rebase --abort",
        "cd ~/NN && rsync -a docs/ mac:backup/",
        "cat ~/NN/f > /tmp/f 2>&1; grep -rn x ~/NN 2>/dev/null",
        "cp ~/NN/f .",
        "cd ~/NN && uv run python -m x > /tmp/out",
        "chmod 600 f",
        "cd ~/NN; chmod 600 /tmp/f",
        "rm ~/NN-worktrees/loose.md",
        "rm -rf ~/NN/.venv",
        "touch ~/NN-worktrees/tools-manager-side/x",
        "touch ~/NN-worktrees/tools-manager-86-hook/x",
        "git commit -qam 'why --no-verify is bad'; git push -q origin HEAD",
        "git commit -m -n",
        "(cd ~/NN); touch x",
        "for d in ~/NN ~/x; do rm $d/f; done",
        "ssh mac 'rm ~/NN/f'",
        'echo "git push --no-verify"',
        "cd /tmp/scratch && git commit --no-verify -m x",
    ],
)
def test_ordinary_commands_go_through(refusal, command):
    assert refusal(command) is None


@pytest.mark.parametrize(
    "command",
    [
        "git push --no-verify --force origin x",
        "git commit --no-verify -m x",
        "git commit -nm x",
        "git commit -anm x",
        "git commit -mtest --no-verify",
        "git rebase -m --no-verify origin/main",
        "git -c core.hooksPath=/dev/null commit -m x",
        "git config core.hooksPath /x",
    ],
)
def test_skipping_the_git_hooks_is_refused(refusal, command):
    assert "would skip NN's Git hooks" in refusal(command)


@pytest.mark.parametrize("command", ["touch ~/NN-worktrees/pia_manager/x", "cd ~/NN-worktrees/pia_manager && ls | tee x", "rm -rf ~/NN-worktrees/pia_manager"])
@pytest.mark.parametrize("agent", [ME, None])
def test_a_write_in_another_agents_worktree_is_refused(refusal, command, agent):
    message = refusal(command, agent=agent)
    assert "another agent's worktree (pia_manager)" in message and "the call-agent skill says how" in message


def test_a_numbered_agent_is_another_agent(refusal, home):
    (home / "NN-worktrees/tools_manager_2").mkdir()
    assert "another agent's worktree (tools_manager_2)" in refusal("touch ~/NN-worktrees/tools_manager_2/x")
    assert refusal("touch ~/NN-worktrees/tools_manager_2/x", agent="tools_manager_2") is None


def test_the_folder_of_all_worktrees_is_guarded(refusal):
    assert "holds every agent's worktree" in refusal("rm -rf ~/NN-worktrees")


def test_git_in_another_agents_worktree_may_only_read(refusal):
    assert "another agent's worktree (pia_manager)" in refusal("git -C ~/NN-worktrees/pia_manager commit -am x")
    assert "without --force" in refusal("git -C ~/NN worktree remove --force ~/NN-worktrees/pia_manager_old_task")
    for force in ("", "--force"):
        assert "permanent worktree" in refusal(f"git -C ~/NN worktree remove {force} ~/NN-worktrees/pia_manager")
    assert "permanent worktree" in refusal("git -C ~/NN worktree remove pia_manager")
    assert "without --force" in refusal("git -C ~/NN worktree remove -ff ~/NN-worktrees/pia_manager_old_task")
    assert refusal("git -C ~/NN worktree remove --force tools-manager-side; git worktree remove --force /tmp/x/gone") is None
    for agent in ("nn-leader", "agent_systems_manager"):  # they retire agents
        assert refusal("git -C ~/NN worktree remove ~/NN-worktrees/pia_manager", agent=agent) is None
        assert "without --force" in refusal("git -C ~/NN worktree remove --force ~/NN-worktrees/pia_manager", agent=agent)
    assert refusal("git -C ~/NN-worktrees/pia_manager log; git -C ~/NN-worktrees/pia_manager stash list") is None


@pytest.mark.parametrize("command", ["branch -m x", "branch -M x", "branch --move x", "branch -m a b", "symbolic-ref HEAD refs/heads/x"])
@pytest.mark.parametrize("agent", [ME, None])
def test_changing_the_branch_of_another_agents_worktree_is_refused(refusal, command, agent):
    assert refusal(f"git -C ~/NN-worktrees/pia_manager {command}", agent=agent)
    assert refusal(f"cd ~/NN-worktrees/pia_manager && git {command}", agent=agent)
    assert refusal(f"git {command}", agent=agent) is None  # in the agent's own worktree


@pytest.mark.parametrize("command", ["symbolic-ref HEAD", "symbolic-ref --short HEAD", "branch", "branch --show-current"])
def test_reading_the_branch_of_another_agents_worktree_goes_through(refusal, command):
    assert refusal(f"git -C ~/NN-worktrees/pia_manager {command}") is None


def test_codex_ownership_comes_from_the_session_not_from_the_commands_folder(home, shfmt):
    mine, theirs = (str(home / "NN-worktrees" / name) for name in (ME, "pia_manager"))
    call = {"tool_name": "Bash", "cwd": theirs, "tool_input": {"command": "touch x"}}
    assert "another agent's worktree (pia_manager)" in check.check_call(call, home, {}, shfmt, mine)
    assert check.check_call(call, home, {}, shfmt, theirs) is None


def test_outside_any_worktree_only_the_shared_checkout_is_guarded(refusal):
    assert refusal("touch ~/NN-worktrees/pia_manager/x", cwd=".", agent=None) is None
    assert refusal("touch ~/NN/x", cwd=".", agent=None)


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


def test_every_clis_edit_tools_are_checked(home):
    target, own = str(home / "NN/f"), str(home / f"NN-worktrees/{ME}/f")
    cwd = str(home / f"NN-worktrees/{ME}")

    def patch(path: str) -> dict:
        return {"tool_name": "apply_patch", "cwd": cwd, "tool_input": {"command": f"*** Begin Patch\n*** Update File: {path}\n@@\n-x\n+y\n*** End Patch"}}

    calls = [
        lambda path: {"tool_name": "Edit", "cwd": cwd, "tool_input": {"file_path": path}},
        lambda path: {"tool_name": "Write", "cwd": cwd, "tool_input": {"file_path": path}},
        lambda path: {"tool_name": "NotebookEdit", "cwd": cwd, "tool_input": {"notebook_path": path}},
        patch,
        # As agy 1.6.4 sent them, captured from its own hook input.
        lambda path: {"cwd": cwd, "toolCall": {"name": "write_file", "args": {"Content": "hi", "Overwrite": True, "Path": path}}},
        lambda path: {"cwd": cwd, "toolCall": {"name": "edit_file", "args": {"Path": path, "Replacement": "three", "Target": "two"}}},
    ]
    for call in calls:
        assert "is the shared checkout" in check.check_call(call(target), home, {}, None)
        assert check.check_call(call(own), home, {}, None) is None
    assert check.check_call(patch("../../NN/f"), home, {}, None)


def test_a_command_that_cannot_be_parsed_is_logged_and_goes_through(monkeypatch, capsys, home, shfmt):
    call = {"tool_name": "Bash", "cwd": "/", "tool_input": {"command": "rm ~/NN/f; if then broken ("}}
    assert run_main(monkeypatch, capsys, home, call, shfmt) == ""
    assert "could not parse" in log_entry(home)["error"]


def run_main(monkeypatch, capsys, home: Path, call, shfmt: str | None) -> str:
    monkeypatch.setattr(check.Path, "home", lambda: home)
    monkeypatch.setattr(check.shutil, "which", lambda _: shfmt)
    monkeypatch.setattr("sys.stdin", io.StringIO(call if isinstance(call, str) else json.dumps(call)))
    assert check.main() == 0
    return capsys.readouterr().out


def log_entry(home: Path) -> dict:
    return json.loads((home / ".local/state/nn-agents/agent_tool_call_check.jsonl").read_text().splitlines()[-1])


def test_each_cli_gets_the_answer_it_understands_and_the_refusal_is_logged(monkeypatch, capsys, home, shfmt):
    command = "rm ~/NN/f"
    claude = json.loads(run_main(monkeypatch, capsys, home, {"tool_name": "Bash", "cwd": "/", "tool_input": {"command": command}}, shfmt))
    assert claude["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "is the shared checkout" in claude["hookSpecificOutput"]["permissionDecisionReason"]
    antigravity = json.loads(run_main(monkeypatch, capsys, home, {"cwd": "/", "toolCall": {"name": "run_command", "args": {"CommandLine": command}}}, shfmt))
    assert antigravity["decision"] == "deny" and "is the shared checkout" in antigravity["reason"]
    assert log_entry(home)["event"] == "refused"


@pytest.mark.parametrize("call", ["not json", {"tool_name": "Bash", "cwd": "/", "tool_input": {"command": "rm ~/NN/f"}}])
def test_a_failing_check_lets_the_call_go_and_logs_why(monkeypatch, capsys, home, call):
    assert run_main(monkeypatch, capsys, home, call, None) == ""
    assert log_entry(home)["event"] == "failed"


def test_every_cli_runs_the_check():
    script = str(Path(check.__file__).relative_to(REPO))
    for settings in (".claude/settings.json", ".codex/hooks.json", ".agents/hooks.json"):
        assert script in (REPO / settings).read_text()
