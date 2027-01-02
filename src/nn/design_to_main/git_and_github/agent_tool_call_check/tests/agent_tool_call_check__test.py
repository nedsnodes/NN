"""Section 3 of git_and_github__contract. Each test names the promise it checks."""

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.design_to_main.git_and_github.agent_tool_call_check import agent_tool_call_check
from nn.design_to_main.git_and_github.agent_tool_call_check.agent_tool_call_check import check_call, transcript_search_reminder_or_none
from nn.design_to_main.git_and_github.tests.missing_message__common import MESSAGES_CODE, MISSING, assert_no_message_missing

ME = "tools_manager"
OTHER = "pinfo_manager"
MINE = f"NN-worktrees/{ME}"
THEIRS = f"NN-worktrees/{OTHER}"
SUBAGENTS = "NN/.claude/worktrees/agent-a1"  # where Claude Code makes the worktree of an isolated subagent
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
    for checkout in ("NN", MINE, THEIRS, SUBAGENTS):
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
        said = check_call(call, home, environment, shfmt, hook_folder)
        assert_no_message_missing(said)
        return said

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
        f"cd ~/{SUBAGENTS} && touch ../../settings.json",
        f"rm ~/{SUBAGENTS}/../../../f",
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


@pytest.mark.parametrize(
    "command",
    ["rm -rf ~/NN/.venv", "touch ~/NN/.git/x", f"sed -i s/x/y/ ~/{SUBAGENTS}/f", f"cd ~/{SUBAGENTS} && rm -rf src && echo x > new"],
)
def test_the_shared_checkouts_git_venv_and_subagent_worktree_folders_may_be_changed(refusal, command):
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
    assert refusal(f"git {command}", cwd=SUBAGENTS)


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


# A recursive rm of the whole scratch folder


@pytest.mark.parametrize(
    ("command", "refused"),
    [
        ("rm -rf $TMPDIR", True),
        ('rm -rf "$TMPDIR"', True),
        ("rm -r $TMPDIR", True),
        ("rm -rf $TMPDIR/*", True),
        ("rm -rf ${TMPDIR:?}/*", True),
        ('export TMPDIR=$(mktemp -d); ls; rm -rf "$TMPDIR"', False),
        ("rm -rf $TMPDIR/te", False),
        ("rm -rf $TMPDIR/te*", False),
        ("rm -f $TMPDIR", False),
    ],
)
@pytest.mark.parametrize(("cwd", "agent"), [("elsewhere", None), (MINE, ME)])
def test_a_recursive_rm_of_the_whole_scratch_folder_is_refused_unless_the_command_set_tmpdir(refusal, command, refused, cwd, agent):
    message = refusal(command, cwd=cwd, agent=agent, environ={"TMPDIR": "/tmp/scratch"})
    if refused:
        assert "full path" in message
    else:
        assert message is None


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
    assert "git_and_github_manager" in message  # whom to tell when the change is another agent's
    (checkouts / "NN/f").write_text("stray\n")
    (checkouts / "NN/new").write_text("stray\n")
    run_step(refusal, checkouts, message, r"git -C \S+ restore FILE", FILE="f")
    run_step(refusal, checkouts, message, r"git -C \S+ clean -f FILE", FILE="new")
    assert (checkouts / "NN/f").read_text() == "x\n" and not (checkouts / "NN/new").exists()


@pytest.mark.parametrize(
    ("cwd", "hook_folder"),
    [(SUBAGENTS, ""), (f"{SUBAGENTS}/src", ""), ("elsewhere", SUBAGENTS)],
    ids=["in its worktree", "deeper in it", "only the session is in it"],
)
def test_an_isolated_subagent_is_sent_to_the_same_file_in_its_own_worktree(refusal, home, shfmt, cwd, hook_folder):
    environ = {"CLAUDE_PROJECT_DIR": str(home / "NN")}
    started_in = str(home / hook_folder) if hook_folder else ""
    edit = edit_call("Edit", str(home / "NN/src/new"), str(home / cwd))
    for message in (
        refusal("touch ~/NN/src/new", cwd=cwd, environ=environ, hook_folder=started_in),
        check_call(edit, home, {SESSION_NAME: ME, **environ}, shfmt, started_in),
    ):
        assert str(home / SUBAGENTS / "src/new") in message and str(home / MINE) not in message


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

    assert check("NN/f") and check("NN/new") and check("NN/.claude/settings.json")
    assert check(f"{SUBAGENTS}/f") is None and check(f"{SUBAGENTS}/new") is None
    assert check(f"{SUBAGENTS}/../../settings.json") and check(f"{SUBAGENTS}/../../../f")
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

    def run(call: dict | str, shfmt_program: str | None = shfmt, agent: str | None = ME, environ: dict | None = None, script: Path = SCRIPT) -> dict | None:
        programs = home / "programs"
        shutil.rmtree(programs, ignore_errors=True)
        programs.mkdir()
        if shfmt_program:
            (programs / "shfmt").symlink_to(shfmt_program)
        environment = {"HOME": str(home), "PATH": str(programs)} | ({SESSION_NAME: agent} if agent else {}) | (environ or {})
        text = call if isinstance(call, str) else json.dumps(call)
        done = subprocess.run([sys.executable, str(script)], input=text, cwd=home, env=environment, capture_output=True, text=True, check=False)
        assert done.returncode == 0
        if script == SCRIPT:
            assert_no_message_missing(done.stdout)
        return json.loads(done.stdout) if done.stdout else None

    return run


