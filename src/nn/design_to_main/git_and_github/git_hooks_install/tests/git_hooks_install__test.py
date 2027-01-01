"""Sections 1 and 2 of git_and_github__contract, with the real git in scratch repos laid out like ~/NN and ~/NN-worktrees."""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from nn.design_to_main.git_and_github.git_hooks_install.git_hooks_install import install_git_hooks, run_git_hooks_install_cli
from nn.design_to_main.git_and_github.tests.missing_message__common import MESSAGES, MESSAGES_CODE, MISSING, assert_no_message_missing
from nn.design_to_main.git_and_github.tests.scratch_repo_copy__common import copy_scratch_repos
from nn.pinfo.directory_structure.path_rules.path_rules import GLOSSARY, ROSTER

ME, OTHER = "tools_manager", "pinfo_manager"
SESSION_NAME = "NN_AGENT_NAME"
MODULE = "nn.design_to_main.git_and_github.git_hooks_install"
FOLDER = Path(__file__).parents[1]
CHECK = "src/nn/design_to_main/git_and_github/git_hooks_install/git_hook_check.py"
HOOKS = ("pre-commit", "pre-merge-commit", "pre-push")
OURS = "Written by nn.design_to_main.git_and_github.git_hooks_install"
FOREIGN = "#!/bin/sh\nexit 0\n"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch, tmp_path):
    """No Git settings, session name or home folder of the machine that runs the tests."""
    for key in [key for key in os.environ if key.startswith(("GIT_", "CLAUDE", "NN_")) and key != "GIT_CONFIG_SYSTEM"]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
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
        self.messages = self.nn / Path(CHECK).parents[1] / MESSAGES  # those of the check that the hooks run

    def build(self) -> None:
        self.git(self.home, "init", "-q", "--template=", "--bare", "-b", "main", str(self.origin))
        self.git(self.home, "init", "-q", "--template=", "-b", "main", str(self.nn))
        self.git(self.nn, "remote", "add", "origin", str(self.origin))
        (self.nn / CHECK).parent.mkdir(parents=True)
        shutil.copy(FOLDER / "git_hook_check.py", self.nn / CHECK)
        for name in (MESSAGES_CODE, MESSAGES):
            shutil.copy(FOLDER.parent / name, (self.nn / CHECK).parents[1] / name)
        shutil.copy(FOLDER.parents[4] / "project_settings.json", self.nn)  # NN has one too, and stays as it is
        (self.nn / "f").write_text("0\n")
        (self.nn / ".gitignore").write_text("__pycache__/\n")  # as in the real repo, because the hooks' Python writes one
        self.git(self.nn, "add", ".")
        self.git(self.nn, "commit", "-qm", "first")
        self.git(self.nn, "push", "-q", "origin", "main")
        self.add_worktree(f"NN-worktrees/{ME}", f"{ME}/task")

    def git(self, cwd: Path, *arguments: str, agent: str | None = None, check: bool = True, **environment: str) -> subprocess.CompletedProcess:
        environment = {**os.environ, **environment} | ({SESSION_NAME: agent} if agent is not None else {})
        done = subprocess.run(["git", *arguments], cwd=cwd, env=environment, capture_output=True, text=True, errors="replace", check=False)
        assert done.returncode == 0 or not check, done.stderr
        if self.messages.exists():
            assert_no_message_missing(done.stderr)
        return done

    def add_worktree(self, path: str, branch: str | None, start: str = "main") -> Path:
        self.git(self.nn, "worktree", "add", "-q", *(["-b", branch] if branch else ["--detach"]), str(self.home / path), start)
        return self.home / path

    def commit(self, cwd: Path, text: str = "x", *options: str, agent: str | None = ME, check: bool = True, **environment: str) -> subprocess.CompletedProcess:
        (cwd / "f").write_text(text + "\n")
        return self.git(cwd, "commit", "-qam", text, *options, agent=agent, check=check, **environment)

    def prepare_commit(self, cwd: Path, text: str = "x") -> None:
        """A commit that only sets up a test. It skips the hooks, which would take most of its time."""
        self.commit(cwd, text, "--no-verify")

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
    assert_no_message_missing(printed.out + printed.err)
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


@pytest.mark.parametrize(("hook", "fault"), zip(HOOKS, ("missing", "out of date", "not executable"), strict=True))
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


@pytest.mark.parametrize(
    ("hook", "others", "options"), [("pre-commit", "missing", []), ("pre-merge-commit", "right", ["--dry-run"]), ("pre-push", "right", [])]
)
def test_another_programs_hook_blocks_the_install_and_nothing_is_written(bare_machine, capsys, hook, others, options):
    if others == "right":
        install_git_hooks(bare_machine.nn, dry_run=False)
    bare_machine.hooks.mkdir(exist_ok=True)
    (bare_machine.hooks / hook).write_text(FOREIGN)
    before = snapshot(bare_machine.home)
    code, result = install(capsys, "--repo", bare_machine.nn, *options)
    assert (code, result["output_state"], result["changed"], result["written"]) == (1, "blocked", False, [])
    assert snapshot(bare_machine.home) == before


@pytest.mark.parametrize(("scope", "value"), [("--local", ".git/hooks"), ("--global", "elsewhere")])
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


def test_a_repo_with_neither_the_check_nor_project_settings_is_blocked_and_nothing_is_written(bare_machine, capsys):
    (bare_machine.nn / CHECK).unlink()
    (bare_machine.nn / "project_settings.json").unlink()
    before = snapshot(bare_machine.home)
    code, result = install(capsys, "--repo", bare_machine.worktree)  # the worktree has both files, but the main checkout decides
    assert (code, result["output_state"], result["changed"], result["written"]) == (1, "blocked", False, [])
    assert "project_settings.json" in " ".join(result["reasons"]) and snapshot(bare_machine.home) == before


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
        (f"NN-worktrees/{OTHER}", f"{OTHER}/a", False, False),
        (f"NN-worktrees/{ME}-x", "fix", True, True),
        (f"NN-worktrees/{ME}-x", None, True, True),
        ("scratch", f"{OTHER}/a", False, False),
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
    machine.commit(machine.add_worktree("scratch", "fix"), agent="")


@pytest.mark.parametrize("agent", [ME, None])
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
    machine.prepare_commit(machine.worktree)
    before = machine.head(machine.nn)
    assert refused(machine.git(machine.nn, "merge", "--no-ff", "--no-edit", f"{ME}/task", agent=agent, check=False), "pre-merge-commit")
    assert machine.head(machine.nn) == before
    machine.git(machine.nn, "merge", "--abort")
    machine.git(machine.nn, "merge", "--ff-only", f"{ME}/task", agent=agent)
    assert machine.head(machine.nn) == machine.head(machine.worktree)
    machine.git(machine.worktree, "switch", "-qc", f"{ME}/next", "HEAD~1")
    machine.git(machine.worktree, "merge", "-q", "--no-ff", "--no-edit", f"{ME}/task", agent=agent)


@pytest.mark.parametrize("where", ["own worktree", "shared checkout"])
def test_a_commit_while_a_rebase_is_under_way_goes_through(machine, where):
    machine.git(machine.worktree, "switch", "-qc", f"{ME}/base")
    machine.prepare_commit(machine.worktree, "base")
    machine.git(machine.worktree, "switch", "-qc", f"{ME}/mine", "main")
    machine.prepare_commit(machine.worktree, "mine")
    place = machine.worktree
    if where == "shared checkout":
        machine.git(machine.worktree, "switch", "-q", "--detach")
        machine.git(machine.nn, "switch", "-q", f"{ME}/mine")
        place = machine.nn
    assert machine.git(place, "rebase", f"{ME}/base", agent=ME, check=False).returncode != 0
    (place / "f").write_text("both\n")
    machine.git(place, "commit", "-qam", "both", agent=ME)
    machine.git(place, "rebase", "--continue", agent=ME)
    assert machine.git(place, "show", f"{ME}/mine:f").stdout == "both\n"


# The check of the staged files, which a stand-in for changed_files_check plays


PASSED = {"output_state": "passed", "warnings": [], "reasons": []}
FINDINGS = {"output_state": "findings", "warnings": [], "reasons": ["a.md is in the wrong place", "b.md is too"]}
CAUSE = "ValueError: a rule is broken"  # the last line that a crashing check writes to stderr


