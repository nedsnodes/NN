"""Section 3 of git_and_github__contract. Each test names the promise it checks."""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from nn.design_to_main.git_and_github.agent_tool_call_check import agent_tool_call_check
from nn.design_to_main.git_and_github.agent_tool_call_check.agent_tool_call_check import check_call, reminder_or_none, transcript_search_reminder_or_none

ME = "tools_manager"
OTHER = "pinfo_manager"
MINE = f"NN-worktrees/{ME}"
THEIRS = f"NN-worktrees/{OTHER}"
SESSION_NAME = "NN_AGENT_NAME"
REPO = Path(__file__).parents[6]
SCRIPT = Path(agent_tool_call_check.__file__)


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
    for checkout in ("NN", MINE, THEIRS):
        (tmp_path / checkout / "src").mkdir(parents=True)
        (tmp_path / checkout / "f").write_text("x\n")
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
    "cat > {}/new <<'E'\nx\nE",
    "chmod 600 {}/f",
    "mkdir {}/new",
    "mv {}/f /tmp/f",
    "mv /tmp/f {}/f",
    "rm -rf {}/src",
    "rm /tmp/a {}/f /tmp/b",
    "rmdir {}/src",
    "echo x | tee -a {}/f",
    "touch {}/new",
    "cp a {}/src/",
    "ln -s /tmp/a {}/a",
    "rsync -a a/ {}/src/",
    "sed -Ei s/x/y/ {}/f",
    "sed --in-place s/x/y/ {}/f",
    "perl -i -pe s/x/y/ {}/f",
]


@pytest.mark.parametrize("command", WRITES)
def test_a_command_that_writes_in_the_shared_checkout_is_refused(refusal, command):
    assert refusal(command.format("~/NN"))


@pytest.mark.parametrize("command", WRITES)
@pytest.mark.parametrize("folder", ["~/elsewhere", f"~/{MINE}"])
def test_the_same_command_in_a_worktree_or_outside_nn_goes_through(refusal, command, folder):
    assert refusal(command.format(folder)) is None


@pytest.mark.parametrize(
    "command",
    [
        "cd ~/NN && touch new",
        "rm ../../NN/f",
        "N=~/NN; cd $N; touch new",
        "export N=~/NN; rm ${N}/f",
        'rm "$HOME/NN/f"',
        "(cd ~/NN; rm f)",
        "cat x | (cd ~/NN && tee f)",
        "if true; then rm ~/NN/f; fi",
        "for i in 1 2; do rm ~/NN/f; done",
        "cat ~/NN/f; rm ~/NN/f",
        "D=~/NN; rm -rf ${D:?}/*",
        'cd ~/NN; D=src; rm -rf "${D:?is not set}"/*',
    ],
)
def test_a_write_is_found_however_the_shell_reaches_it(refusal, command):
    assert refusal(command)


@pytest.mark.parametrize(
    "command",
    [
        "cat < ~/NN/f > /tmp/f",
        "grep -rn x ~/NN 2>/dev/null",
        "cp ~/NN/f ~/NN/src/a /tmp/",
        "cd ~/NN && rsync -a src/ mac:backup/",
        "ln -s ~/NN/f link",
        "touch -r ~/NN/f x",
        "sed -n p ~/NN/f",
        "perl -pe s/x/y/ ~/NN/f",
        "cd ~/NN && ls > /tmp/out",
        "(cd ~/NN); touch x",
        "echo 'rm ~/NN/f'",
        *(f"git -C ~/NN {command}" for command in ("log -1", "restore f", "pull --ff-only", "worktree add ~/NN-worktrees/tools_manager-x")),
    ],
)
def test_a_command_that_only_reads_the_shared_checkout_and_git_go_through(refusal, command):
    assert refusal(command) is None


def test_in_place_editors_count_only_files_that_exist(refusal):
    assert refusal("sed -i s/x/y/ ~/NN/gone") is None
    assert refusal("perl -i -pe s/x/y/ ~/NN/gone") is None


@pytest.mark.parametrize("command", ["rm -rf ~/NN/.venv", "touch ~/NN/.git/x"])
def test_the_shared_checkouts_git_and_venv_folders_may_be_changed(refusal, command):
    assert refusal(command) is None


def test_a_source_that_cannot_be_known_does_not_hide_the_folder_that_is_written(refusal):
    assert refusal('cp "$X" ~/NN/f')
    assert refusal('cp "$X" src/') is None


# Who is calling