def bash(home: Path, command: str) -> dict:
    return {"tool_name": "Bash", "cwd": str(home / MINE), "tool_input": {"command": command}}


SUBAGENT_WITHOUT_APPROVALS = {"agent_id": "a1", "permission_mode": "bypassPermissions"}


def approval_question(call: dict, **fields: str) -> dict:
    """What Claude Code sends when a call needs a person's approval."""
    return call | {"hook_event_name": "PermissionRequest", "session_id": "s1"} | fields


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


def test_without_the_messages_file_what_is_refused_stays_refused_and_the_rest_goes_ahead(run_command, home, tmp_path):
    folder = tmp_path / "git_and_github"
    shutil.copytree(SCRIPT.parent, folder / SCRIPT.parent.name, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    shutil.copy(SCRIPT.parents[1] / MESSAGES_CODE, folder)
    script = folder / SCRIPT.parent.name / SCRIPT.name
    for command, value in (("rm ~/NN/f", str(home / "NN/f")), ("git commit --no-verify -m x", "commit")):
        answer = run_command(bash(home, command), script=script)["hookSpecificOutput"]
        reason = answer["permissionDecisionReason"]
        assert answer["permissionDecision"] == "deny" and all(part in reason for part in (MISSING, value, "git_and_github_manager")), reason
    assert run_command(bash(home, "touch f"), script=script) is None
    corrected = run_command(bash(home, "rm -f $S/*"), script=script, environ={"CLAUDE_PROJECT_DIR": str(home / MINE)})["hookSpecificOutput"]
    assert corrected["updatedInput"]["command"] == "rm -f ${S:?}/*" and corrected.get("permissionDecision") != "deny"
    decision = run_command(approval_question(bash(home, "touch f"), **SUBAGENT_WITHOUT_APPROVALS), script=script)["hookSpecificOutput"]["decision"]
    assert decision["behavior"] == "deny" and all(part in decision["message"] for part in (MISSING, "Bash", "git_and_github_manager")), decision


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
        ("rm -f $TMPDIR/*", "rm -f ${TMPDIR:?}/*", ["TMPDIR"]),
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
        # The whole scratch folder
        ("Claude Code", "rm -rf $TMPDIR/*"),
        ("Claude Code", "rm -f $S/*; rm -rf $TMPDIR"),
        ("codex", "rm -f $S/*"),
        ("agy", "rm -f $S/*"),
        ("codex", "rm -rf $TMPDIR"),
        ("agy", "rm -rf $TMPDIR"),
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


# The reminder that names transcript_search

SEARCH = "grep -rl 'some words' ~/.claude/projects --include=*.jsonl"
SEARCH_TOOL = 'uv run --project ~/NN python -m nn.operations.maintenance.transcript_search "WORDS" --days 3 --agent NAME'


def test_a_corrected_call_can_bring_the_reminder_too_after_the_correction(run_in_claude_code, home):
    output = run_in_claude_code(bash(home, f"rm -f $S/*; {SEARCH}") | {"session_id": "s1"})["hookSpecificOutput"]
    assert output["updatedInput"]["command"] == f"rm -f ${{S:?}}/*; {SEARCH}" and "permissionDecision" not in output
    assert 0 <= output["additionalContext"].find(":?") < output["additionalContext"].index(SEARCH_TOOL)
    assert sorted(line["event"] for line in log_lines(home)) == ["corrected", "reminded"]


def test_claude_codes_first_search_of_past_transcripts_brings_the_tools_command_and_no_search_is_stopped(run_command, run_in_claude_code, home, shfmt):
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
    assert_utc(line["at"])
    assert "some words" not in json.dumps(line)

    refused = run_in_claude_code(call(f"rm ~/NN/f; {SEARCH}", "s2"))
    assert refused["hookSpecificOutput"]["permissionDecision"] == "deny"

    def text(platform: str) -> str | None:
        return transcript_search_reminder_or_none(call(SEARCH, platform), home, {"CLAUDE_PROJECT_DIR": str(home / MINE)}, shfmt, platform=platform)

    assert f"ssh nedlern@ned-box '{SEARCH_TOOL}'" in text("darwin")
    on_ned_box = text("linux")
    assert SEARCH_TOOL in on_ned_box and "ssh" not in on_ned_box


# A question for a person's approval


@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [("Bash", {"command": "rm -rf build/* # secret-word"}), ("Write", {"file_path": "secret-word", "content": "x"}), ("WebSearch", {"query": "secret-word"})],
)
def test_a_subagents_question_that_nobody_would_see_is_refused_for_any_tool_without_shfmt(run_command, home, tool, tool_input):
    call = {"tool_name": tool, "cwd": str(home / MINE), "tool_input": tool_input}
    answer = run_command(approval_question(call, **SUBAGENT_WITHOUT_APPROVALS), None, environ={"CLAUDE_PROJECT_DIR": str(home / MINE)})
    message = answer["hookSpecificOutput"]["decision"]["message"]
    assert answer["hookSpecificOutput"] == {"hookEventName": "PermissionRequest", "decision": {"behavior": "deny", "message": message}}
    assert tool in message
    [line] = log_lines(home)
    assert_utc(line["at"])
    assert (line["event"], line["agent"], line["cwd"], line["reason"]) == ("refused", ME, str(home / MINE), message.splitlines()[0])
    assert "secret-word" not in json.dumps(line)