def fake_changed_files_check(checkout: Path, answer: dict | str, code: int = 0, first: str = ":") -> Path:
    """Put a stand-in into checkout that runs first, prints answer and exits with code. Returns the file that notes each run."""
    runs, python = checkout.parent / "runs", checkout / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    (python.parent / "answer").write_text(answer if isinstance(answer, str) else json.dumps(answer))
    python.write_text(
        f'#!/bin/sh\n{{ echo "$@"; pwd -P; echo "PYTHONPATH=$PYTHONPATH"; git diff --cached --name-only; }} >> "{runs}"\n'
        f'{first}\ncat "{python.parent}/answer"\nexit {code}\n'
    )
    python.chmod(0o755)
    return runs


@pytest.mark.parametrize(("path", "agent"), [(f"NN-worktrees/{ME}-x", ME), ("scratch", None)])
def test_a_commit_with_findings_is_refused_with_each_reason_on_its_own_line(machine, path, agent):
    worktree = machine.add_worktree(path, f"{ME}/a")
    fake_changed_files_check(machine.nn, FINDINGS, 1)
    before = machine.head(worktree)
    done = machine.commit(worktree, agent=agent, check=False)
    assert refused(done, "pre-commit") and machine.head(worktree) == before
    first, second = FINDINGS["reasons"]
    lines = done.stderr.splitlines()
    assert [first in line for line in lines].count(True) == [second in line for line in lines].count(True) == 1
    assert not any(first in line and second in line for line in lines)


def test_the_commit_that_ends_a_merge_with_a_conflict_is_checked_too(machine):
    machine.prepare_commit(machine.worktree, "mine")
    other = machine.add_worktree("scratch", f"{ME}/b")
    machine.prepare_commit(other, "theirs")
    assert machine.git(machine.worktree, "merge", f"{ME}/b", agent=ME, check=False).returncode != 0
    fake_changed_files_check(machine.nn, FINDINGS, 1)
    assert refused(machine.commit(machine.worktree, "both", check=False), "pre-commit")
    shutil.rmtree(machine.nn / ".venv")
    fake_changed_files_check(machine.nn, PASSED)
    machine.commit(machine.worktree, "both")
    assert len(machine.git(machine.worktree, "rev-parse", "HEAD^@").stdout.split()) == 2


def test_a_commit_that_passes_the_check_goes_through_and_shows_its_warnings(machine):
    runs = fake_changed_files_check(machine.nn, PASSED | {"warnings": ["one rule was skipped", "so was another"]})
    done = machine.commit(machine.worktree)
    assert runs.exists() and "one rule was skipped" in done.stderr and "so was another" in done.stderr


def test_the_check_judges_what_the_commit_takes_in_the_worktree_that_commits(machine, monkeypatch):
    """git commit FILE makes a temporary index, which only GIT_INDEX_FILE names."""
    runs = fake_changed_files_check(machine.nn, PASSED)
    monkeypatch.setenv("PYTHONPATH", "elsewhere")
    (machine.worktree / "folder").mkdir()
    for name in ("left", "folder/taken"):
        (machine.worktree / name).write_text("x\n")
    machine.git(machine.worktree, "add", ".")
    machine.git(machine.worktree / "folder", "commit", "-qm", "x", "taken", agent=ME)
    arguments, folder, python_path, *staged = runs.read_text().splitlines()
    assert arguments == "-P -m nn.tools.changed_files_check check_changes --staged"
    assert Path(folder) == machine.worktree.resolve() and python_path == "PYTHONPATH=" and staged == ["folder/taken"]


def test_the_shared_checkouts_check_judges_not_the_worktrees_own(machine):
    fake_changed_files_check(machine.worktree, PASSED)
    fake_changed_files_check(machine.nn, FINDINGS, 1)
    assert refused(machine.commit(machine.worktree, check=False), "pre-commit")


def test_the_check_does_not_run_for_a_commit_refused_anyway_or_for_gits_own_merge_commit(machine):
    machine.prepare_commit(machine.worktree)
    machine.git(machine.worktree, "switch", "-qc", f"{ME}/next", "main")
    runs = fake_changed_files_check(machine.nn, FINDINGS, 1)
    machine.git(machine.worktree, "merge", "-q", "--no-ff", "--no-edit", f"{ME}/task", agent=ME)
    done = machine.commit(machine.nn, check=False)
    assert refused(done, "pre-commit") and FINDINGS["reasons"][0] not in done.stderr
    assert not runs.exists()


@pytest.mark.parametrize(
    ("answer", "code", "fault"),
    [
        ("no JSON", 1, "crash"),
        ("", 0, None),
        ("[]", 1, None),
        (PASSED, 1, None),
        (FINDINGS, 0, None),
        ({"output_state": "error", "warnings": ["a rule failed (no\npage). Tell its owner.", "so did another"], "reasons": ["No rule could judge."]}, 2, None),
        ({"output_state": "findings", "reasons": FINDINGS["reasons"]}, 1, None),
        ({"output_state": "passed", "warnings": []}, 0, None),
        (FINDINGS, 1, "missing"),
        (FINDINGS, 1, "not executable"),
        (FINDINGS, 1, "too slow"),
    ],
)
def test_when_the_staged_files_cannot_be_checked_one_line_says_so_and_the_commit_goes_through(machine, answer, code, fault):
    # Too slow: sleep is a child of the stand-in and keeps its stdout open, as a git that the real check runs would.
    first = {"too slow": "sleep 20", "crash": f'echo "Traceback:\n{CAUSE}" >&2'}.get(fault, ":")
    fake_changed_files_check(machine.nn, answer, code, first=first)
    python = machine.nn / ".venv/bin/python"
    if fault == "missing":
        python.unlink()
    elif fault == "not executable":
        python.chmod(0o644)
    before, start = machine.head(machine.worktree), time.monotonic()
    done = machine.commit(machine.worktree)
    [line] = done.stderr.splitlines()
    warnings = [warning.replace("\n", " ") for warning in answer.get("warnings", [])] if isinstance(answer, dict) else []
    assert all(words in line for words in ("changed_files_check failed", "commit goes on", "tools_manager", *warnings))
    assert fault != "crash" or CAUSE in line
    assert machine.head(machine.worktree) != before
    assert time.monotonic() - start < 15


def test_the_hook_understands_the_real_changed_files_check(machine):
    """If the two disagreed about the exit code or the JSON, every commit would go through with one line on stderr."""
    right, wrong = "src/nn/tools/sort_lines.py", "src/nn/tools/count-words.py"

    def commit(*paths: str) -> subprocess.CompletedProcess:
        for path in paths:
            (machine.worktree / path).parent.mkdir(parents=True, exist_ok=True)
            (machine.worktree / path).write_text(f"| `{ME}` | {path} |\n")
        machine.git(machine.worktree, "add", ".")
        return machine.git(machine.worktree, "commit", "-qm", "x", agent=ME, check=False)

    commit(GLOSSARY, ROSTER)
    machine.git(machine.worktree, "update-ref", "refs/remotes/origin/main", "HEAD")  # where the check reads these two pages
    (machine.nn / ".venv").symlink_to(sys.prefix)  # its python imports the package nn that is being tested
    done = commit(right)
    assert (done.returncode, done.stderr) == (0, "")
    before = machine.head(machine.worktree)
    done = commit(wrong)
    assert refused(done, "pre-commit") and machine.head(machine.worktree) == before
    command = [machine.nn / ".venv/bin/python", "-P", "-m", "nn.tools.changed_files_check", "check_changes", "--staged"]
    reasons = json.loads(subprocess.run(command, cwd=machine.worktree, capture_output=True, text=True, check=False).stdout)["reasons"]
    assert wrong in "".join(reasons) and all(reason in done.stderr for reason in reasons)


# What a refused commit says to do


def run_step(machine: Machine, done: subprocess.CompletedProcess, pattern: str, cwd: Path, agent: str | None = ME, **words: str) -> None:
    """Run the one command of a refusal that matches pattern, with its words to fill in replaced."""
    [command] = re.findall(pattern, done.stderr)
    for word, value in words.items():
        command = command.replace(word, value)
    environment = {**os.environ} | ({SESSION_NAME: agent} if agent else {})
    subprocess.run(["bash", "-c", f"set -o pipefail; {command}"], cwd=cwd, env=environment, check=True, capture_output=True)