def test_the_caller_is_found_from_the_session_name_then_the_project_then_the_checks_folder_then_cwd(refusal, home):
    def caller(agent: str | None = None, project: str = "", hook_folder: str = "", cwd: str = "elsewhere") -> str:
        environ = {"CLAUDE_PROJECT_DIR": str(home / project)} if project else {}
        message = refusal("touch ~/NN/f", cwd=cwd, agent=agent, environ=environ, hook_folder=str(home / hook_folder) if hook_folder else "")
        [name] = set(re.findall(r"([\w-]+)/TASK", message))
        return name

    assert caller(agent=ME, project=THEIRS, hook_folder=THEIRS, cwd=THEIRS) == ME
    assert caller(agent="", project=THEIRS, hook_folder=MINE, cwd=MINE) == OTHER
    assert caller(project="NN", hook_folder=THEIRS, cwd=MINE) == OTHER  # NN is no worktree, so the next one decides
    assert caller(hook_folder="elsewhere", cwd=THEIRS) == OTHER
    assert caller() == "AGENT"


# Skipping the Git hooks

SKIPS = [
    *(f"{name} --no-verify" for name in ("commit", "push", "merge", "am", "pull", "rebase")),
    "commit -n -m x",
    "commit -anm x",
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
        "git push -n",
        "git commit -m --no-verify",
        "git log --grep=--no-verify",
        "echo 'git push --no-verify'",
    ],
)
def test_what_only_looks_like_skipping_the_hooks_goes_through(refusal, command):
    assert refusal(command) is None


# rm with a wildcard or a second variable after a variable. No path here is in NN, so no other rule can be what refuses these commands.


@pytest.mark.parametrize(
    "command",
    [
        "rm -f $S/*",
        'rm -f "$S/"*',
        'rm -f "${S}"/*',
        'rm "$S"/*.txt',
        "rm $S/?",
        "rm $S/[ab]*",
        "rm -r $S/{a,b}",
        "S=/tmp/x; rm $S/*",
        "rm -rf $S/$n",
        'rm "$S/$n"',
        "rm $W/$E/tests/a.py",
        "rm /tmp/a $S/$n",
        "S=/tmp/x; n=a; rm -rf $S/$n",
        "for n in a b; do rm -rf $S/$n; done",
    ],
)
@pytest.mark.parametrize(("cwd", "agent"), [("elsewhere", None), (MINE, ME)])
def test_rm_with_a_wildcard_or_a_variable_right_after_a_variable_is_refused_in_any_folder_and_session(refusal, command, cwd, agent):
    assert refusal(command, cwd=cwd, agent=agent)


@pytest.mark.parametrize(
    "command",
    [
        "rm -f $S/part_*",
        "rm -f $S/live/*",
        "rm -f $S/a.json",
        'rm -f "${S:?}"/*',
        "rm -f ${S:?}/*",
        "S=/tmp/x; rm -f ${S:?}/*",
        "rm -f ${S:-/tmp/y}/*",
        "rm -f ${S:-}/*",
        "rm -f /tmp/x/*",
        'rm "$S/*"',
        "ls $S/*",
        "rm -f $S/$n.txt",
        "rm -f $S/$1",
        "rm -f $S/live/$n",
        'rm -f "${S:?}"/$n',
        "rm -f ${S:-/tmp/y}/$n",
        "rm -f /tmp/x/$n",
        "ls $S/$n",
    ],
)
def test_rm_without_a_wildcard_or_a_variable_right_after_a_variable_goes_through(refusal, command):
    assert refusal(command) is None


@pytest.mark.parametrize(
    ("path", "guarded", "rewritten"),
    [
        ("$S/*", '"${S:?}"/', '"${S:?}"/*'),
        ("$S/{a,b}", '"${S:?}"/', '"${S:?}"/{a,b}'),
        ("$S/$n", '"${S:?}"/"${n:?}"', '"${S:?}"/"${n:?}"'),
        ("$W/$E/tests/a.py", '"${W:?}"/"${E:?}"', '"${W:?}"/"${E:?}"/tests/a.py'),
    ],
)
def test_the_refusal_of_rm_after_a_variable_guards_the_commands_own_variables_or_names_the_full_path(refusal, path, guarded, rewritten):
    message = refusal(f"rm -rf {path}")
    assert guarded in message and "full path" in message
    assert refusal(f"rm -rf {rewritten}") is None


# The next steps that a refusal names


