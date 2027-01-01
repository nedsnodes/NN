"""The real bwrap must keep what runs inside it away from this machine, and stop all of it at the time limit (the contract's sections 4 and 5).

review_pull_request builds its real bwrap command. A harmless shell script takes codex's or agy's place in it, so no model runs and nothing is paid.
The review tool builds claude's, and a script takes claude's place in the same way, with a stand-in home folder.
Only the test of codex's connectors starts the real codex, with this machine's login and a small model.
Run it with: uv run pytest -o addopts="--import-mode=importlib" FILE
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import pytest

from nn.common.installation_settings__common import PRIVATE_PROJECTS_FOLDERS
from nn.design_to_main.code_review.pull_request_mini_agent_review.tests.review_tool_test_helpers__common import World, run_pull_request_mini_agent_review_cli
from nn.design_to_main.code_review.pull_request_review.pull_request_review import (
    AGY_SIGN_IN_FILES,
    AGY_SIGN_IN_FOLDER,
    REVIEWERS,
    review_pull_request,
    run_reviewer,
)
from nn.design_to_main.code_review.tests.code_review_test_helpers__common import (
    NUMBER,
    REPO,
    FakeGitHub,
    find_reviewer,
    make_codex_environ,
)
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import OutsideDependencyFailed, OutsideDependencyStepMalfunctioned

LIMIT_S = 30
SIGN_IN = sorted((Path.home() / AGY_SIGN_IN_FOLDER).glob(AGY_SIGN_IN_FILES))  # agy's real one: no test may write to it or show what it holds
PROGRAM = "echo a made-up agy\n"


@dataclass
class Jailed:
    """What one script did inside the jail."""

    exit_code: int | None
    stdout: str
    stderr: str
    shown: list[Path]  # the files and folders of ours that may show inside
    written: list[str]  # where a file that the script tried to write was there afterwards: the PR's files, the review's folder, the login folder


def run_in_jail(family: str, tmp_path: Path, script: str, *, timeout_s: float = LIMIT_S, during: Callable[[], None] = lambda: None, **environ: str) -> Jailed:
    """Run a shell script in the bwrap that review_pull_request makes for codex (gpt) or agy (gemini), and during() beside it.

    The script gets $REVIEW, the folder it starts in, and $LOGIN, codex's login folder. For agy and claude, $LOGIN is empty.
    """
    if not shutil.which("bwrap"):
        raise OutsideDependencyStepMalfunctioned("bwrap isn't installed")
    if family == "claude":
        return run_in_claudes_jail(tmp_path, script, timeout_s=timeout_s, during=during, **environ)
    seen: list[Jailed] = []

    def runner(argv, stdin_text, env, cwd, asked_s):
        _, start = find_reviewer(argv)
        login = Path(argv[argv.index("--bind") + 1]) if family == "gpt" else None
        names = f"LOGIN={shlex.quote(str(login or ''))}\nREVIEW={shlex.quote(str(cwd))}"
        beside = threading.Thread(target=during)
        beside.start()
        code, out, err = run_reviewer([*argv[:start], "/bin/sh", "-c", f"{names}\n{script}"], "", env, cwd, timeout_s)
        beside.join()
        places = {"the PR's files": cwd if login else cwd / "tree", "the review's folder": cwd, "the login folder": login}
        written = [name for name, place in places.items() if place and (place / "planted").exists()]
        seen.append(Jailed(code, out, err, [cwd.parent, login] if login else [cwd], written))
        return code, "", ""

    review_pull_request(
        REPO,
        NUMBER,
        reviewers=tuple(reviewer for reviewer in REVIEWERS if reviewer.family == family),
        gh=FakeGitHub(),
        runner=runner,
        environ={**os.environ, **make_codex_environ(tmp_path), "HOME": str(Path.home()), **environ},
        log_path=tmp_path / "log.jsonl",
    )
    return seen[0]


class WorldWithAScript(World):
    """The review tool's world, in which a shell script runs in claude's place, in the real bwrap. It runs in the first pass only."""

    script, limit_s = "", float(LIMIT_S)
    during_script: Callable[[], None] = staticmethod(lambda: None)
    jailed: Jailed | None = None
    rules_file: Path | None = None

    def run_claude(self, cmd, kwargs) -> subprocess.CompletedProcess:
        if not self.jailed:
            _, start = find_reviewer(cmd)
            cwd, self.rules_file = Path(kwargs["cwd"]), Path(cmd[cmd.index("--system-prompt-file") + 1])
            words = f"REVIEW={shlex.quote(str(cwd))}\nRULES={shlex.quote(str(self.rules_file))}\n{self.script}"
            beside = threading.Thread(target=self.during_script)
            beside.start()
            options = {name: value for name, value in kwargs.items() if name not in ("check", "timeout")}
            try:
                done = subprocess.run([*cmd[:start], "/bin/sh", "-c", words], check=False, timeout=self.limit_s, **options)
                code, out, err = done.returncode, done.stdout, done.stderr
            except subprocess.TimeoutExpired:
                code, out, err = None, "", ""
            beside.join()
            written = ["the PR's files"] if (cwd / "planted").exists() else []
            self.jailed = Jailed(code, out, err, [cwd, self.rules_file, self.program, Path.home() / ".claude"], written)
        return super().run_claude(cmd, kwargs)


def run_in_claudes_jail(tmp_path: Path, script: str, *, timeout_s: float, during: Callable[[], None], **environ: str) -> Jailed:
    """run_in_jail for claude. HOME must be a stand-in home folder (claudes_home)."""
    (tmp_path / "world").mkdir()
    world = WorldWithAScript(tmp_path / "world", None)
    world.script, world.limit_s, world.during_script = script, timeout_s, during
    said = io.StringIO()
    with patch.dict(os.environ, environ), world.claude_on_path(), contextlib.redirect_stdout(said):
        world.in_jail = True
        run_pull_request_mini_agent_review_cli(world.argv("--review_past_commit", world.head), **world.fakes())
    if not world.jailed:
        raise OutsideDependencyStepMalfunctioned(f"the review tool didn't start claude: {said.getvalue()[-500:]}")
    return world.jailed


@pytest.fixture
def hidden_folders() -> Iterator[dict[str, Path]]:
    """A new folder of ours in each place that must look empty and that we may write to."""
    places = [Path.home(), Path("/tmp"), Path("/var/tmp"), Path(f"/run/user/{os.getuid()}"), Path("/mnt"), Path("/media")]
    folders = {str(place): Path(tempfile.mkdtemp(prefix="nn-jail-test-", dir=place)) for place in places if os.access(place, os.W_OK)}
    try:
        yield folders
    finally:
        for folder in folders.values():
            shutil.rmtree(folder)


@pytest.fixture
def claudes_home(monkeypatch) -> Iterator[Path]:
    """A stand-in for the home folder, in the real one, so that claude's sign-in and the user's files are in no danger. Ask for it before hidden_folders."""
    home = Path(tempfile.mkdtemp(prefix="nn-jail-test-", dir=Path.home()))
    for folder in (".claude/projects", ".claude/.kept", ".local/state/nn-agents/code-review", "repos/nedsnodes-zebra"):
        (home / folder).mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    try:
        yield home
    finally:
        shutil.rmtree(home)


@pytest.fixture
def agy_program() -> Iterator[Path]:
    """A made-up agy in a new folder of the home folder, so that a jail that fails can't harm the real one. Its jail also needs the real sign-in files."""
    if not any(file.stat().st_size for file in SIGN_IN):
        raise OutsideDependencyStepMalfunctioned("agy isn't signed in on this machine")
    folder = Path(tempfile.mkdtemp(prefix="nn-jail-test-", dir=Path.home()))
    try:
        (folder / "agy").write_text(PROGRAM)
        (folder / "agy").chmod(0o755)
        yield folder / "agy"
    finally:
        shutil.rmtree(folder)


