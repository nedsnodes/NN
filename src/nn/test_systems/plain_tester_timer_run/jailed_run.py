"""Run codex as a plain tester, one of its proofs, or uv sync for a checkout, in a jail (test_systems__contract, section 10).

Usage: python -m nn.test_systems.plain_tester_timer_run.jailed_run --codex --handin FOLDER < BRIEF
       python -m nn.test_systems.plain_tester_timer_run.jailed_run --proof FILE --checkout FOLDER
       python -m nn.test_systems.plain_tester_timer_run.jailed_run --sync PROJECT_FOLDER --checkout FOLDER

The jail has no home folder and sees of the disk only the system and what it is given. It sees a checkout as an overlay: what it changes
there is gone when it ends. codex finds before/, after/ and in/ beside FOLDER, and reaches only the hosts of its own model. A proof has no
network: exit code 1 is a failed test, 0 a passed one, and any other means that it couldn't run.
uv sync makes the environment of one project; it has network, and may write to the checkout.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from nn.common.command_frame__common import ToolArgumentParser
from nn.design_to_main.code_review.pull_request_review.pull_request_review import (
    RESOLVER_FOLDER,
    build_reviewer_jail,
    find_codex_auth_file,
    parse_codex_usage,
    save_refreshed_codex_login,
)
from nn.pinfo.prose_review.cold_read.codex_reader_run import find_codex_error, price_codex_usage

MODEL = "gpt-6.3-astra"
MODEL_HOSTS = ("openai.com", "chatgpt.com")
CODEX_LIMIT_S = 40 * 60
PROOF_LIMIT_S = 120
SYNC_LIMIT_S = 540
LAUNCH_ENVIRONMENT = {"PATH": "/usr/local/bin:/usr/bin:/bin"}  # a jail can read the environment of the bwrap that made it
COULD_NOT_RUN = 2
MERGE_GATE_LOGS = "/var/lib/nn-merge-gate"  # everybody can read them, and a program under test would take them for its own
TESTING_PAGES = "src/nn/test_systems/docs"  # a plain tester gets none of our pages on testing
CUT_OFF_NETWORK = ("--unshare-net", "--tmpfs", str(RESOLVER_FOLDER))  # through the resolver's socket, a program could still look up names outside
JAIL_VARIABLES = {"UV_OFFLINE": "1", "UV_NO_SYNC": "1", "TMPDIR": "/tmp", "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8"}
JAIL_PATH = "/tmp/bin:/usr/local/bin:/usr/bin:/bin"  # /tmp/bin holds uv
BRIDGE_TO_PROXY = 'socat TCP-LISTEN:3128,bind=127.0.0.1,fork,reuseaddr UNIX-CONNECT:/tmp/proxy.sock & sleep 0.5; exec "$@"'


def mount_read_only(path: Path) -> list[str]:
    return ["--ro-bind", str(path), str(path)]


def mount_checkout(checkout: Path) -> list[str]:
    return ["--overlay-src", str(checkout), "--tmp-overlay", str(checkout)]


def mount_for_every_jail() -> list[str]:
    """uv, and the Python versions that it installed, which the checkouts' environments link to; the merge gate's logs are hidden."""
    return [
        *mount_read_only(Path.home() / ".local/share/uv/python"),
        "--ro-bind",
        str(Path.home() / ".local/bin/uv"),
        "/tmp/bin/uv",
        "--tmpfs",
        MERGE_GATE_LOGS,
    ]


def sync_project(project: Path, checkout: Path) -> int:
    """Make the project's environment in a jail with network but without logins, because a build runs code of the pull request."""
    variables = {"PATH": JAIL_PATH, "UV_CACHE_DIR": "/tmp/uv_cache", "UV_LINK_MODE": "copy", "LANG": "C.UTF-8"}
    mounts = [*mount_for_every_jail(), "--bind", str(checkout), str(checkout)]
    command = [*build_reviewer_jail(checkout, project, mounts, variables), "uv", "sync", "--frozen", "--project", str(project)]
    return subprocess.run(command, check=False, timeout=SYNC_LIMIT_S, env=LAUNCH_ENVIRONMENT).returncode


def build_codex_command(case: Path, handin: Path, codex_home: Path, socket: Path) -> list[str]:
    mounts = [*mount_for_every_jail(), *CUT_OFF_NETWORK]
    for checkout in (case / "before", case / "after"):
        mounts += mount_checkout(checkout)
        if (checkout / TESTING_PAGES).is_dir():
            mounts += ["--tmpfs", str(checkout / TESTING_PAGES)]
    mounts += ["--bind", str(handin), str(handin), "--bind", str(codex_home), "/tmp/codex_home", "--ro-bind", str(socket), "/tmp/proxy.sock"]
    proxy = "http://127.0.0.1:3128"
    variables = {**JAIL_VARIABLES, "CODEX_HOME": "/tmp/codex_home", "HTTPS_PROXY": proxy, "https_proxy": proxy, "PATH": JAIL_PATH}
    command = ["codex", "exec", "-m", MODEL, "-c", "model_reasoning_effort=high", "-c", "approval_policy=never", "-c", "project_doc_max_bytes=0"]
    # The login brings the account's connectors, such as Gmail, which no jail keeps out.
    command += ["--web-search", "disabled", "--ignore-user-config", "--disable", "apps", "--disable", "plugins", "--disable", "remote_plugin"]
    command += ["-s", "danger-full-access", "--skip-git-repo-check", "--ephemeral", "--json", "-"]
    return [*build_reviewer_jail(case / "in", case / "in", mounts, variables), "bash", "-c", BRIDGE_TO_PROXY, "bash", *command]