@pytest.fixture
def checkouts(home) -> Path:
    """NN and ME's worktree as real checkouts."""
    shutil.rmtree(home / "NN")
    shutil.rmtree(home / MINE)
    git(home, "init", "-q", "NN")
    (home / "NN/f").write_text("x\n")
    git(home / "NN", "add", "f")
    git(home / "NN", "commit", "-qm", "first")
    git(home / "NN", "worktree", "add", "-q", "--detach", str(home / MINE))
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


def test_the_refusal_to_skip_the_hooks_names_its_next_step(refusal):
    message = refusal("git commit --no-verify -m x")
    assert all(step in message for step in ("--no-verify", "-n", "git_and_github_manager")), message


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

    assert check("NN/f") and check("NN/new")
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

    assert check("../../NN/f")
    assert check("src/g") is None


def test_agys_shell_commands_run_in_the_folder_it_names(home, shfmt):
    def check(cwd: str) -> str | None:
        return check_call({"toolCall": {"name": "run_command", "args": {"CommandLine": "touch x", "Cwd": str(home / cwd)}}}, home, {SESSION_NAME: ME}, shfmt)

    assert check("NN")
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

    def run(call: dict | str, shfmt_program: str | None = shfmt, agent: str | None = ME, environ: dict | None = None) -> dict | None:
        programs = home / "programs"
        shutil.rmtree(programs, ignore_errors=True)
        programs.mkdir()
        if shfmt_program:
            (programs / "shfmt").symlink_to(shfmt_program)
        environment = {"HOME": str(home), "PATH": str(programs)} | ({SESSION_NAME: agent} if agent else {}) | (environ or {})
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
    slow = stand_in(home, f'/bin/sleep 0.3; exec {shlex.quote(shfmt)} "$@"')
    call = {"tool_name": "Bash", "cwd": str(home / MINE), "tool_input": {"command": "rm ~/NN/f"}}
    assert check_call(call, home, {SESSION_NAME: ME}, slow, shfmt_time_limit_s=30)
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


# An rm that is corrected instead of refused


@pytest.fixture
def run_in_claude_code(run_command, home):
    """Run the check as Claude Code does, which alone sets CLAUDE_PROJECT_DIR."""
    return lambda call: run_command(call, environ={"CLAUDE_PROJECT_DIR": str(home / MINE)})


@pytest.mark.parametrize(
    ("command", "corrected", "variables"),
    [
        ("rm -f $S/*", "rm -f ${S:?}/*", ["S"]),
        ('rm -f "${S}"/*', 'rm -f "${S:?}"/*', ["S"]),
        ('rm -f "$S/"*', 'rm -f "${S:?}/"*', ["S"]),
        ("rm -r $S/{a,b}", "rm -r ${S:?}/{a,b}", ["S"]),
        ('rm "$S/$n"', 'rm "${S:?}/${n:?}"', ["S", "n"]),
        ("rm $W/$E/tests/a.py", "rm ${W:?}/${E:?}/tests/a.py", ["W", "E"]),
        ("for n in a b; do rm -rf $S/$n; done", "for n in a b; do rm -rf ${S:?}/${n:?}; done", ["S", "n"]),
        ("D=src; rm -rf $D/*", "D=src; rm -rf ${D:?}/*", ["D"]),
        # Every such rm is corrected, and nothing else, also after characters of more than one byte.
        (
            "echo '→ “é” $S/*'\nls $S/* $S/$n\nrm $S/* $S/live/$n /tmp/a $T/$n\nrm $S/*.txt",
            "echo '→ “é” $S/*'\nls $S/* $S/$n\nrm ${S:?}/* $S/live/$n /tmp/a ${T:?}/${n:?}\nrm ${S:?}/*.txt",
            ["S", "T", "n"],
        ),
    ],
)
def test_claude_code_gets_the_rm_corrected_and_nothing_else_changed(run_in_claude_code, home, shfmt, command, corrected, variables):
    call = bash(home, command)
    call["tool_input"] |= {"description": "clean up", "timeout": 5000}
    output = run_in_claude_code(call)["hookSpecificOutput"]
    assert output["hookEventName"] == "PreToolUse" and "permissionDecision" not in output
    assert output["updatedInput"] == call["tool_input"] | {"command": corrected}
    assert all(re.search(rf"\b{name}\b", output["additionalContext"]) for name in variables)
    reason = check_call(call, home, {SESSION_NAME: ME}, shfmt)
    [line] = log_lines(home)
    assert_utc(line["at"])
    assert (line["event"], line["agent"], line["cwd"], line["reason"]) == ("corrected", ME, str(home / MINE), reason.splitlines()[0])
    assert command not in json.dumps(line, ensure_ascii=False)


