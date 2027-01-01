"""Run codex or Claude as a plain tester, one of their proofs, or uv sync for a checkout, in a jail (test_systems__contract, section 10).

Usage: python -m nn.test_systems.plain_tester_timer_run.jailed_run --tester codex|claude --case FOLDER --handin FOLDER < BRIEF
       python -m nn.test_systems.plain_tester_timer_run.jailed_run --proof FILE --checkout FOLDER
       python -m nn.test_systems.plain_tester_timer_run.jailed_run --sync PROJECT_FOLDER --checkout FOLDER

The jail has no home folder and sees of the disk only the system and what it is given. It sees a checkout as an overlay: what it changes
there is gone when it ends. A tester gets before/, after/ and in/ of its case, and reaches only the hosts of its own model. A proof has no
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

from nn.common.claude_failure__common import describe_claude_failure
from nn.common.command_frame__common import ToolArgumentParser
from nn.design_to_main.code_review.pull_request_review.pull_request_review import (
    find_codex_auth_file,
    parse_codex_usage,
    save_refreshed_codex_login,
)
from nn.design_to_main.code_review.reviewer_jail__common import RESOLVER_FOLDER, build_reviewer_jail
from nn.pinfo.prose_review.cold_read.codex_reader_run import find_codex_error, price_codex_usage

CODEX_MODEL = "gpt-6.3-astra"
CODEX_EFFORT = "high"
CLAUDE_MODEL = "claude-opus-5-6"
MODEL_HOSTS = {"codex": ("openai.com", "chatgpt.com"), "claude": ("anthropic.com",)}
TESTER_LIMIT_S = 40 * 60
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
READ_CLAUDE_TOKEN = 'CLAUDE_CODE_OAUTH_TOKEN=$(cat /tmp/model_home/token) exec "$@"'  # every process can read a command line, so it isn't in that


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


def build_tester_jail(case: Path, handin: Path, model_home: Path, socket: Path, variables: dict[str, str], mounts: list[str]) -> list[str]:
    """The jail of a tester, up to its own command. model_home, which holds its login, is /tmp/model_home there."""
    mounts = [*mount_for_every_jail(), *CUT_OFF_NETWORK, *mounts]
    for checkout in (case / "before", case / "after"):
        mounts += mount_checkout(checkout)
        if (checkout / TESTING_PAGES).is_dir():
            mounts += ["--tmpfs", str(checkout / TESTING_PAGES)]
    mounts += ["--bind", str(handin), str(handin), "--bind", str(model_home), "/tmp/model_home", "--ro-bind", str(socket), "/tmp/proxy.sock"]
    proxy = "http://127.0.0.1:3128"
    variables = {**JAIL_VARIABLES, "HTTPS_PROXY": proxy, "https_proxy": proxy, "PATH": JAIL_PATH, **variables}
    return [*build_reviewer_jail(case / "in", case / "in", mounts, variables), "bash", "-c", BRIDGE_TO_PROXY, "bash"]


def run_in_model_jail(tester: str, command: list[str], brief: str, socket: Path, output: Path, errors: Path) -> int | None:
    """Run the command while the proxy lets it reach its model. Returns its exit code, or None if it was stopped at the time limit."""
    proxy = subprocess.Popen([sys.executable, str(Path(__file__).with_name("model_proxy.py")), str(socket), *MODEL_HOSTS[tester]])
    try:
        while not socket.exists():
            if proxy.poll() is not None:
                raise RuntimeError(f"model_proxy ended with exit code {proxy.returncode}")
            time.sleep(0.05)
        with output.open("w") as stdout, errors.open("w") as stderr:
            return subprocess.run(
                command, check=False, input=brief, text=True, stdout=stdout, stderr=stderr, timeout=TESTER_LIMIT_S, env=LAUNCH_ENVIRONMENT
            ).returncode
    except subprocess.TimeoutExpired:
        return None
    finally:
        proxy.kill()
        proxy.wait()


def run_codex(case: Path, handin: Path, brief: str, folder: Path) -> tuple[int | None, float | None, str]:
    """Its exit code, its cost and its error. When it is stopped at its time limit, its cost isn't known."""
    auth_file = find_codex_auth_file(dict(os.environ))
    login = auth_file.read_bytes()
    socket, model_home, output, errors = (folder / name for name in ("proxy.sock", "model_home", "output.jsonl", "errors.txt"))
    copy = model_home / "auth.json"
    copy.touch(mode=0o600)
    copy.write_bytes(login)
    command = [
        "codex",
        "exec",
        "-m",
        CODEX_MODEL,
        "--effort",
        CODEX_EFFORT,
        "-c",
        "approval_policy=never",
        "-c",
        "project_doc_max_bytes=0",
    ]
    # The fast speeds use up the weekly limit faster.
    command += ["--disable", "fast_mode", "--disable", "ultrafast_mode"]
    # The login brings the account's connectors, such as Gmail, which no jail keeps out.
    command += ["--web-search", "disabled", "--ignore-user-config", "--disable", "apps", "--disable", "plugins", "--disable", "remote_plugin"]
    command += ["-s", "danger-full-access", "--skip-git-repo-check", "--ephemeral", "--json", "-"]
    jail = build_tester_jail(case, handin, model_home, socket, {"CODEX_HOME": "/tmp/model_home"}, [])
    try:
        exit_code = run_in_model_jail("codex", [*jail, *command], brief, socket, output, errors)
    finally:
        save_refreshed_codex_login(login, copy, auth_file)
    answer = output.read_text(encoding="utf-8")
    return exit_code, price_codex_usage(CODEX_MODEL, parse_codex_usage(answer)), find_codex_error(answer, errors.read_text(encoding="utf-8"))


