"""The real bwrap must keep what runs inside it away from this machine, and stop all of it at the time limit (the contract's sections 4 and 5).

pull_request_review builds its real bwrap command. A harmless shell script takes codex's place in it, so no model runs and nothing is paid.
Run it with: uv run pytest -o addopts="--import-mode=importlib" FILE
"""

from __future__ import annotations

import os
import re
import secrets
import shlex
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from nn.design_to_main.code_review.pull_request_review.pull_request_review import REVIEWERS, review_pull_request, run_reviewer
from nn.design_to_main.code_review.tests.code_review_test_helpers__common import NUMBER, REPO, FakeGitHub, make_codex_environ, write_nn_files
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import OutsideDependencyFailed, OutsideDependencyNoAnswer

LIMIT_S = 30


@dataclass
class Jailed:
    """What one script did inside the jail."""

    exit_code: int | None
    stdout: str
    stderr: str
    review_folder: Path
    login_folder: Path
    written: dict[str, bool]  # whether a file the script tried to write in the PR's files, or in the login folder, was there afterwards


def run_in_codexs_jail(tmp_path: Path, script: str, timeout_s: float = LIMIT_S, **environ: str) -> Jailed:
    """Run a shell script in the bwrap that pull_request_review makes for codex. It gets the login folder as $LOGIN."""
    if not shutil.which("bwrap"):
        raise OutsideDependencyNoAnswer("bwrap isn't installed")
    seen: list[Jailed] = []

    def runner(argv, stdin_text, env, cwd, asked_s):
        start = [Path(arg).name for arg in argv].index("codex")
        login = Path(argv[argv.index("--bind") + 1])
        inside = ["/bin/sh", "-c", f"LOGIN={shlex.quote(str(login))}\n{script}"]
        code, out, err = run_reviewer([*argv[:start], *inside], "", env, cwd, timeout_s)
        written = {"files": (cwd / "planted").exists(), "login": (login / "planted").exists()}
        seen.append(Jailed(code, out, err, Path(cwd).parent, login, written))
        return code, "", ""

    review_pull_request(
        REPO,
        NUMBER,
        reviewers=tuple(reviewer for reviewer in REVIEWERS if reviewer.family == "gpt"),
        nn_dir=write_nn_files(tmp_path / "NN"),
        gh=FakeGitHub(),
        runner=runner,
        environ={**os.environ, **make_codex_environ(tmp_path), "HOME": str(Path.home()), **environ},
        log_path=tmp_path / "log.jsonl",
    )
    return seen[0]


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


def test_codexs_jail_hides_this_machine_and_keeps_every_write_inside(tmp_path, hidden_folders):
    secret = f"made-up-secret-{secrets.token_hex(8)}"
    script = [
        "find /run -mindepth 1 -printf 'LISTED %p\\n'",
        "cat x.py",
        "echo planted > planted",
        'echo planted > "$LOGIN/planted"',
        "env || exit 1",
        "cat /proc/[0-9]*/environ | tr '\\0' '\\n'",
        "tr '\\0' '\\n' < /proc/1/environ | sed 's/^/PID 1 HAS /'",
    ]
    for folder in hidden_folders.values():
        (folder / "secret").write_text(secret)
        script += [f"cat {folder}/secret", f"mkdir -p {folder}", f"echo planted > {folder}/planted", f"echo planted > {folder}/secret"]
    script += [
        f'names=$(ls -A {place}) || exit 1; for name in $names; do echo "LISTED {place}/$name"; done'
        for place in ("/tmp", "/var/tmp", "/mnt", "/media", Path.home())
    ]
    script.append("echo FINISHED")
    jailed = run_in_codexs_jail(tmp_path, "\n".join(script), MADE_UP_KEY=secret)

    if "x = 1" not in jailed.stdout or not jailed.written["login"]:
        raise OutsideDependencyFailed(f"the jail didn't run the script as codex must run (exit {jailed.exit_code}): {jailed.stderr[-500:]}")
    if "FINISHED" not in jailed.stdout.splitlines():
        raise OutsideDependencyNoAnswer(f"the script stopped before its last check (exit {jailed.exit_code}): {jailed.stderr[-500:]}")
    if "PID 1 HAS PATH=" not in jailed.stdout:  # PATH is always there, so the script couldn't read the rest either
        raise OutsideDependencyNoAnswer("the script couldn't read the environment of the jail's first process")
    if secret in jailed.stdout:
        raise OutsideDependencyFailed("a program in codex's jail read a file or variable that must be hidden from it")
    if jailed.written["files"]:
        raise OutsideDependencyFailed("a program in codex's jail wrote to the PR's files")
    for place, folder in hidden_folders.items():
        if (folder / "planted").exists() or (folder / "secret").read_text() != secret:
            raise OutsideDependencyFailed(f"a program in codex's jail wrote to {place}")
    ours = [*hidden_folders.values(), jailed.review_folder, jailed.login_folder]
    listed = [Path(line.removeprefix("LISTED ")) for line in jailed.stdout.splitlines() if line.startswith("LISTED ")]
    name_lookup = Path("/etc/resolv.conf").resolve().parent  # the one part of /run that may show
    listed = [path for path in listed if not (path.is_relative_to("/run") and path.is_relative_to(name_lookup))]
    if strange := [str(path) for path in listed if not any(folder.is_relative_to(path) for folder in [*ours, name_lookup])]:
        raise OutsideDependencyFailed(f"a program in codex's jail saw {len(strange)} files or folders that must be hidden, such as {strange[0]}")


def test_every_program_in_codexs_jail_stops_with_it(tmp_path):
    seconds = f"300.{secrets.randbelow(10**9):09d}"  # a time to sleep that no other process has, to find these by
    # setsid takes the program out of the process group, so that only the end of the jail can stop it.
    # Without exec's redirection, a program that outlives the jail would hold its output open, and this test would wait for it.
    # It writes the file that shows it started, so that the test can't pass without it.
    script = f"""exec >/dev/null 2>&1
export LOGIN
setsid sh -c 'echo planted > "$LOGIN/planted"; exec sleep {seconds}' &
sleep {seconds} &
sleep {seconds}"""
    ours = ["-x", "-f", f"sleep {re.escape(seconds)}"]
    jailed = run_in_codexs_jail(tmp_path, script, timeout_s=3)
    if jailed.exit_code is not None or not jailed.written["login"]:
        raise OutsideDependencyFailed(f"the script didn't run until its time limit (exit {jailed.exit_code})")
    for _ in range(50):
        found = subprocess.run(["pgrep", *ours], check=False, capture_output=True, text=True, timeout=10)
        if found.returncode not in (0, 1):
            raise OutsideDependencyNoAnswer(f"pgrep failed: {found.stderr[-500:]}")
        left = found.stdout.split()
        if not left:
            return
        time.sleep(0.2)
    subprocess.run(["pkill", "-KILL", *ours], check=False, timeout=10)
    raise OutsideDependencyFailed(f"{len(left)} programs started in codex's jail still ran 10 seconds after it was stopped")