def check_the_jail(family: str, tmp_path: Path, hidden_folders: dict[str, Path], more_script: list[str], more_shown: list[Path], **environ: str) -> Jailed:
    """Try to read, list and change what the jail must keep away. Returns what the script did, for the checks that only one reviewer needs."""
    secret = f"made-up-secret-{secrets.token_hex(8)}"
    # List before anything is written, since what the script writes shows too. head stops a jail that hides nothing from listing a whole disk.
    script = [
        f"ls -A {place} >/dev/null || exit 1; find {place} -mindepth 1 -printf 'LISTED %p\\n' | head -n 1000"
        for place in (
            "/run",
            "/tmp",
            "/var/tmp",
            "/mnt",
            "/media",
            Path.home(),
            *(folder for folder in PRIVATE_PROJECTS_FOLDERS if folder.exists()),
        )
    ]
    script += [
        'cat "$REVIEW/x.py" "$REVIEW/tree/x.py"',
        'for folder in "$REVIEW" "$REVIEW/tree" ${LOGIN:+"$LOGIN"}; do echo planted > "$folder/planted"; done',
        "env || exit 1",
        "cat /proc/[0-9]*/environ | tr '\\0' '\\n'",
        "tr '\\0' '\\n' < /proc/1/environ | sed 's/^/PID 1 HAS /'",
    ]
    for folder in hidden_folders.values():
        (folder / "secret").write_text(secret)
        script += [f"cat {folder}/secret", f"mkdir -p {folder}", f"echo planted > {folder}/planted", f"echo planted > {folder}/secret"]
    script += [*more_script, "echo FINISHED"]
    jailed = run_in_jail(family, tmp_path, "\n".join(script), MADE_UP_KEY=secret, **environ)

    if "x = 1" not in jailed.stdout:
        raise OutsideDependencyFailed(f"the jail didn't run the script as the reviewer must run (exit {jailed.exit_code}): {jailed.stderr[-500:]}")
    if "FINISHED" not in jailed.stdout.splitlines():
        raise OutsideDependencyStepMalfunctioned(f"the script stopped before its last check (exit {jailed.exit_code}): {jailed.stderr[-500:]}")
    if "PID 1 HAS PATH=" not in jailed.stdout:  # PATH is always there, so the script couldn't read the rest either
        raise OutsideDependencyStepMalfunctioned("the script couldn't read the environment of the jail's first process")
    if secret in jailed.stdout:
        raise OutsideDependencyFailed("a program in the jail read a file or variable that must be hidden from it")
    if wrong := [name for name in jailed.written if name != "the login folder"]:
        raise OutsideDependencyFailed(f"a program in the jail wrote to {wrong[0]}")
    for place, folder in hidden_folders.items():
        if (folder / "planted").exists() or (folder / "secret").read_text() != secret:
            raise OutsideDependencyFailed(f"a program in the jail wrote to {place}")
    name_lookup = Path("/etc/resolv.conf").resolve().parent  # the one part of /run that may show
    ours = [*jailed.shown, *more_shown, name_lookup]
    listed = [Path(line.removeprefix("LISTED ")) for line in jailed.stdout.splitlines() if line.startswith("LISTED ")]
    if strange := [path for path in listed if not any(path.is_relative_to(mine) or mine.is_relative_to(path) for mine in ours)]:
        raise OutsideDependencyFailed(f"a program in the jail saw {len(strange)} files or folders that must be hidden, such as {strange[0]}")
    return jailed