@pytest.mark.parametrize(
    ("program", "command"),
    [
        ("Claude Code", "rm -f $S/* ~/NN/f"),
        ("Claude Code", "rm -f $S/*; git commit --no-verify -m x"),
        # The corrected rm would change the shared checkout
        ("Claude Code", "D=~/NN; rm -rf $D/*"),
        ("Claude Code", "N=NN; rm -rf $HOME/$N"),
        ("Claude Code", "cd ~/NN; D=src; rm -rf $D/*"),
        ("Claude Code", "rm -f $S/*; D=~/NN; rm -rf $D/*"),
        ("codex", "rm -f $S/*"),
        ("agy", "rm -f $S/*"),
    ],
)
def test_an_rm_is_still_refused_for_another_rule_too_and_in_the_other_programs(run_command, run_in_claude_code, home, program, command):
    if program == "agy":
        # The toolCall alone shows that this is agy, even where CLAUDE_PROJECT_DIR is set
        answer = run_in_claude_code({"toolCall": {"name": "run_command", "args": {"CommandLine": command, "Cwd": str(home / MINE)}}})
        assert answer["decision"] == "deny" and "updatedInput" not in json.dumps(answer)
    else:
        output = (run_in_claude_code if program == "Claude Code" else run_command)(bash(home, command))["hookSpecificOutput"]
        assert output["permissionDecision"] == "deny" and "updatedInput" not in output
    assert [line["event"] for line in log_lines(home)] == ["refused"]


# The reminder to read the page on writing tools

PAGE = "src/nn/tools/tool_and_meta_tool_writing__AA.md"
HEADING = "## 1. The first heading"
PROGRAMS = ["Claude Code", "codex", "agy"]
SEARCH = "grep -rl 'some words' ~/.claude/projects --include=*.jsonl"
SEARCH_TOOL = 'uv run --project ~/NN python -m nn.operations.maintenance.transcript_search "WORDS" --days 3 --agent NAME'


@pytest.fixture
def page(home) -> Path:
    path = home / "NN" / PAGE
    path.parent.mkdir(parents=True)
    path.write_text(f"# Writing tools\n\nIntroduction.\n\n{HEADING}\n\nText.\n\n## 2. Another\n")
    return path


def script_call(home: Path, program: str = "Claude Code", path: str = f"{MINE}/a.py", session: str = "s1", transcript: Path | None = None) -> dict:
    """A file-edit call as the program sends it, in the session named."""
    tool = {"Claude Code": "Edit", "codex": "apply_patch", "agy": "edit_file"}[program]
    names = ("conversationId", "transcriptPath") if program == "agy" else ("session_id", "transcript_path")
    call = edit_call(tool, str(home / path), str(home / MINE)) | {names[0]: session}
    return call | ({names[1]: str(transcript)} if transcript else {})


def reminds(answer: dict | None, program: str) -> bool:
    """Whether the call got the reminder, in the form that its program reads. Any other answer than none fails."""
    if answer is None:
        return False
    if program == "agy":
        assert answer["decision"] == "deny"
        assert all(step in answer["reason"] for step in (f"first read {PAGE}", "nothing was run", "run it again")), answer
    else:
        output = answer["hookSpecificOutput"]
        assert output["hookEventName"] == "PreToolUse" and f"first read {PAGE}" in output["additionalContext"]
        assert "permissionDecision" not in output
    return True


@pytest.mark.parametrize("program", PROGRAMS)
def test_a_session_is_reminded_at_its_first_script_change_only(run_command, home, page, program):
    assert not reminds(run_command(script_call(home, program, f"{MINE}/a.txt")), program)
    assert reminds(run_command(script_call(home, program)), program)
    assert not reminds(run_command(script_call(home, program)), program)
    assert not reminds(run_command(script_call(home, program, f"{THEIRS}/b.sh")), program)
    assert reminds(run_command(script_call(home, program, session="s2")), program)
    records = list((home / ".local/state/agent_tool_call_check").iterdir())
    assert len(records) == 2 and not any(record.read_bytes() for record in records)


@pytest.mark.parametrize("program", PROGRAMS)
def test_a_refused_script_change_gets_the_refusal_only_and_the_next_one_the_reminder(run_command, home, page, program):
    answer = run_command(script_call(home, program, "NN/a.py"))
    refusal = answer if program == "agy" else answer["hookSpecificOutput"]
    assert refusal["decision" if program == "agy" else "permissionDecision"] == "deny"
    assert PAGE not in json.dumps(answer)
    assert reminds(run_command(script_call(home, program)), program)