def run_codex(handin: Path, brief: str) -> dict:
    """Run codex once. Its output so far counts when it is stopped at its time limit, but then its cost isn't known."""
    auth_file = find_codex_auth_file(dict(os.environ))
    login = auth_file.read_bytes()
    with tempfile.TemporaryDirectory(prefix="plain_tester_", dir="/tmp") as folder:  # a socket's path may have at most 107 characters
        socket, codex_home, events, errors = (Path(folder) / name for name in ("proxy.sock", "codex_home", "events.jsonl", "errors.txt"))
        codex_home.mkdir(mode=0o700)
        copy = codex_home / "auth.json"
        copy.touch(mode=0o600)
        copy.write_bytes(login)
        proxy = subprocess.Popen([sys.executable, str(Path(__file__).with_name("model_proxy.py")), str(socket), *MODEL_HOSTS])
        try:
            while not socket.exists():
                if proxy.poll() is not None:
                    raise RuntimeError(f"model_proxy ended with exit code {proxy.returncode}")
                time.sleep(0.05)
            command = build_codex_command(handin.parent, handin, codex_home, socket)
            with events.open("w") as stdout, errors.open("w") as stderr:
                try:
                    exit_code = subprocess.run(
                        command, check=False, input=brief, text=True, stdout=stdout, stderr=stderr, timeout=CODEX_LIMIT_S, env=LAUNCH_ENVIRONMENT
                    ).returncode
                except subprocess.TimeoutExpired:
                    exit_code = None
        finally:
            proxy.kill()
            proxy.wait()
            save_refreshed_codex_login(login, copy, auth_file)
        output, error_output = events.read_text(encoding="utf-8"), errors.read_text(encoding="utf-8")
    problem = None
    if exit_code is None:
        problem = f"codex was stopped after {CODEX_LIMIT_S // 60} minutes"
    elif exit_code != 0:
        problem = f"codex exited {exit_code}: {find_codex_error(output, error_output)}"
    return {"exit_code": exit_code, "cost_usd": price_codex_usage(MODEL, parse_codex_usage(output)), "problem": problem}


def find_proof_folder(proof: Path, checkout: Path) -> Path:
    """The folder of the checkout that the proof's first lines name, or its top."""
    first_lines = "\n".join(proof.read_text(encoding="utf-8").splitlines()[:8])
    named = (checkout / path.rstrip("/.") for path in re.findall(r"src/nn/[\w/\-.]*", first_lines))
    return next((folder for folder in named if folder.is_dir()), checkout)


def judge_proof_run(exit_code: int, output: str) -> int:
    """1 for a failed test, 0 for a passed one, else COULD_NOT_RUN: pytest exits 1 for a test that failed and also for a fixture that broke."""
    counts = output.strip().rpartition("\n")[2]
    if exit_code == 1 and " failed" in counts and " error" not in counts:
        return 1
    return 0 if exit_code == 0 and " passed" in counts else COULD_NOT_RUN


def run_proof(proof: Path, checkout: Path) -> int:
    folder = find_proof_folder(proof, checkout)
    project = next((parent for parent in (folder, *folder.parents) if (parent / ".venv").is_dir()), None)
    if project is None or not project.is_relative_to(checkout):
        return COULD_NOT_RUN
    place = str(folder / proof.name)
    mounts = [*mount_for_every_jail(), *mount_checkout(checkout), "--ro-bind", str(proof), place, *CUT_OFF_NETWORK]
    command = [str(project / ".venv/bin/python"), "-m", "pytest", "-q", "-n", "0", "-p", "no:cacheprovider", "--tb=no", place]
    try:
        done = subprocess.run(
            [*build_reviewer_jail(checkout, folder, mounts, {**JAIL_VARIABLES, "PATH": JAIL_PATH}), *command],
            check=False,
            capture_output=True,
            text=True,
            timeout=PROOF_LIMIT_S,
            env=LAUNCH_ENVIRONMENT,
        )
    except subprocess.TimeoutExpired:
        return COULD_NOT_RUN
    print(done.stdout[-2000:], done.stderr[-2000:], file=sys.stderr)
    return judge_proof_run(done.returncode, done.stdout)


def main(arguments: list[str]) -> int:
    parser = ToolArgumentParser(tool_name="jailed_run", description="Run codex as a plain tester, one of its proofs, or uv sync, in a jail.")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--codex", action="store_true", help="run codex with the brief on stdin; needs --handin")
    what.add_argument("--proof", type=Path, help="run this pytest file; needs --checkout")
    what.add_argument("--sync", type=Path, help="make the environment of the project in this folder; needs --checkout")
    parser.add_argument("--handin", type=Path, help="the folder for what codex hands in, beside in/, before/ and after/")
    parser.add_argument("--checkout", type=Path, help="the code to run the proof on, or that holds the project")
    options = parser.parse_args(arguments)
    try:
        if options.codex and options.handin:
            print(json.dumps(run_codex(options.handin.resolve(), sys.stdin.read())))
            return 0
        if options.proof and options.checkout:
            return run_proof(options.proof.resolve(), options.checkout.resolve())
        if options.sync and options.checkout:
            return sync_project(options.sync.resolve(), options.checkout.resolve())
    except Exception as error:  # noqa: BLE001 - Python's own exit code for it is 1, which would count as a failed test
        reason = f"{type(error).__name__}: {error}"
        print(f"jailed_run: {reason}", file=sys.stderr)
        print(json.dumps({"output_state": "error", "reasons": [reason]}))
        return COULD_NOT_RUN
    parser.error("--codex needs --handin, and --proof and --sync need --checkout")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