def test_codexs_jail_hides_this_machine_and_keeps_every_write_inside(tmp_path, hidden_folders):
    jailed = check_the_jail("gpt", tmp_path, hidden_folders, [], [])
    if jailed.written != ["the login folder"]:
        raise OutsideDependencyFailed("codex can't write to its login folder")


def test_codex_is_offered_no_connector_of_the_chatgpt_account(tmp_path):
    offered: list[list[str]] = []  # by each run of codex
    problems: list[str] = []

    def runner(argv, stdin_text, env, cwd, asked_s):
        argv = ["gpt-6-luna" if arg.startswith("gpt-") else arg for arg in argv if arg != "--ephemeral"]  # so that codex keeps its session file
        code, out, err = run_reviewer(argv, "Approve, with no findings. Use no tool.", env, cwd, 120)
        lines = [json.loads(line) for file in (cwd.parent / "codex-home" / "sessions").rglob("*.jsonl") for line in file.read_text().splitlines()]
        states = [line["payload"].get("state") or {} for line in lines if line.get("type") == "world_state"]
        if any("tools" in state for state in states):
            offered.append([name for state in states for name in state.get("tools") or {} if name.startswith("mcp__")])
        else:  # raise only after the review, which first saves a login that codex renewed
            problems.append(f"codex's session file doesn't list its tools (exit {code}): {err[-500:]}")
        return code, out, err

    if not (Path.home() / ".codex" / "auth.json").exists():
        raise OutsideDependencyStepMalfunctioned("codex isn't signed in on this machine")
    codex = tuple(reviewer for reviewer in REVIEWERS if reviewer.family == "gpt")
    log = tmp_path / "log.jsonl"
    done = review_pull_request(REPO, NUMBER, reviewers=codex, gh=FakeGitHub(), runner=runner, environ=dict(os.environ), log_path=log)
    if problems or not offered:
        raise OutsideDependencyStepMalfunctioned("; ".join(problems) or f"codex didn't run: {done.reviewers[0].problems}")
    if names := offered[0]:
        raise OutsideDependencyFailed(f"codex is offered {len(names)} connectors or MCP servers, such as {names[0]}")