def test_the_refusal_in_the_shared_checkout_moves_the_changes_to_the_agents_worktree(machine):
    (machine.nn / "gone").write_text("x\n")
    machine.git(machine.nn, "add", "gone")
    machine.git(machine.nn, "commit", "-qm", "gone", "--no-verify")
    machine.git(machine.worktree, "merge", "-q", "--ff-only", "main")
    (machine.nn / "gone").unlink()
    (machine.nn / "f").write_text("changed\n")
    (machine.nn / "new").write_text("new\n")
    (machine.nn / "binary").write_bytes(bytes(range(256)))
    (machine.nn / "strangers").write_text("another agent's stray change\n")
    machine.git(machine.nn, "add", "-A")
    done = machine.git(machine.nn, "commit", "-qm", "x", agent=ME, check=False)
    assert refused(done, "pre-commit") and f"{ME}/TASK" in done.stderr
    mine = "f new gone binary"
    changes = machine.git(machine.nn, "diff", "--cached", "--binary", "HEAD", "--", *mine.split()).stdout
    run_step(machine, done, r"git .*diff HEAD --binary -- FILES \| .*", machine.nn, FILES=mine)
    assert machine.git(machine.worktree, "diff", "--cached", "--binary", "HEAD").stdout == changes
    run_step(machine, done, r"git .*restore --staged --worktree FILES", machine.nn, FILES=mine)
    assert machine.git(machine.nn, "status", "--porcelain").stdout == "A  strangers\n"


def test_changes_that_do_not_fit_the_agents_worktree_stay_whole_in_the_shared_checkout(machine):
    machine.prepare_commit(machine.worktree, "the agent's own line")
    (machine.nn / "f").write_text("changed\n")
    (machine.nn / "new").write_text("new\n")
    machine.git(machine.nn, "add", "f", "new")
    done = machine.git(machine.nn, "commit", "-qm", "x", agent=ME, check=False)
    changes = machine.git(machine.nn, "diff", "--cached", "HEAD").stdout
    with pytest.raises(subprocess.CalledProcessError):
        run_step(machine, done, r"git .*diff HEAD --binary -- FILES \| .*", machine.nn, FILES="f new")
    assert not machine.git(machine.worktree, "status", "--porcelain").stdout
    assert machine.git(machine.nn, "diff", "--cached", "HEAD").stdout == changes and (machine.nn / "f").read_text() == "changed\n"


def test_the_refusal_of_a_merge_in_the_shared_checkout_ends_the_merge(machine):
    machine.prepare_commit(machine.worktree)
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


# Pushes


def test_ordinary_pushes_go_through(machine):
    machine.prepare_commit(machine.worktree)
    machine.push(f"{ME}/task")
    machine.prepare_commit(machine.worktree, "y")
    machine.push(f"{ME}/task")
    machine.push(f"HEAD:refs/heads/tools-manager/{'x'}")
    machine.push("HEAD:refs/heads/no-agent")
    machine.push("HEAD:main")
    head = machine.head(machine.worktree)
    assert {machine.remote(branch) for branch in (f"{ME}/task", "tools-manager/x", "no-agent", "main")} == {head}


def test_deleting_any_branch_and_moving_tags_go_through(machine):
    for agent in (ME, None):
        machine.push(f"HEAD:refs/heads/{OTHER}/x", agent=OTHER)
        machine.push("--delete", f"{OTHER}/x", agent=agent)
        assert not machine.remote(f"{OTHER}/x")
    machine.prepare_commit(machine.worktree)
    machine.git(machine.worktree, "tag", "t")
    machine.push("t")
    machine.git(machine.worktree, "switch", "-qc", f"{ME}/next", "main")
    machine.prepare_commit(machine.worktree, "y")
    machine.git(machine.worktree, "tag", "-f", "t")
    machine.push("--force", "t")
    assert machine.remote("t") == machine.head(machine.worktree)
    machine.push("--delete", "t")


def test_a_session_may_push_only_to_its_own_branches_whatever_the_worktree(machine):
    machine.prepare_commit(machine.worktree)
    for branch, agent in ((f"{OTHER}/x", ME), (f"{ME}_2/x", ME), (f"{ME}/x", OTHER)):
        assert refused(machine.push(f"HEAD:refs/heads/{branch}", agent=agent, check=False), "pre-push")
        assert not machine.remote(branch)


@pytest.mark.parametrize("agent", [ME, ""])
def test_a_push_that_updates_another_agents_branch_is_refused_too(machine, agent):
    machine.push(f"main:refs/heads/{OTHER}/x", agent=OTHER)
    machine.prepare_commit(machine.worktree)
    assert refused(machine.push(f"HEAD:refs/heads/{OTHER}/x", agent=agent, check=False), "pre-push")
    assert machine.remote(f"{OTHER}/x") == machine.remote("main")


@pytest.mark.parametrize(
    ("folder", "own", "others"),
    [
        (ME, [f"{ME}/x", "tools-manager/x"], [f"{OTHER}/x", f"{ME}_docs/x"]),
        (f"{ME}-docs", [f"{ME}/x", f"{ME}-docs/x"], [f"{OTHER}/x"]),
        (f"{ME}_2b", [f"{ME}/x"], []),
        (f"{ME}-2", [f"{ME}-2/x"], [f"{ME}/x"]),
        (f"{ME}s", [], [f"{ME}/x"]),
    ],
)
def test_without_a_session_name_the_worktrees_folder_tells_whose_branch_it_is(machine, folder, own, others):
    worktree = machine.worktree if folder == ME else machine.add_worktree(f"NN-worktrees/{folder}", f"{folder}/task")
    machine.prepare_commit(worktree)
    for branch in own:
        machine.push(f"HEAD:refs/heads/{branch}", agent=None, cwd=worktree)
        assert machine.remote(branch) == machine.head(worktree)
    for branch in others:
        assert refused(machine.push(f"HEAD:refs/heads/{branch}", agent=None, check=False, cwd=worktree), "pre-push")
        assert not machine.remote(branch)


@pytest.mark.parametrize(("place", "updates"), [("scratch", False), ("NN", True)])
def test_without_a_session_name_a_push_from_elsewhere_goes_through_with_one_line_that_says_so(machine, place, updates):
    checkout = machine.nn if place == "NN" else machine.add_worktree(place, "fix")
    if updates:
        machine.push(f"main:refs/heads/{OTHER}/x", agent=OTHER)
    machine.prepare_commit(machine.worktree)
    done = machine.push("-q", f"{ME}/task:refs/heads/{OTHER}/x", agent=None, cwd=checkout)
    [line] = done.stderr.splitlines()
    # The branch, that it wasn't checked, why, and who may push to it.
    assert all(part in line for part in (f"{OTHER}/x", "check", "NN-worktrees", "own agent")), line
    assert machine.remote(f"{OTHER}/x") == machine.head(machine.worktree)


def test_with_a_session_name_a_push_from_elsewhere_to_anothers_branch_is_refused(machine):
    assert refused(machine.push(f"HEAD:refs/heads/{OTHER}/x", cwd=machine.add_worktree("scratch", "fix"), check=False), "pre-push")


def test_the_refusal_of_a_push_to_anothers_branch_pushes_the_commit_to_ones_own(machine):
    machine.prepare_commit(machine.worktree)
    done = machine.push(f"HEAD:refs/heads/{OTHER}/x", check=False)
    assert OTHER in done.stderr
    run_step(machine, done, r"git push origin \S+", machine.worktree, TASK="mine")
    assert machine.remote(f"{ME}/mine") == machine.head(machine.worktree) and not machine.remote(f"{OTHER}/x")


def test_without_a_session_name_the_refusal_of_a_push_also_names_the_worktrees_folder(machine):
    worktree = machine.add_worktree(f"NN-worktrees/{ME}-docs", f"{ME}/docs")
    machine.prepare_commit(worktree)
    done = machine.push(f"HEAD:refs/heads/{OTHER}/x", agent=None, check=False, cwd=worktree)
    assert OTHER in done.stderr and f"{ME}-docs" in done.stderr and ":refs/heads/AGENT/TASK" in done.stderr
    run_step(machine, done, r"git push origin \S+", worktree, agent=None, AGENT=ME, TASK="mine")
    assert machine.remote(f"{ME}/mine") == machine.head(worktree) and not machine.remote(f"{OTHER}/x")


def test_one_refused_branch_stops_the_whole_push(machine):
    machine.prepare_commit(machine.worktree)
    assert refused(machine.push(f"HEAD:refs/heads/{OTHER}/x", f"HEAD:refs/heads/{ME}/fine", check=False), "pre-push")
    assert not machine.remote(f"{OTHER}/x") and not machine.remote(f"{ME}/fine")