def run_claude(case: Path, handin: Path, brief: str, folder: Path) -> tuple[int | None, float | None, str]:
    """As run_codex. Claude gets only the sign-in's short-lived token, so it can't renew or change the machine's sign-in."""
    sign_in = json.loads((Path.home() / ".claude/.credentials.json").read_text(encoding="utf-8"))
    claude = (Path.home() / ".local/bin/claude").resolve()
    variables = {
        "CLAUDE_CONFIG_DIR": "/tmp/model_home",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "IS_SANDBOX": "1",
    }
    socket, model_home, output, errors = (folder / name for name in ("proxy.sock", "model_home", "output.json", "errors.txt"))
    token = model_home / "token"
    token.touch(mode=0o600)
    token.write_text(sign_in["claudeAiOauth"]["accessToken"], encoding="utf-8")
    command = [
        "bash",
        "-c",
        READ_CLAUDE_TOKEN,
        "bash",
        "claude",
        "-p",
        "--model",
        CLAUDE_MODEL,
        "--effort",
        "high",
        "--setting-sources=",
        "--strict-mcp-config",
    ]
    command += ["--tools", "Bash,Read,Write,Edit,Grep,Glob", "--permission-mode", "bypassPermissions", "--output-format", "json"]
    jail = build_tester_jail(case, handin, model_home, socket, variables, ["--ro-bind", str(claude), "/tmp/bin/claude"])
    exit_code = run_in_model_jail("claude", [*jail, *command], brief, socket, output, errors)
    answer = output.read_text(encoding="utf-8")
    try:
        result = json.loads(answer)
    except ValueError:  # it was stopped before it said anything
        result = {}
    if exit_code == 0 and result.get("is_error"):  # as at a usage limit
        exit_code = 1
    return exit_code, result.get("total_cost_usd"), describe_claude_failure(answer, errors.read_text(encoding="utf-8"))


def run_tester(tester: str, case: Path, handin: Path, brief: str) -> dict:
    """Run a tester once. What it has handed in so far counts when it is stopped at its time limit."""
    with tempfile.TemporaryDirectory(prefix="plain_tester_", dir="/tmp") as name:  # a socket's path may have at most 107 characters
        folder = Path(name)
        (folder / "model_home").mkdir(mode=0o700)
        exit_code, cost_usd, error = {"codex": run_codex, "claude": run_claude}[tester](case, handin, brief, folder)
    problem = None
    if exit_code is None:
        problem = f"stopped after {TESTER_LIMIT_S // 60} minutes"
    elif exit_code != 0:
        problem = f"exited {exit_code}: {error}"
    return {"exit_code": exit_code, "cost_usd": cost_usd, "problem": problem}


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
    parser = ToolArgumentParser(tool_name="jailed_run", description="Run a plain tester, one of its proofs, or uv sync, in a jail.")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--tester", choices=sorted(MODEL_HOSTS), help="run this tester with the brief on stdin; needs --case and --handin")
    what.add_argument("--proof", type=Path, help="run this pytest file; needs --checkout")
    what.add_argument("--sync", type=Path, help="make the environment of the project in this folder; needs --checkout")
    parser.add_argument("--handin", type=Path, help="the folder for what the tester hands in")
    parser.add_argument("--case", type=Path, help="the folder with in/, before/ and after/")
    parser.add_argument("--checkout", type=Path, help="the code to run the proof on, or that holds the project")
    options = parser.parse_args(arguments)
    try:
        if options.tester and options.case and options.handin:
            print(json.dumps(run_tester(options.tester, options.case.resolve(), options.handin.resolve(), sys.stdin.read())))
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
    parser.error("--tester needs --case and --handin, and --proof and --sync need --checkout")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