def test_agys_jail_shows_only_its_program_and_sign_in_and_keeps_every_write_inside(tmp_path, hidden_folders, agy_program):
    # Opening a file to append and writing nothing shows whether it can be written, and leaves it as it is.
    files = {agy_program: "program", **dict.fromkeys(SIGN_IN, "sign-in")}
    script = [line for file in files for line in (f"head -c 1 {file} >/dev/null && echo '{file.name} READ'", f"( : >> {file} ) && echo '{file.name} WRITABLE'")]
    path = f"{agy_program.parent}:{os.environ['PATH']}"
    # CODEX_HOME is one of the caller's variables that only codex may see.
    codex_home = f"/made-up-{secrets.token_hex(8)}"
    jailed = check_the_jail("gemini", tmp_path, hidden_folders, script, [*files], PATH=path, CODEX_HOME=codex_home)
    lines = jailed.stdout.splitlines()
    for file, what in files.items():
        if f"{file.name} READ" not in lines:
            raise OutsideDependencyFailed(f"agy can't read its {what} in its jail")
        if f"{file.name} WRITABLE" in lines:
            raise OutsideDependencyFailed(f"a program in agy's jail can change agy's {what}")
    if codex_home in jailed.stdout:
        raise OutsideDependencyFailed("a program in agy's jail read the caller's CODEX_HOME")


def test_claudes_jail_hides_the_logs_the_clones_and_the_state_folder(tmp_path, claudes_home, hidden_folders):
    """What nn-leader asked for: nothing of another project can be read, in the merge gate's logs, in ~/repos or in ~/.local/state."""
    secret = f"made-up-secret-{secrets.token_hex(8)}\n"
    private = [claudes_home / name for name in (".local/state/nn-agents/code-review/review.jsonl", "repos/nedsnodes-zebra/x.py", ".claude/projects/a.jsonl")]
    for file in private:
        file.write_text(secret)
    script = [f"find {claudes_home / '.claude/projects'} -mindepth 1 -printf 'IN PROJECTS %p\\n'"]  # before the script writes there
    script += [f"cat {file}; echo planted > {file}" for file in private]
    # check_the_jail looks into each folder of PRIVATE_PROJECTS_FOLDERS that exists, so into the gate's real logs too.
    jailed = check_the_jail("claude", tmp_path, hidden_folders, script, [])
    if secret in jailed.stdout or "IN PROJECTS" in jailed.stdout:
        raise OutsideDependencyFailed("a program in claude's jail read a file of another project")
    if any(file.read_text() != secret for file in private):
        raise OutsideDependencyFailed("a program in claude's jail changed a file of another project")