@pytest.mark.parametrize(
    ("command", "reminders"),
    [("echo x > a.py", [PAGE]), (SEARCH, [SEARCH_TOOL]), (f"echo x > a.py; {SEARCH}", [PAGE, SEARCH_TOOL])],
)
def test_a_corrected_call_can_bring_the_reminders_too_after_the_correction(run_in_claude_code, home, page, command, reminders):
    output = run_in_claude_code(bash(home, f"rm -f $S/*; {command}") | {"session_id": "s1"})["hookSpecificOutput"]
    assert output["updatedInput"]["command"] == f"rm -f ${{S:?}}/*; {command}" and "permissionDecision" not in output
    context = output["additionalContext"]
    assert [reminder for reminder in (PAGE, SEARCH_TOOL) if reminder in context] == reminders
    assert 0 <= context.find(":?") < min(context.index(reminder) for reminder in reminders)
    assert sorted(line["event"] for line in log_lines(home)) == ["corrected"] + ["reminded"] * len(reminders)


@pytest.mark.parametrize("program", ["Claude Code", "codex"])
def test_a_subagent_gets_its_own_reminder(home, page, program):
    call = script_call(home, program)
    assert reminder_or_none(call, home)
    assert reminder_or_none(call | {"agent_id": "a1"}, home)
    assert reminder_or_none(call | {"agent_id": "a1"}, home) is None


@pytest.mark.parametrize("program", PROGRAMS)
def test_only_a_transcript_that_holds_the_page_itself_stops_the_reminder(run_command, home, page, program):
    transcript = home / "transcript.jsonl"
    transcript.write_text(json.dumps({"text": page.read_text()}) + "\n")
    assert not reminds(run_command(script_call(home, program, transcript=transcript)), program)
    transcript.write_text(json.dumps({"text": f"Read {PAGE} before you change a tool"}) + "\n")
    assert reminds(run_command(script_call(home, program, session="s2", transcript=transcript)), program)
    assert reminds(run_command(script_call(home, program, session="s3", transcript=home / "gone.jsonl")), program)


def test_the_parents_transcript_does_not_count_for_a_subagent(home, page):
    transcript = home / "transcript.jsonl"
    transcript.write_text(json.dumps({"text": page.read_text()}) + "\n")
    assert reminder_or_none(script_call(home, transcript=transcript) | {"agent_id": "a1"}, home)


@pytest.mark.parametrize("program", PROGRAMS)
def test_without_a_session_id_or_a_record_the_call_goes_ahead_with_no_reminder(run_command, home, page, program):
    call = script_call(home, program)
    del call["conversationId" if program == "agy" else "session_id"]
    assert run_command(call) is None
    (home / ".local/state").mkdir(parents=True, exist_ok=True)
    (home / ".local/state/agent_tool_call_check").write_text("a file where the folder should be")
    assert run_command(script_call(home, program)) is None
    assert run_command(script_call(home, program)) is None
    assert [line for line in log_lines(home) if line["event"] == "reminded"] == []


@pytest.mark.parametrize(
    "command",
    [
        "echo x > a.py",
        "cat >> {}/a.sh <<'E'\nx\nE",
        "echo x | tee a.mjs",
        "echo x | tee -a {}/a.py",
        "sed -i s/x/y/ a.py",
        "perl -i -pe s/x/y/ {}/a.py",
        "perl -0pi -e s/x/y/ a.py",
        """python3 -c 'from pathlib import Path; Path("a.py").write_text("x")'""",
        """python3 -c 'open("{}/a.py", "w").write("x")'""",
        """python3 -c 'open("a.py", "a").write("x")'""",
        """python3 -c 'open("{NN}/a.py", "w").write("x")'""",
    ],
)
def test_a_shell_command_that_changes_a_script_brings_the_reminder(home, page, command):
    call = bash(home, command.replace("{}", str(home / MINE)).replace("{NN}", str(home / "NN"))) | {"session_id": "s1"}
    assert PAGE in reminder_or_none(call, home)