@pytest.mark.parametrize(
    ("fields", "command"),
    [
        # Before a tool call, each of these commands would be refused, corrected or bring the reminder
        ({"permission_mode": "bypassPermissions"}, "rm ~/NN/f"),
        ({"permission_mode": "bypassPermissions", "agent_id": ""}, "rm -f $S/*"),
        ({"permission_mode": "default", "agent_id": "a1"}, SEARCH),
        ({"agent_id": "a1"}, "git commit --no-verify -m x"),
    ],
)
def test_any_other_question_stays_with_the_person(run_in_claude_code, home, fields, command):
    assert run_in_claude_code(approval_question(bash(home, command), **fields)) is None
    assert log_lines(home) == []


def test_a_subagents_call_that_asks_nobody_is_checked_as_before(run_in_claude_code, home):
    fields = {**SUBAGENT_WITHOUT_APPROVALS, "hook_event_name": "PreToolUse"}
    assert run_in_claude_code(bash(home, "touch f") | fields) is None
    assert run_in_claude_code(bash(home, "rm ~/NN/f") | fields)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_claude_codes_settings_run_the_check_on_a_question_about_any_tool():
    entries = json.loads((REPO / ".claude/settings.json").read_text())["hooks"]["PermissionRequest"]
    for_any_tool = [hook["command"] for entry in entries if entry.get("matcher", "") in ("", "*") for hook in entry["hooks"]]
    assert any(str(SCRIPT.relative_to(REPO)) in command for command in for_any_tool)


# The reader_report trial, for one week: all of this goes out again with it

REPORT_TOOL = "uv run --project ~/NN python -m nn.pinfo.prose_review.reader_report save"
OPEN_THREE = ["cat src/a.md", "sed -n 1,5p ~/NN/src/b.py", "nn-gdocs --account claude read c__contract"]


def sessions_of_half(half: str) -> list[str]:
    names = [f"s{number}" for number in range(100)]
    return [name for name in names if hashlib.sha256(f"reader_report_trial:{name}".encode()).digest()[0] % 2 == "AB".index(half)]


SESSION_A = sessions_of_half("A")[0]


def set_window(home: Path, start_h: float = -1, end_h: float = 1) -> Path:
    """Write the settings file of a trial that starts and ends so many hours from now."""
    path = home / ".config/nn-agents/reader_report_trial.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    path.write_text(json.dumps({"start": (now + timedelta(hours=start_h)).isoformat(), "end": (now + timedelta(hours=end_h)).isoformat()}))
    return path


@pytest.fixture
def trial(home) -> Path:
    """The settings file of a trial that is running, with the files that the tests open."""
    for checkout in ("NN", MINE, THEIRS):
        for name in ("a.md", "b.py", "d.md", "e.sh", "agents_roster.md"):
            (home / checkout / "src" / name).write_text("x\n")
    (home / MINE / "src/only_mine.md").write_text("x\n")
    return set_window(home)