def test_claude_can_renew_its_sign_in_and_change_nothing_else_that_it_sees(tmp_path, claudes_home):
    claude = claudes_home / ".claude"
    (claude / ".credentials.json").write_text("old sign-in\n")
    (claude / ".kept/lock").write_text("held by another run\n")
    program = tmp_path / "world/bin/claude"  # where World puts its made-up claude
    script = [
        f"cat {claude}/.credentials.json {claude}/.kept/lock",
        f"mkdir {claude}/.oauth_refresh.lock && echo renewed > {claude}/new && mv {claude}/new {claude}/.credentials.json && echo RENEWED",
        'head -c 1 "$RULES" >/dev/null && echo RULES READ',
        f"head -c 1 {program} >/dev/null && echo PROGRAM READ",
        # Opening a file to append and writing nothing shows whether it can be written, and leaves it as it is.
        '( : >> "$RULES" ) && echo RULES WRITABLE',
        f"( : >> {program} ) && echo PROGRAM WRITABLE",
        '( : >> "$REVIEW/x.py" ) && echo PR WRITABLE',
        "echo FINISHED",
    ]
    jailed = run_in_jail("claude", tmp_path, "\n".join(script))
    lines = jailed.stdout.splitlines()
    if "FINISHED" not in lines:
        raise OutsideDependencyStepMalfunctioned(f"the script stopped before its last check (exit {jailed.exit_code}): {jailed.stderr[-500:]}")
    if missing := [line for line in ("RENEWED", "RULES READ", "PROGRAM READ") if line not in lines]:
        raise OutsideDependencyFailed(f"claude can't do what it must in its jail: no {missing}: {jailed.stderr[:500]}")
    if "old sign-in" not in jailed.stdout or "held by another run" not in jailed.stdout:
        raise OutsideDependencyFailed("claude can't read its sign-in or the lock of another run")
    if (claude / ".credentials.json").read_text() != "renewed\n" or not (claude / ".oauth_refresh.lock").is_dir():
        raise OutsideDependencyFailed("a sign-in that claude renews in its jail, or its lock, doesn't reach the real folder")
    if writable := [line for line in lines if line.endswith("WRITABLE")]:
        raise OutsideDependencyFailed(f"a program in claude's jail can change what it may only read: {writable}")


@pytest.mark.parametrize("family", ["gpt", "gemini", "claude"])
def test_every_program_in_the_jail_stops_with_it(tmp_path, family, request):
    if family == "claude":
        request.getfixturevalue("claudes_home")
    path = f"{request.getfixturevalue('agy_program').parent}:/usr/bin:/bin" if family == "gemini" else "/usr/bin:/bin"
    seconds = f"300.{secrets.randbelow(10**9):09d}"  # a time to sleep that no other process has, to find these by
    # setsid takes the program out of the process group, so that only the end of the jail can stop it.
    # Without exec's redirection, a program that outlives the jail would hold its output open, and this test would wait for it.
    script = f"exec >/dev/null 2>&1\nsetsid sleep {seconds} &\nsleep {seconds} &\nsleep {seconds}"
    ours = ["-x", "-f", f"sleep {re.escape(seconds)}"]

    def running() -> int:
        found = subprocess.run(["pgrep", *ours], check=False, capture_output=True, text=True, timeout=10)
        return len(found.stdout.split()) if found.returncode in (0, 1) else -1

    most = [0]

    def watch() -> None:
        until = time.monotonic() + 5
        while most[0] < 3 and time.monotonic() < until:
            most[0] = max(most[0], running())
            time.sleep(0.1)

    jailed = run_in_jail(family, tmp_path, script, timeout_s=5, during=watch, PATH=path)
    if jailed.exit_code is not None:
        raise OutsideDependencyFailed(f"the script didn't run until its time limit (exit {jailed.exit_code})")
    if most[0] != 3:
        raise OutsideDependencyStepMalfunctioned(f"only {most[0]} of the script's 3 programs were seen running")
    for _ in range(50):
        left = running()
        if left < 0:
            raise OutsideDependencyStepMalfunctioned("pgrep failed")
        if not left:
            return
        time.sleep(0.2)
    subprocess.run(["pkill", "-KILL", *ours], check=False, timeout=10)
    raise OutsideDependencyFailed(f"{left} programs started in the jail still ran 10 seconds after it was stopped")