# Projects other than NN. Their one hook runs the check of the home folder's NN.

READER = "src/nn/common/project_settings__common.py"
PROJECT_SETTINGS = {
    "main_branch": "trunk",
    "worktrees": "../project-worktrees",
    "setup": [],
    "checks": [],
    "tests": [["", "true"]],
    "required_test": "true",
    "test_selection": "all",
}


class Project(Machine):
    """A project beside NN, with its own main branch and worktrees folder. Its first commit is on GitHub, and no hook is installed."""

    def __init__(self, home: Path):
        super().__init__(home, shared="project")
        self.origin, self.worktree, self.settings = home / "project.git", home / "project-worktrees" / ME, self.nn / "project_settings.json"
        self.messages = home / "NN" / Path(CHECK).parents[1] / MESSAGES

    def build(self) -> None:
        self.git(self.home, "init", "-q", "--template=", "--bare", "-b", "trunk", str(self.origin))
        self.git(self.home, "init", "-q", "--template=", "-b", "trunk", str(self.nn))
        self.git(self.nn, "remote", "add", "origin", str(self.origin))
        self.settings.write_text(json.dumps(PROJECT_SETTINGS))
        (self.nn / "f").write_text("0\n")
        self.git(self.nn, "add", ".")
        self.git(self.nn, "commit", "-qm", "first")
        self.git(self.nn, "push", "-q", "origin", "trunk")
        self.add_worktree(f"project-worktrees/{ME}", f"{ME}/task", "trunk")