@pytest.fixture
def asked(run_command, home):
    """Whether each command, run in Claude Code, brought half A's line. Every call must go ahead."""

    def run(
        commands: list[str], session: str | None = SESSION_A, agent: str | None = ME, project: str | None = MINE, entrypoint: str = "cli", **fields: str
    ) -> list[bool]:
        environ = {"CLAUDE_PROJECT_DIR": str(home / project), "CLAUDE_CODE_ENTRYPOINT": entrypoint} if project else {}
        answers = [
            run_command(bash(home, command) | ({"session_id": session} if session else {}) | fields, agent=agent, environ=environ) for command in commands
        ]
        for answer in filter(None, answers):
            output = answer["hookSpecificOutput"]
            assert output["hookEventName"] == "PreToolUse" and not {"permissionDecision", "updatedInput"} & set(output)
            assert all(text in output["additionalContext"] for text in (REPORT_TOOL, "--where", "--quote", "--problem"))
        return [answer is not None for answer in answers]

    return run


def test_a_session_of_half_a_is_asked_once_at_its_third_different_file_and_half_b_never(asked, home, trial):
    not_counted = [
        "cat ~/" + THEIRS + "/src/a.md",
        "nn-gdocs read a",
        "cat src/agents_roster.md",
        "nn-gdocs read user_tasks__list",
        "cat src/only_mine.md",
        "ls src/d.md",
    ]
    first, second, third = OPEN_THREE
    assert asked([first, *not_counted, second, third, "cat src/d.md", "cat src/e.sh"]) == [False] * 8 + [True, False, False]
    [line] = log_lines(home)
    assert_utc(line["at"])
    assert (line["event"], line["agent"], line["cwd"], line["reason"]) == ("reminded", ME, str(home / MINE), "reader_report")
    assert asked(["cat src/a.md src/b.py $HOME/NN/src/d.md"], sessions_of_half("A")[1]) == [True]
    for session in sessions_of_half("B")[:5]:
        assert asked([*OPEN_THREE, "cat src/d.md"], session) == [False] * 4


@pytest.mark.parametrize("window", ["not yet", "over", "no file", "no end", "no zone"])
def test_outside_the_trials_week_or_without_a_usable_settings_file_nobody_is_asked(asked, home, trial, window):
    if window in ("not yet", "over"):
        set_window(home, *{"not yet": (1, 2), "over": (-2, -1)}[window])
    elif window == "no file":
        trial.unlink()
    else:
        times = json.loads(trial.read_text())
        trial.write_text(json.dumps({"start": times["start"]} if window == "no end" else {name: time[:19] for name, time in times.items()}))
    assert asked(OPEN_THREE) == [False] * 3
    assert {line["event"] for line in log_lines(home)} == ({"failed"} if window in ("no end", "no zone") else set())


@pytest.mark.parametrize(
    "who",
    [{"agent": None}, {"agent": "nn-lifecycle-trial"}, {"agent_id": "a1"}, {"entrypoint": "sdk-cli"}, {"project": None}, {"session": None}],
    ids=["no session name", "the test agent", "a subagent", "claude -p", "codex", "no session ID"],
)
def test_who_is_left_out_of_the_trial_is_not_asked(asked, home, trial, who):
    assert asked(OPEN_THREE, **who) == [False] * 3
    assert log_lines(home) == []


def test_when_no_record_can_be_written_nobody_is_asked_and_the_call_goes_ahead(asked, home, trial):
    (home / ".local/state").mkdir(parents=True, exist_ok=True)
    (home / ".local/state/agent_tool_call_check").write_text("a file where the folder should be")
    assert asked(OPEN_THREE) == [False] * 3


def test_commands_checked_at_the_same_time_lose_no_file_and_ask_once(home, shfmt, trial):
    environment = {"HOME": str(home), "PATH": str(Path(shfmt).parent), SESSION_NAME: ME, "CLAUDE_PROJECT_DIR": str(home / MINE)}

    def answer(session: str, command: str) -> str:
        text = json.dumps(bash(home, command) | {"session_id": session})
        return subprocess.run([sys.executable, str(SCRIPT)], input=text, cwd=home, env=environment, capture_output=True, text=True, check=True).stdout

    with ThreadPoolExecutor(3) as pool:
        for session in sessions_of_half("A")[:8]:
            answers = list(pool.map(answer, [session] * 3, OPEN_THREE))
            assert sum(REPORT_TOOL in text for text in answers) == 1, answers