@pytest.mark.parametrize(
    "command",
    [
        "cat a.py",
        "uv run a.py > out.txt",
        "sed -n 1,5p a.py",
        "sed -i s/x/y/ a.md",
        "perl -Ilib a.py",
        "perl -MList::Util=sum a.py",
        """python3 -c 'print(open("a.py").read())'""",
        "echo x > {}/a.py",
    ],
)
def test_a_shell_command_that_changes_no_script_in_nn_brings_no_reminder(home, page, command):
    call = bash(home, command.replace("{}", str(home / "elsewhere"))) | {"session_id": "s1"}
    assert reminder_or_none(call, home) is None


@pytest.mark.parametrize("tool", ["Write", "write_file"])
def test_writing_a_whole_script_brings_the_reminder(home, page, tool):
    call = edit_call(tool, str(home / MINE / "new.py"), str(home / MINE)) | {"session_id": "s1", "conversationId": "s1"}
    assert PAGE in reminder_or_none(call, home)


@pytest.mark.parametrize("failure", ["no shfmt", "failing shfmt", "unparsable command"])
def test_the_reminder_still_comes_when_the_command_cannot_be_read_and_the_failure_is_logged(run_command, home, shfmt, page, failure):
    command = f"echo x > a.py; {SEARCH}" + ("; if then (" if failure == "unparsable command" else "")
    program = {"no shfmt": None, "failing shfmt": stand_in(home, "exit 1"), "unparsable command": shfmt}[failure]
    answer = run_command(bash(home, command) | {"session_id": "s1"}, program, environ={"CLAUDE_PROJECT_DIR": str(home / MINE)})
    assert reminds(answer, "Claude Code") and SEARCH_TOOL not in json.dumps(answer)
    assert {line["event"] for line in log_lines(home)} == {"failed", "reminded"}


def test_agys_shell_command_brings_the_reminder_too(run_command, home, page):
    call = {"conversationId": "s1", "toolCall": {"name": "run_command", "args": {"CommandLine": "echo x > a.py", "Cwd": str(home / MINE)}}}
    assert reminds(run_command(call), "agy")
    assert not reminds(run_command(call), "agy")


def test_a_reminder_adds_one_line_to_the_log(run_command, home, page):
    call = bash(home, "echo secret-word > a.py") | {"session_id": "s1"}
    assert reminds(run_command(call), "Claude Code")
    assert not reminds(run_command(call), "Claude Code")
    [line] = log_lines(home)
    assert_utc(line["at"])
    assert (line["event"], line["agent"], line["cwd"]) == ("reminded", ME, str(home / MINE))
    assert line["reason"].endswith(PAGE)
    assert "secret-word" not in json.dumps(line)


# The reminder that names transcript_search


def test_claude_codes_first_search_of_past_transcripts_brings_the_tools_command_and_no_search_is_stopped(run_command, run_in_claude_code, home, shfmt, page):
    def call(command: str, session: str = "s1") -> dict:
        return bash(home, command) | {"session_id": session}

    assert run_command(call(SEARCH)) is None  # codex
    agy = {"conversationId": "s1", "toolCall": {"name": "run_command", "args": {"CommandLine": SEARCH, "Cwd": str(home / MINE)}}}
    assert run_in_claude_code(agy) is None
    assert run_in_claude_code(call("grep word ~/.claude/projects/p/s/tool-results/a.txt")) is None
    output = run_in_claude_code(call(SEARCH))["hookSpecificOutput"]
    assert output["hookEventName"] == "PreToolUse" and SEARCH_TOOL in output["additionalContext"]
    assert "permissionDecision" not in output and "updatedInput" not in output
    assert run_in_claude_code(call(SEARCH)) is None
    [line] = log_lines(home)
    assert (line["event"], line["agent"], line["cwd"], line["reason"]) == ("reminded", ME, str(home / MINE), "transcript_search")

    both = run_in_claude_code(call(f"echo x > a.py; {SEARCH}", "s2"))
    assert reminds(both, "Claude Code") and SEARCH_TOOL in both["hookSpecificOutput"]["additionalContext"]
    refused = run_in_claude_code(call(f"rm ~/NN/f; {SEARCH}", "s3"))
    assert refused["hookSpecificOutput"]["permissionDecision"] == "deny"

    def text(platform: str) -> str | None:
        return transcript_search_reminder_or_none(call(SEARCH, platform), home, {"CLAUDE_PROJECT_DIR": str(home / MINE)}, shfmt, platform=platform)

    assert f"ssh nedlern@ned-box '{SEARCH_TOOL}'" in text("darwin")
    on_ned_box = text("linux")
    assert SEARCH_TOOL in on_ned_box and "ssh" not in on_ned_box