@pytest.fixture
def bare_project(bare_machine, monkeypatch) -> Project:
    """As in real use, only the home folder's NN can give the hook its settings reader: the hook's Python has no nn installed."""
    project = Project(bare_machine.home)
    project.build()
    for name in ("src/nn/__init__.py", "src/nn/common/__init__.py", READER):
        (bare_machine.nn / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(FOLDER.parents[4] / name, bare_machine.nn / name)
    programs = bare_machine.home / "programs"
    programs.mkdir()
    (programs / "python3").write_text(f'#!/bin/sh\nexec "{sys.executable}" -S "$@"\n')
    (programs / "python3").chmod(0o755)
    monkeypatch.setenv("PATH", f"{programs}:{os.environ['PATH']}")
    monkeypatch.delenv("PYTHONPATH", raising=False)
    return project


@pytest.fixture
def project(bare_project) -> Project:
    install_git_hooks(bare_project.nn, dry_run=False)
    return bare_project


def test_a_project_gets_only_the_pre_push_hook_and_only_that_one_of_another_program_blocks(bare_project, capsys):
    hook = bare_project.hooks / "pre-push"
    bare_project.hooks.mkdir()
    (bare_project.hooks / "pre-commit").write_text(FOREIGN)
    before = snapshot(bare_project.home)
    code, result = install(capsys, "--repo", bare_project.worktree)
    assert (code, result["output_state"], result["changed"], result["written"]) == (0, "installed", True, [str(hook)])
    after = snapshot(bare_project.home)
    assert {path for path in after if after[path] != before.get(path)} == {"project/.git/hooks/pre-push"} and before.keys() <= after.keys()
    assert install(capsys, "--repo", bare_project.nn)[1]["changed"] is False
    hook.write_text(FOREIGN)
    assert install(capsys, "--repo", bare_project.nn)[0] == 1 and hook.read_text() == FOREIGN


@pytest.mark.parametrize("place", ["own worktree", "main checkout"])
def test_nobody_pushes_to_or_deletes_a_projects_main_branch(project, place):
    cwd = project.worktree if place == "own worktree" else project.nn
    project.prepare_commit(cwd)
    before = project.remote("trunk")
    for refs in (["HEAD:trunk"], ["--force", "HEAD:trunk"], ["--delete", "trunk"], [f"HEAD:refs/heads/{ME}/fine", "HEAD:trunk"]):
        assert refused(project.push(*refs, cwd=cwd, check=False), "pre-push")
        assert project.remote("trunk") == before and not project.remote(f"{ME}/fine")


@pytest.mark.parametrize("branch", ["trunk", f"{OTHER}/x"])
def test_the_refusal_in_a_project_pushes_the_refused_commit_to_ones_own_branch(project, branch):
    project.prepare_commit(project.worktree)
    commit = project.head(project.worktree)
    project.prepare_commit(project.worktree, "later")
    done = project.push(f"{commit}:refs/heads/{branch}", check=False)
    assert refused(done, "pre-push") and "manager" in done.stderr
    run_step(project, done, r"git push origin [\w:/]+", project.worktree, OWNER=ME, TASK="mine")
    assert project.remote(f"{ME}/mine") == commit


def test_the_refusal_to_delete_a_projects_main_branch_gives_no_command(project):
    done = project.push("--delete", "trunk", check=False)
    assert refused(done, "pre-push") and "git push" not in done.stderr


@pytest.mark.parametrize("agent", [OTHER, None])
def test_in_a_project_the_worktrees_folder_and_never_the_session_tells_whose_branch_it_is(project, agent):
    project.push(f"HEAD:refs/heads/{OTHER}/old", "--no-verify")
    project.prepare_commit(project.worktree)
    for branch in (f"{OTHER}/x", f"{OTHER}/old"):
        before = project.remote(branch)
        assert refused(project.push(f"HEAD:refs/heads/{branch}", agent=agent, check=False), "pre-push")
        assert project.remote(branch) == before
    project.push(f"{ME}/task", agent=agent)
    project.prepare_commit(project.worktree, "y")
    project.git(project.worktree, "tag", "t")
    project.push(f"{ME}/task", "HEAD:refs/heads/no-owner", "t", f":{OTHER}/old", agent=agent)
    assert {project.remote(ref) for ref in (f"{ME}/task", "no-owner", "t")} == {project.head(project.worktree)} and not project.remote(f"{OTHER}/old")
    project.git(project.worktree, "commit", "-q", "--amend", "--no-verify", "-m", "again")
    project.push("--force", f"{ME}/task", agent=agent)
    assert project.remote() == project.head(project.worktree)


def test_a_push_from_a_projects_main_checkout_goes_through_with_one_line_that_the_owner_was_not_checked(project):
    project.prepare_commit(project.worktree)
    done = project.push("-q", f"{ME}/task:refs/heads/{OTHER}/x", cwd=project.nn)
    [line] = done.stderr.splitlines()
    assert f"{OTHER}/x" in line and "check" in line
    assert project.remote(f"{OTHER}/x") == project.head(project.worktree)


@pytest.mark.parametrize("fault", ["missing", "not JSON", "main_branch", "worktrees", "no reader"])
def test_a_project_whose_settings_cannot_be_read_from_its_main_checkout_refuses_every_push(project, fault):
    project.push(f"HEAD:refs/heads/{ME}/old")
    broken = project.home / "NN" / READER if fault == "no reader" else project.settings
    right = broken.read_text()
    if fault in ("missing", "no reader"):
        broken.unlink()
    else:
        broken.write_text("{" if fault == "not JSON" else json.dumps({name: value for name, value in PROJECT_SETTINGS.items() if name != fault}))
    project.prepare_commit(project.worktree)
    project.git(project.worktree, "tag", "t")
    before = project.git(project.origin, "for-each-ref").stdout
    for ref in ("HEAD:trunk", f"{ME}/task", "t", f":{ME}/old"):
        done = project.push(ref, check=False)
        assert refused(done, "pre-push") and "manager" in done.stderr and (fault == "no reader" or "project_settings.json" in done.stderr)
    assert project.git(project.origin, "for-each-ref").stdout == before
    broken.write_text(right)
    (project.worktree / "project_settings.json").write_text("{")  # the worktree's own file doesn't count
    project.push(f"{ME}/task")
    assert project.remote() == project.head(project.worktree)


def test_a_secret_is_refused_in_a_project_too_and_without_nns_check_the_hook_does_nothing(project):
    commit = commit_files(project, a=SECRET)
    assert refused_for_a_secret(project.push(f"{ME}/task", check=False), commit[:7])
    (project.home / "NN" / CHECK).unlink()
    project.push("HEAD:trunk")
    assert project.remote("trunk") == commit


# Pushes that would publish a secret. Every key is made up, and built at run time so that no line here holds a whole one.


NARROW, WIDE, DOTTED = "aB3dE5gH7j" * 9, "aB-3_dE5gH" * 9, "a.B-3_dE5g" * 9
# Kind, start, least number of characters after it, and characters that all count.
SHAPES = [
    *[("GitHub", start, 36, NARROW) for start in ("ghp_", "gho_", "ghu_", "ghs_", "ghr_")],
    ("GitHub", "ghs_", 36, DOTTED),
    ("GitHub", "github_pat_", 60, NARROW.replace("j", "_")),
    ("Google", "AIza", 35, WIDE),
    ("Google", "AQ.", 40, WIDE),
    ("Google", "ya29.", 30, WIDE),
    ("Google", "ya29.", 30, DOTTED),
    ("Google", "1//0", 30, WIDE),
    ("Google", "GOCSPX-", 24, WIDE),
    ("Anthropic", "sk-ant-", 40, WIDE),
    *[("OpenAI", start, 40, WIDE) for start in ("sk-proj-", "sk-svcacct-", "sk-admin-")],
    ("OpenAI", "sk-", 40, NARROW),
]
SECRET = "ghp_" + NARROW[:36]
DASHES = "-----"


def commit_files(machine: Machine, message: str = "x", cwd: Path | None = None, **files: str | bytes) -> str:
    """Commit files (NAME__txt="..." is NAME.txt) in the worktree, without the hooks, and return the commit."""
    cwd = cwd or machine.worktree
    for name, content in files.items():
        (cwd / name.replace("__", ".")).write_bytes(content if isinstance(content, bytes) else content.encode())
    machine.git(cwd, "add", "-A", agent=ME)
    machine.git(cwd, "commit", "-qm", message, "--no-verify")
    return machine.head(cwd)


def refused_for_a_secret(done: subprocess.CompletedProcess, *named: str, secret: str = SECRET) -> bool:
    """Whether the push was refused, with everything in named (a commit by its first 7 characters) and without the secret."""
    assert refused(done, "pre-push"), done.stderr
    missing = [text for text in named if not re.search(rf"(?<![0-9A-Za-z]){re.escape(text)}", done.stderr, re.IGNORECASE)]
    assert not missing, (missing, done.stderr)
    assert secret[-12:] not in done.stdout + done.stderr
    return True


def take_out_the_secret(machine: Machine, done: subprocess.CompletedProcess, *secret_commits: str, secret: str = SECRET) -> None:
    """Follow the refusal's commands."""
    tip, pushed = machine.head(machine.worktree), machine.remote()
    run_step(machine, done, r"git reset --soft [0-9a-f]+(?![0-9a-f^~])", machine.worktree)
    kept = machine.git(machine.worktree, "rev-list", "HEAD").stdout.split()
    assert not set(secret_commits) & set(kept) and (not pushed or pushed in kept)
    assert not machine.git(machine.worktree, "diff", tip).stdout and not machine.git(machine.worktree, "diff", "--cached", tip).stdout
    renamed = []
    for path in list(machine.worktree.iterdir()):
        if path.is_file() and path.name != ".git":
            path.write_text(path.read_text().replace(secret, "clean"))
            if secret in path.name:
                renamed.append(path.name.replace(secret, "clean"))
                path.rename(machine.worktree / renamed[-1])
    run_step(machine, done, r"git add --update", machine.worktree)
    if renamed:
        machine.git(machine.worktree, "add", *renamed)
    machine.git(machine.worktree, "commit", "-qm", "clean", agent=ME)
    machine.push(f"{ME}/task")
    head = machine.head(machine.worktree)
    assert machine.remote() == head and not machine.git(machine.worktree, "status", "--porcelain").stdout
    published = [f"{pushed}..{head}"] if pushed else [head]
    assert secret not in machine.git(machine.worktree, "log", "-m", "-p", "--stat=999", *published).stdout


@pytest.mark.parametrize("kind", ["GitHub", "Google", "Anthropic", "OpenAI"])
def test_each_shape_of_key_is_found_from_its_least_length_and_named(machine, kind):
    keys = [start + characters[:least] for company, start, least, characters in SHAPES if company == kind]
    written = [text for key in keys for text in (key, f'"{key}"', f"x={key}", f"x_{key}", key + "aaaa", *(f"x\\{letter}{key}" for letter in "nrt"))]
    files = {f"n{number}__txt": text + "\n" for number, text in enumerate(written)}
    commit = commit_files(machine, **files)
    done = machine.push(f"{ME}/task", check=False)
    assert refused_for_a_secret(done, kind, commit[:7], *[name.replace("__", ".") for name in files])
    assert not [key for key in keys if key[-12:] in done.stderr] and not machine.remote()


def test_each_private_key_is_found(machine):
    names = ["", "RSA ", "EC ", "DSA ", "OPENSSH ", "ENCRYPTED "]
    files = {f"n{number}__txt": f"{DASHES}BEGIN {name}PRIVATE KEY{DASHES}\nabc\n" for number, name in enumerate(names)}
    files["pgp__txt"] = f"{DASHES}BEGIN PGP PRIVATE KEY BLOCK{DASHES}\nabc\n"
    commit = commit_files(machine, **files)
    assert refused_for_a_secret(machine.push(f"{ME}/task", check=False), "private key", commit[:7], *[name.replace("__", ".") for name in files])


def test_what_only_looks_like_a_secret_goes_through(machine):
    lines = []
    for _, start, least, characters in SHAPES:
        key = start + characters[:least]
        lines += [key[:-1], "x" + key, "n" + key, "\\x" + key, "7" + key, key[:-1] + "\n" + key[-1:], key[:-1] + "!" + key[len(start) :]]
        if characters is NARROW and start != "ghs_":
            lines.append(start + NARROW[: least - 1] + "-" + NARROW)
    lines += [f"{DASHES}BEGIN {name}{DASHES}" for name in ("PUBLIC KEY", "CERTIFICATE", "PGP PUBLIC KEY BLOCK", "PGP MESSAGE")]
    lines += ["password = 'hunter2hunter2'", "AKIA" + "ABCDEFGH23456777"]
    commit_files(machine, "\n".join(["x", "", *lines]), near__txt="\n".join(lines) + "\n")
    machine.push(f"{ME}/task")
    assert machine.remote() == machine.head(machine.worktree)


def test_a_secret_in_a_name_or_a_tags_message_is_not_looked_for(machine):
    commit_files(machine, **{SECRET: "x\n"})
    machine.git(machine.worktree, "tag", "-am", SECRET, "t")
    (machine.worktree / "loose").write_text(SECRET)
    machine.git(machine.worktree, "tag", "file", machine.git(machine.worktree, "hash-object", "-w", "loose").stdout.strip())
    machine.push("t", "file", f"HEAD:refs/heads/{ME}/{SECRET}")
    assert machine.remote("t") and machine.remote(f"{ME}/{SECRET}")


def test_the_refusal_names_the_line_in_the_file(machine):
    commit_files(machine, **{"moved.txt": "".join(f"old {number}\n" for number in range(900))})
    machine.push("--no-verify", f"{ME}/task")
    moved = [f"old {number}\n" for number in range(900)][10:]
    moved.insert(416, SECRET + "\n")
    commit = commit_files(
        machine,
        **{
            "moved.txt": "".join(moved),
            "plus.txt": "x\n" * 522 + f"++ {SECRET}",
            "a b.txt": "x\fy\u2028z\n" * 630 + SECRET + "\n",
        },
    )
    done = machine.push(f"{ME}/task", check=False)
    assert refused_for_a_secret(done, commit[:7], "moved.txt", "plus.txt", "a b.txt")
    assert all(re.search(rf"\b{number}\b", done.stderr) for number in (417, 523, 631)), done.stderr


def test_a_file_is_named_whatever_its_name_holds(machine):
    plain = ["caf\u00e9.txt", "a -> b.txt"]
    quoted = {'quo"te.txt': r'"quo\"te.txt"', "back\\slash.txt": r'"back\\slash.txt"', "ta\tb.txt": r'"ta\tb.txt"'}
    commit_files(machine, **dict.fromkeys([*plain, *quoted], SECRET), **{f"{SECRET}.txt": SECRET})
    assert refused_for_a_secret(machine.push(f"{ME}/task", check=False), *plain, *quoted.values(), "<secret>.txt")


def test_a_token_in_a_file_name_is_never_shown_and_can_be_renamed_away(machine):
    keys = [start + characters[:least] for _, start, least, characters in SHAPES if "/" not in start]
    commit = commit_files(machine, **{f"backup{key}.json": SECRET for key in keys})
    done = machine.push(f"{ME}/task", check=False)
    assert refused_for_a_secret(done, commit[:7]) and done.stderr.count("backup<secret>") == len(set(keys))
    assert not [key for key in keys if key[-12:] in done.stderr]
    machine.git(machine.worktree, "reset", "-q", "--hard", "main")
    commit = commit_files(machine, **{f"backup{SECRET}.json": SECRET, f"{SECRET}.txt": "x\n"})
    done = machine.push(f"{ME}/task", check=False)
    assert refused_for_a_secret(done, commit[:7])
    take_out_the_secret(machine, done, commit)


def test_the_end_of_a_token_with_dots_is_not_shown(machine):
    key = "ghs_" + NARROW[:36] + ".tail1tail2tail3"
    commit = commit_files(machine, **{f"{key}.json": f"x={key}\n"})
    done = machine.push(f"{ME}/task", check=False)
    assert refused_for_a_secret(done, commit[:7], "<secret>") and "tail" not in done.stdout + done.stderr


def test_a_token_in_a_branch_name_is_not_shown_in_the_refusal(machine):
    commit_files(machine, a="x\n")
    done = machine.push(f"HEAD:refs/heads/{OTHER}/x{SECRET}", check=False)
    assert refused_for_a_secret(done, "x<secret>") and SECRET[:20] not in done.stderr


def test_a_secret_committed_before_a_merge_of_the_remote_branch_can_be_taken_out_and_keeps_the_remote_commit(machine):
    machine.push("--no-verify", f"{ME}/task")
    machine.git(machine.worktree, "switch", "-qc", f"{ME}/elsewhere")
    theirs = commit_files(machine, theirs="x\n")
    machine.push("--no-verify", f"HEAD:{ME}/task")
    machine.git(machine.worktree, "switch", "-q", f"{ME}/task")
    commit = commit_files(machine, a=SECRET)
    machine.git(machine.worktree, "merge", "-q", "--no-verify", "--no-edit", f"origin/{ME}/task", agent=ME)
    assert machine.git(machine.worktree, "rev-parse", "HEAD^2").stdout.strip() == theirs == machine.remote()
    done = machine.push(f"{ME}/task", check=False)
    assert refused_for_a_secret(done, commit[:7])
    take_out_the_secret(machine, done, commit)
    assert machine.remote_has(theirs)


def test_a_branch_name_that_cannot_be_decoded_does_not_hide_a_secret(machine):
    """The installed hook gets on stdin what git would send it, because a Mac's file system can't hold such a branch."""
    clean = machine.head(machine.worktree)
    commit = commit_files(machine, a=SECRET)
    branch, none = f"refs/heads/{ME}/caf".encode() + b"\xe9", "0" * 40

    def run_hook(*lines: bytes) -> subprocess.CompletedProcess:
        environment = {**os.environ, SESSION_NAME: ME}
        command = [str(machine.hooks / "pre-push"), "origin", str(machine.origin)]
        done = subprocess.run(command, input=b"".join(lines), cwd=machine.worktree, env=environment, capture_output=True, check=False)
        return subprocess.CompletedProcess(command, done.returncode, done.stdout.decode(errors="replace"), done.stderr.decode(errors="replace"))

    def line(new: str, old: str, ref: bytes = branch) -> bytes:
        return b"%s %s %s %s\n" % (ref, new.encode(), ref, old.encode())

    assert not refused(run_hook(line(clean, none)), "pre-push")
    task = f"refs/heads/{ME}/task".encode()
    for lines in ([line(commit, none)], [line(commit, clean)], [line(clean, none), line(commit, none, task)]):
        assert refused_for_a_secret(run_hook(*lines), commit[:7])


@pytest.mark.parametrize(
    "setting",
    [
        None,
        "color.ui=always",
        "core.bigFileThreshold=1",
        "diff.external=true",
        "diff.hide.textconv=true",
        "diff.noprefix=true",
        "format.pretty=oneline",
        "i18n.logOutputEncoding=UTF-16",
        "log.showRoot=false",
    ],
)
def test_every_kind_of_file_is_read_whatever_the_git_settings(machine, setting):
    if setting:
        machine.git(machine.worktree, "config", "--global", *setting.split("="))
    if setting == "log.showRoot=false":
        machine.git(machine.worktree, "switch", "-q", "--orphan", f"{ME}/new")
    files = {"nul__bin": bytes(range(256)) + b"\n" + SECRET.encode() + b"\n\0", "marked__txt": SECRET, "converted__dat": SECRET, "plain__txt": SECRET}
    commit_files(machine, SECRET, **{".gitattributes": "marked.txt -diff\n*.dat diff=hide\n"}, **files)
    done = machine.push(f"HEAD:refs/heads/{ME}/new", check=False)
    assert refused_for_a_secret(done, "git reset --soft", "commit message", *[name.replace("__", ".") for name in files])


def test_a_secret_in_a_commit_message_is_refused_until_it_is_amended_out(machine):
    commit = commit_files(machine, f"subject\n\nbody\n{SECRET}", a="x\n")
    done = machine.push(f"{ME}/task", check=False)
    assert refused_for_a_secret(done, commit[:7], "commit message", "two strings", "nn-leader", "identity_and_security_manager")
    take_out_the_secret(machine, done, commit)


@pytest.mark.parametrize("pushed_before", [False, True])
def test_a_secret_that_a_later_commit_removes_is_refused_until_it_is_taken_out_of_every_commit(machine, pushed_before):
    commit_files(machine, clean="1\n")
    if pushed_before:
        machine.push("--no-verify", f"{ME}/task")
    commit_files(machine, clean="2\n")
    first = commit_files(machine, a=SECRET)
    second = commit_files(machine, a="x\n", b=SECRET)
    commit_files(machine, b="x\n", c="x\n")
    done = machine.push(f"{ME}/task", check=False)
    assert refused_for_a_secret(done, first[:7], second[:7])
    take_out_the_secret(machine, done, first, second)


@pytest.mark.parametrize(("pushed_before", "sides"), [(False, 1), (True, 2)])
def test_secrets_on_merged_side_branches_can_be_taken_out_as_the_refusal_says(machine, pushed_before, sides):
    commits = []
    for side in range(sides):
        machine.git(machine.worktree, "switch", "-qc", f"{ME}/side{side}", "main")
        commit_files(machine, **{f"clean{side}": "x\n"})
        commits.append(commit_files(machine, **{f"side{side}": SECRET}))
    machine.git(machine.worktree, "switch", "-q", f"{ME}/task")
    commit_files(machine, mine="x\n")
    if pushed_before:
        machine.push("--no-verify", f"{ME}/task")
    for side in range(sides):
        machine.git(machine.worktree, "merge", "-q", "--no-verify", "--no-edit", f"{ME}/side{side}", agent=ME)
        commit_files(machine, **{f"after{side}": "x\n"})
    done = machine.push(f"{ME}/task", check=False)
    assert refused_for_a_secret(done, *[commit[:7] for commit in commits], *[f"side{side}" for side in range(sides)])
    take_out_the_secret(machine, done, *commits)


def test_every_push_that_would_publish_a_secret_is_refused_whole_and_changes_nothing(machine):
    machine.push(f"HEAD:refs/heads/{ME}/old")
    commit = commit_files(machine, a=SECRET)
    machine.git(machine.worktree, "tag", "light")
    machine.git(machine.worktree, "tag", "-am", "x", "annotated")
    before = snapshot(machine.home)
    for refs, agent in (
        ([f"{ME}/task"], ME),
        ([f"{ME}/task"], None),
        (["--force", f"{ME}/task"], ME),
        (["light"], None),
        (["annotated"], ME),
        (["HEAD:main"], None),
        ([f"main:refs/heads/{ME}/fine", f"{ME}/task"], ME),
        ([f"{ME}/task", f":{ME}/old"], None),
    ):
        assert refused_for_a_secret(machine.push(*refs, agent=agent, check=False), commit[:7]), refs
    assert refused_for_a_secret(machine.push(f"HEAD:refs/heads/{OTHER}/x", agent=None, check=False), commit[:7])
    assert snapshot(machine.home) == before


def test_a_secret_on_a_fetched_remote_branch_is_not_refused_again(machine):
    commit_files(machine, SECRET, a=SECRET, b="x\n")
    machine.push("--no-verify", f"HEAD:refs/heads/{OTHER}/x")
    machine.push(f"HEAD:refs/heads/{ME}/same")
    commit_files(machine, a="x\n", b="y\n")
    machine.push(f"{ME}/task")
    assert machine.remote() == machine.head(machine.worktree)


def test_a_secret_that_only_the_pushed_branch_has_is_refused_on_another_branch(machine):
    commit = commit_files(machine, a=SECRET)
    machine.push("--no-verify", f"{ME}/task")
    machine.git(machine.worktree, "update-ref", "-d", f"refs/remotes/origin/{ME}/task")
    commit_files(machine, a="x\n")
    assert refused_for_a_secret(machine.push(f"HEAD:refs/heads/{ME}/next", check=False), commit[:7])
    machine.push(f"{ME}/task")
    assert machine.remote() == machine.head(machine.worktree)


@pytest.mark.parametrize("conflict", [False, True])
def test_merging_a_published_secret_goes_through(machine, conflict):
    machine.git(machine.worktree, "switch", "-qc", f"{ME}/base")
    commit_files(machine, f=SECRET + "\n")
    machine.push("--no-verify", "HEAD:main")
    machine.git(machine.worktree, "switch", "-q", f"{ME}/task")
    commit_files(machine, **{"f" if conflict else "g": "mine\n"})
    merged = machine.git(machine.worktree, "merge", "-q", "--no-verify", "--no-edit", "origin/main", agent=ME, check=False)
    assert (merged.returncode != 0) is conflict
    if conflict:
        commit_files(machine, f=SECRET + "\n")
    machine.push(f"{ME}/task")
    assert machine.remote() == machine.head(machine.worktree)


@pytest.mark.parametrize("first_parent_has_it", [False, True])
def test_a_merge_of_three_parents_may_bring_a_published_secret_only_from_the_first(machine, first_parent_has_it):
    machine.git(machine.worktree, "switch", "-qc", f"{ME}/published")
    commit_files(machine, theirs=SECRET)
    machine.push("--no-verify", f"{ME}/published")
    machine.git(machine.worktree, "switch", "-qc", f"{ME}/side", "main")
    commit_files(machine, side="x\n")
    machine.git(machine.worktree, "switch", "-q", f"{ME}/task")
    if first_parent_has_it:
        machine.git(machine.worktree, "reset", "-q", "--hard", f"{ME}/published")
    commit_files(machine, mine="x\n")
    machine.git(machine.worktree, "switch", "-qc", f"{ME}/other", "main")
    commit_files(machine, other="x\n")
    machine.git(machine.worktree, "switch", "-q", f"{ME}/task")
    machine.git(machine.worktree, "merge", "-q", "--no-verify", "--no-edit", f"{ME}/side", f"{ME}/{'other' if first_parent_has_it else 'published'}", agent=ME)
    commit = machine.head(machine.worktree)
    assert len(machine.git(machine.worktree, "rev-parse", "HEAD^@").stdout.split()) == 3
    done = machine.push(f"{ME}/task", check=False)
    if first_parent_has_it:
        assert machine.remote() == commit, done.stderr
    else:
        assert refused_for_a_secret(done, commit[:7], "theirs")


@pytest.mark.parametrize("replaced", ["HEAD", "HEAD:a"])
def test_git_replace_does_not_hide_a_secret(machine, replaced):
    commit_files(machine, a="clean\n")
    clean = machine.git(machine.worktree, "rev-parse", replaced).stdout.strip()
    commit = commit_files(machine, a=SECRET)
    machine.git(machine.worktree, "replace", machine.git(machine.worktree, "rev-parse", replaced).stdout.strip(), clean)
    assert machine.git(machine.worktree, "show", "HEAD:a").stdout == "clean\n"
    assert refused_for_a_secret(machine.push(f"{ME}/task", check=False), commit[:7])


@pytest.mark.parametrize(("sides", "place"), [(1, "file"), (2, "file"), (1, "message")])
def test_a_secret_that_a_merge_commit_itself_adds_is_refused(machine, sides, place):
    for side in range(sides):
        machine.git(machine.worktree, "switch", "-qc", f"{ME}/side{side}", "main")
        commit_files(machine, **{f"side{side}": "x\n"})
    machine.git(machine.worktree, "switch", "-q", f"{ME}/task")
    commit_files(machine, mine="x\n")
    machine.git(machine.worktree, "merge", "-q", "--no-commit", *[f"{ME}/side{side}" for side in range(sides)], agent=ME)
    commit = commit_files(machine, SECRET if place == "message" else "merge", mine=SECRET if place == "file" else "x\n")
    assert len(machine.git(machine.worktree, "rev-parse", "HEAD^@").stdout.split()) == sides + 1
    assert refused_for_a_secret(machine.push(f"{ME}/task", check=False), commit[:7], "mine" if place == "file" else "commit message")
    machine.git(machine.worktree, "restore", "--source", "HEAD^", "mine")
    machine.git(machine.worktree, "commit", "-qa", "--amend", "-m", "clean", agent=ME)
    machine.push(f"{ME}/task")


def test_when_the_search_for_secrets_fails_the_push_is_refused(machine):
    commit_files(machine, **{SECRET: "harmless\n"})
    blob = machine.git(machine.worktree, "rev-parse", f"HEAD:{SECRET}").stdout.strip()
    (machine.nn / ".git/objects" / blob[:2] / blob[2:]).unlink()
    done = machine.push(f"{ME}/task", check=False)
    assert refused_for_a_secret(done) and "2.36" in done.stderr


def test_without_the_messages_file_what_is_refused_stays_refused_and_no_secret_shows(machine):
    (machine.nn / CHECK).parents[1].joinpath(MESSAGES).unlink()
    done = machine.commit(machine.nn, check=False)
    assert refused(done, "pre-commit") and done.returncode == 1 and MISSING in done.stderr
    commit = commit_files(machine, **{f"backup{SECRET}.json": SECRET})
    for branch in (f"{ME}/task", f"{ME}/x{SECRET}", f"{OTHER}/x{SECRET}"):
        done = machine.push(f"HEAD:refs/heads/{branch}", check=False)
        assert refused_for_a_secret(done, commit[:7], "git_and_github_manager") and MISSING in done.stderr and not machine.remote(branch)


def test_without_the_messages_file_no_private_name_shows_and_what_is_allowed_goes_on(private_machine):
    machine = private_machine
    (machine.nn / CHECK).parents[1].joinpath(MESSAGES).unlink()
    machine.commit(machine.worktree)
    machine.push(f"{ME}/task")
    done = machine.push(f"{ME}/task:refs/heads/{OTHER}/x", agent=None, cwd=machine.nn)
    assert MISSING in done.stderr and machine.remote(f"{OTHER}/x") == machine.head(machine.worktree)
    before = machine.remote()
    commit_files(machine, PRIVATE_NAME, **{f"{PRIVATE_NAME}.txt": PRIVATE_NAME})
    for branch in (f"{ME}/task", f"{ME}/{PRIVATE_NAME}", f"{OTHER}/{PRIVATE_NAME}"):
        done = machine.push(f"HEAD:refs/heads/{branch}", check=False)
        assert refused(done, "pre-push") and MISSING in done.stderr
        assert PRIVATE_NAME.lower() not in done.stderr.lower()
    assert machine.remote() == before and not machine.remote(f"{ME}/{PRIVATE_NAME}")


def test_with_a_git_older_than_2_36_only_pushes_without_new_commits_go_through(machine, tmp_path):
    """The hook finds git in git's own program folder before PATH, so the old git goes there."""
    real = Path(machine.git(tmp_path, "--exec-path").stdout.strip())
    programs = tmp_path / "programs"
    programs.mkdir()
    for program in real.iterdir():
        if program.name != "git":
            (programs / program.name).symlink_to(program)
    (programs / "git").write_text(
        "#!/bin/sh\n"
        'for argument; do case "$argument" in\n'
        "version|--version|-v) echo git version 2.35.1; exit;;\n"
        '--diff-merges=remerge|--diff-merges=r) echo "fatal: unrecognized argument: $argument" >&2; exit 128;;\n'
        f'esac; done\nexec {shutil.which("git")} "$@"\n'
    )
    (programs / "git").chmod(0o755)
    machine.push(f"HEAD:refs/heads/{ME}/old")
    commit_files(machine, a="harmless\n")
    old = {"agent": ME, "check": False, "GIT_EXEC_PATH": str(programs)}
    done = machine.git(machine.worktree, "push", "origin", f"{ME}/task", **old)
    assert refused(done, "pre-push") and "2.36" in done.stderr and not machine.remote()
    assert not refused(machine.git(machine.worktree, "push", "origin", "--delete", f"{ME}/old", **old), "pre-push")


# Pushes that would publish something of a private project. The project is made up.


PRIVATE_CHECK = "src/nn/identity_and_security/private_project_check/private_project_check.py"
PRIVATE_NAME = "Quillfernatlas"
PRIVATE_FILE = bytes(range(256)) * 2


@pytest.fixture
def private_machine(machine) -> Machine:
    """A machine with a list of one private project, whose folder holds one binary file."""
    (machine.nn / PRIVATE_CHECK).parent.mkdir(parents=True)
    shutil.copy(FOLDER.parents[2] / "identity_and_security/private_project_check/private_project_check.py", machine.nn / PRIVATE_CHECK)
    project = machine.home / "Projects/secret_project"
    project.mkdir(parents=True)
    (project / "map.bin").write_bytes(PRIVATE_FILE)
    private_list(machine).parent.mkdir(parents=True)
    private_list(machine).write_text(json.dumps({"projects": [{"names": [PRIVATE_NAME], "folders": ["~/Projects/secret_project"], "false_alarms": []}]}))
    return machine


def private_list(machine: Machine) -> Path:
    return machine.home / ".config/nn-agents/private_projects.json"


def refused_as_private(done: subprocess.CompletedProcess, *named: str) -> bool:
    assert PRIVATE_NAME.lower() not in (done.stdout + done.stderr).lower()
    return refused_for_a_secret(done, "external_projects_manager", *named, secret=PRIVATE_NAME)


@pytest.mark.parametrize(
    ("message", "files", "named"),
    [
        ("x", {"a__txt": f"1\n2\nsee {PRIVATE_NAME.upper()}\n"}, ["a.txt", "3"]),
        (f"for {PRIVATE_NAME}", {"a__txt": "x\n"}, ["commit message"]),
        ("x", {f"{PRIVATE_NAME}__txt": "x\n"}, []),
        ("x", {"copy__bin": PRIVATE_FILE}, ["copy.bin"]),
    ],
)
def test_a_commit_that_holds_something_private_is_refused_also_when_a_later_one_removes_it(private_machine, message, files, named):
    commit = commit_files(private_machine, message, **files)
    private_machine.git(private_machine.worktree, "tag", "t")
    private_machine.git(private_machine.worktree, "rm", "-q", *[name.replace("__", ".") for name in files])
    commit_files(private_machine, b="x\n")
    for ref, agent in ((f"{ME}/task", ME), ("t", None)):
        assert refused_as_private(private_machine.push(ref, agent=agent, check=False), commit[:7], *named)
        assert not private_machine.remote(ref)


def test_a_private_file_that_a_commit_only_renames_or_puts_in_the_place_of_another_is_refused(private_machine):
    commit_files(private_machine, old__bin=PRIVATE_FILE)
    private_machine.push("--no-verify", f"{ME}/task")
    private_machine.git(private_machine.worktree, "mv", "old.bin", "new.bin")
    commit = commit_files(private_machine)
    changed = commit_files(private_machine, f=PRIVATE_FILE)
    assert refused_as_private(private_machine.push(f"{ME}/task", check=False), commit[:7], "new.bin", changed[:7])


def test_a_merge_may_bring_a_published_private_file_but_not_add_one_itself(private_machine):
    private_machine.git(private_machine.worktree, "switch", "-qc", f"{ME}/base")
    commit_files(private_machine, theirs__bin=PRIVATE_FILE)
    private_machine.push("--no-verify", "HEAD:main")
    private_machine.git(private_machine.worktree, "switch", "-q", f"{ME}/task")
    commit_files(private_machine, mine="x\n")
    private_machine.git(private_machine.worktree, "merge", "-q", "--no-commit", "origin/main", agent=ME)
    commit = commit_files(private_machine, "merge", copy__bin=PRIVATE_FILE)
    assert len(private_machine.git(private_machine.worktree, "rev-parse", "HEAD^@").stdout.split()) == 2
    done = private_machine.push(f"{ME}/task", check=False)
    assert refused_as_private(done, commit[:7], "copy.bin") and "theirs.bin" not in done.stderr
    private_machine.git(private_machine.worktree, "rm", "-q", "copy.bin")
    private_machine.git(private_machine.worktree, "commit", "-q", "--amend", "--no-edit", agent=ME)
    private_machine.push(f"{ME}/task")
    assert private_machine.remote() == private_machine.head(private_machine.worktree)


def test_the_steps_of_the_refusal_take_everything_private_out(private_machine):
    commit_files(private_machine, clean="x\n")
    commit = commit_files(private_machine, f"for {PRIVATE_NAME}", **{f"{PRIVATE_NAME}__txt": f"{PRIVATE_NAME}\n", "a__txt": f"{PRIVATE_NAME}\n"})
    commit_files(private_machine, clean="y\n")
    done = private_machine.push(f"{ME}/task", check=False)
    assert refused_as_private(done, commit[:7])
    take_out_the_secret(private_machine, done, commit, secret=PRIVATE_NAME)


def test_a_private_name_of_a_branch_or_tag_counts_only_on_the_remote_and_can_be_deleted_there(private_machine):
    branch = f"{ME}/{PRIVATE_NAME}"
    private_machine.git(private_machine.worktree, "switch", "-qc", branch)
    private_machine.git(private_machine.worktree, "tag", PRIVATE_NAME)
    for ref in (branch, PRIVATE_NAME):
        done = private_machine.push(ref, check=False)
        assert refused_as_private(done, "another name") and "git reset" not in done.stderr
        assert not private_machine.remote(ref)
    private_machine.push(f"HEAD:refs/heads/{ME}/clean")
    private_machine.push("--no-verify", branch)
    private_machine.push("--delete", branch)
    assert private_machine.remote(f"{ME}/clean") and not private_machine.remote(branch)
    commit = commit_files(private_machine, a__txt=f"{PRIVATE_NAME}\n")
    assert refused_as_private(private_machine.push(branch, check=False), commit[:7], "git reset --soft", "another name")


def test_harmless_and_published_text_goes_through_and_without_the_list_everything_does(private_machine):
    commit_files(private_machine, a=f"{PRIVATE_NAME}\n")
    private_machine.push("--no-verify", f"HEAD:refs/heads/{ME}/old")
    commit_files(private_machine, a="harmless\n")
    private_machine.push(f"{ME}/task")
    assert private_machine.remote() == private_machine.head(private_machine.worktree)
    private_list(private_machine).unlink()
    commit_files(private_machine, a=f"{PRIVATE_NAME}\n")
    private_machine.push(f"{ME}/task")
    assert private_machine.remote() == private_machine.head(private_machine.worktree)


def test_secrets_are_looked_for_first_then_private_text_then_whose_branch_it_is(private_machine):
    commit = commit_files(private_machine, a=f"{PRIVATE_NAME}\n")
    assert refused_as_private(private_machine.push(f"HEAD:refs/heads/{OTHER}/x", check=False), commit[:7])
    commit = commit_files(private_machine, b=SECRET)
    done = private_machine.push(f"{ME}/task", check=False)
    assert refused_for_a_secret(done, "GitHub", commit[:7]) and "external_projects_manager" not in done.stderr


@pytest.mark.parametrize(
    "fault", ["list is not JSON", "listed folder is missing", "check is missing", "check prints nothing", "check crashes", "exit code and answer differ"]
)
def test_when_the_check_for_private_projects_fails_only_a_push_that_just_deletes_goes_through(private_machine, fault):
    private_machine.push(f"HEAD:refs/heads/{ME}/old")
    check = private_machine.nn / PRIVATE_CHECK
    if fault == "list is not JSON":
        private_list(private_machine).write_text("{")
    elif fault == "listed folder is missing":
        shutil.rmtree(private_machine.home / "Projects")
    elif fault == "check is missing":
        check.unlink()
    elif fault == "check prints nothing":
        check.write_text("")
    elif fault == "check crashes":
        check.write_text("raise ValueError\n")
    else:
        check.write_text('print(\'{"output_state": "nothing_found", "reasons": [], "places": []}\')\nraise SystemExit(2)\n')
    commit_files(private_machine, a="harmless\n")
    assert refused(private_machine.push(f"{ME}/task", check=False), "pre-push") and not private_machine.remote()
    private_machine.push("--delete", f"{ME}/old")
    assert not private_machine.remote(f"{ME}/old")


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
    machine.commit(machine.nn, SECRET)
    machine.git(machine.nn, "push", "-q", "origin", "main")
