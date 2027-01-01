"""A stand-in for GitHub's repository and for the machine, for the tests of the combined test."""

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

REPO = "nedsnodes/NN"
TOKEN = "merge-token-of-the-caller"
PYTEST = "uv run pytest"
SETTINGS_FILE = "project_settings.json"


def git(folder, *args):
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    return subprocess.run(["git", "-C", str(folder), *identity, *args], check=True, capture_output=True, text=True).stdout.strip()


class FakeMachine:
    """Runs git for real, against the local origin, and answers for nn-merge-test with a prepared report."""

    def __init__(self, origin, report=None, returncode=0):
        self.url = f"https://github.com/{REPO}.git"
        self.origin, self.report, self.returncode = origin, report, returncode
        self.spec, self.calls = None, []

    def __call__(self, cmd, **options):
        self.calls.append((cmd, options))
        if cmd[0] != "sudo":
            del options["check"]
            return subprocess.run([str(self.origin.folder) if part == self.url else part for part in cmd], check=False, **options)
        assert cmd[:5] == ["sudo", "-n", "-H", "-u", "nn-merge-test"]
        self.spec = json.loads(cmd[-1])
        report = self.report or {"state": "ran", "results": [passed(command) for _, command in self.spec["commands"]]}
        return subprocess.CompletedProcess(cmd, self.returncode, json.dumps(report).encode(), b"sudo: a password is required")


def passed(command):
    return {"command": command, "returncode": 0, "failed_tests": [], "output_tail": ""}


BWRAP_STAND_IN = """#!{python}
import json, os, sys
args = sys.argv[1:]
with open(sys.argv[0] + "_arguments", "a") as file:
    print(json.dumps(args), file=file)
os.chdir(args[args.index("--chdir") + 1])
env = {{args[i + 1]: args[i + 2] for i, arg in enumerate(args) if arg == "--setenv"}}
command = args[-3:]
os.execvpe(command[0], command, env | {{"PATH": {fake_uv!r} + ":" + env.get("PATH", os.defpath)}})
"""


# Fails if it isn't started at the top of the combined files. For --fake-exit=N it says so on stderr and exits with N.
FAKE_UV = """#!/bin/sh
test -f from_pr.txt && test -f from_main.txt || exit 9
case "$*" in *--fake-exit=*) echo the-end-of-uv >&2; exit "${*##*--fake-exit=}";; esac
"""


class StandInMachine:
    """Runs everything for real but the user and the jail, as section 7.2 of the contract describes.
    paths holds each path that a call names."""

    def __init__(self, origin, tmp_path):
        self.origin, self.home, self.bin = origin, tmp_path / "test-home", tmp_path / "bin"
        self.stop_once_there, self.stopped_at = None, None
        self.paths: set[Path] = set()
        self.home.mkdir()
        self.bin.mkdir()
        bwrap = self.bin / "bwrap"
        bwrap.write_text(BWRAP_STAND_IN.format(python=sys.executable, fake_uv=str(tmp_path / "fake-uv")))
        bwrap.chmod(0o755)
        (tmp_path / "fake-uv").mkdir()
        (tmp_path / "fake-uv" / "uv").write_text(FAKE_UV)
        (tmp_path / "fake-uv" / "uv").chmod(0o755)

    def __call__(self, cmd, **options):
        env, check = dict(options.pop("env", None) or {}), options.pop("check", False)
        self.paths |= {Path(part) for part in map(str, [*cmd, options.get("cwd")]) if part.startswith("/") and "\n" not in part}
        if cmd[0] == "sudo":
            cmd = cmd[cmd.index("nn-merge-test") + 1 :]
            env |= {"HOME": str(self.home), "PATH": f"{self.bin}:{env.get('PATH', '/usr/bin:/bin')}"}
            if self.stop_once_there:
                return self.run_and_stop(cmd, env, **options)
        url = f"https://github.com/{REPO}.git"
        return subprocess.run([str(self.origin.folder) if part == url else part for part in cmd], check=check, env=env, **options)

    def run_and_stop(self, cmd, env, input=None, capture_output=True, timeout=60, **options):
        """Sends SIGTERM to what is started in place of sudo, once a command of the list has made the file."""
        with subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options) as process:
            stopper = threading.Thread(target=self.stop, args=[process])
            stopper.start()
            stdout, stderr = process.communicate(input, timeout)
            stopper.join()
        return subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)

    def stop(self, process):
        deadline = time.monotonic() + 15
        while not self.stop_once_there.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.stopped_at = time.monotonic()
        process.terminate()


needs_timeout = pytest.mark.skipif(not Path("/usr/bin/timeout").exists(), reason="the combined test needs /usr/bin/timeout, which a Mac lacks")


def settings(tests, *, setup=(("", "true"),), checks=(), required_test=PYTEST, **others):
    """The text of a project_settings.json."""
    required = {"main_branch": "main", "worktrees": "../worktrees", "setup": setup, "checks": checks, "tests": tests}
    for_reviews_and_merges = {"manager": "some_manager", "reviewers": ["claude"], "review_rules": [], "github_checks": "none"}
    return json.dumps(required | {"required_test": required_test, "test_selection": "all"} | for_reviews_and_merges | others)
