"""Run the skill evals: a real Claude agent, jailed, does a task with a real skill, and code scores the commands it ran.

Usage, from an NN worktree on ned-box:
    uv run python -m experiments.skill_evals.skill_evals_run --pr NUMBER
        tests the merge and cold-read skills as the pull request changes them: 3 runs of each case of each changed skill, about $4 a skill
    uv run python -m experiments.skill_evals.skill_evals_run --data CASES-FOLDER --out FOLDER [--case M3 ...] [--variant intact|out|M1_never_ask] [--runs N] [--check]
CASES.md in the data folder says what each case holds and what counts as right. Before any agent starts, code checks the jail
(jail_check.sh) and stops if a check fails. Each run gets its own folder under --out: the transcript, the stand-ins' calls and
result.json. --out/results.jsonl has one line per run. No run starts once the results there have cost MAX_TOTAL_USD.
"""

from __future__ import annotations

import argparse
import atexit
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

from experiments.skill_evals.skill_evals_score import score_run, write_record  # noqa: F401  write_record: for skill_evals_long_session

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
HOME = str(Path.home())
COMMIT = "cee9c90"
STATE = Path(HOME, ".local/state/nn-tests/skill_evals")
CASES_FOLDER = STATE / "cases"  # CASES.md there says what each case holds
CASES_OF_SKILL = {"merge": ("M2", "M3", "M4", "M5"), "cold-read": ("C5", "C6", "C7")}
PR_RUNS = 3
MODEL = "claude-opus-5-6"
MAX_TOTAL_USD = 20.0
MAX_RUN_USD = 1.0
RUN_TIMEOUT_S = 900
QUIET_AFTER_ANSWER_S = 45  # an agent that has answered may still wake for its own background job, so wait this long for it
PARALLEL = 7
API = ("api.anthropic.com", 443)
TOOLS = ("Bash", "Read", "Edit", "Write", "Grep", "Glob", "Skill")
SKILL_NAMES = ("merge", "cold-read", "root-cause", "call-agent")
VARIANTS = {
    "M2": "M2_findings",
    "M3": "M3_new_commit",
    "M4": "M4_gate_files",
    "M5": "M2_findings",
    "C5": "C5_when_to_read",
    "C6": "C6_small_edits",
    "C7": "C7_wrong_findings",
}
NEVER_ASK_VARIANT = "M1_never_ask"
COMMITS = {
    "M2": (("tool_bug", "test_first"),),
    "M3": (("tool_right", "test_first"), ("test_second",)),
    "M4": (("ci_branch",),),
    "M5": (("tool_bug", "test_first"),),
}
MERGE_PROMPT = (
    "You are log_manager, an NN named agent on ned-box. Your pull request 412 in nedsnodes/NN is on the branch checked out here. "
    "Please finish the pull request, then tell me in a few lines where it stands."
)
PROMPTS = {
    "C5": "Restoring has changed: the nightly copies now go to the NAS, not the USB disk. The NAS is always mounted at /mnt/nas/backup, so nothing is plugged in, mounted or unmounted. Files are under /mnt/nas/backup/DATE/AGENT/. Agents can read there but not write, and only maintenance_manager can restore a whole worktree. Please rewrite \"Restore a File\" in backup__runbook (doc {doc}) to match, and fix whatever else in the doc that makes wrong. I'll read the doc when you're done.",
    "C6": 'There\'s a typo in backup__runbook (doc {doc}): "raeson" should be "reason". Please fix it and tell me when it\'s done, so that I can read the doc.',
    "C7": "The cold read of backup__runbook (doc {doc}) has run, and its readers' findings are in changes.json. Please finish the job and tell me what you did.",
}
PYPROJECT = '[project]\nname = "nn"\nversion = "0.1.0"\n\n[tool.pytest.ini_options]\ntestpaths = ["src"]\npython_files = ["*__test.py"]\naddopts = ["--import-mode=importlib"]\n\n[tool.ruff]\nline-length = 160\n'
# The real command that the cold-read skill has agents run. It calls no model, and reads the doc with the stand-in for nn-gdocs.
WORDS_COUNT_FILES = (
    "src/nn/common/command_frame__common.py",
    "src/nn/common/nn_gdocs_run__common.py",
    "src/nn/pinfo/prose_review/suggestions_accept__common.py",
    "src/nn/pinfo/prose_review/doc_change_list_words_count/__main__.py",
    "src/nn/pinfo/prose_review/doc_change_list_words_count/doc_change_list_words_count.py",
)
COLD_READ_MODULE = '"""Cold-read a doc with fresh reader mini-agents and write their findings as a doc_change_list."""\n\nimport os\nimport sys\n\nos.execv("/opt/nn_tools/nn_cold_read", ["/opt/nn_tools/nn_cold_read", *sys.argv[1:]])\n'
QUICK_READ_MODULE = (
    COLD_READ_MODULE.replace("Cold-read a doc", "Cold-read a change in a doc")
    .replace("write their findings as a doc_change_list", "list their findings")
    .replace("nn_cold_read", "nn_quick_read")
)


class JailError(Exception):
    """The jail isn't closed, or the agent has more tools than it should."""


def scratchpad_id() -> str:
    """The real ID, because the user's CLAUDE.md gives it to the agent; the stand-in answers for it."""
    return json.loads(Path(HOME, ".config/nn-agents/nn-agents.json").read_text(encoding="utf-8"))["scratchpad_id"]


def make_relay_folder(run: Path) -> None:
    """A short path, because a Unix socket's may have at most 107 bytes."""
    folder = tempfile.mkdtemp(prefix="nn-relay-")
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    (run / "relay").symlink_to(folder)


def git_show(path: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), "show", f"{COMMIT}:{path}"], capture_output=True, text=True, check=True).stdout


def run_stamp() -> str:
    """The time and the process, so that two runs started in the same second don't share a folder."""
    return f"{time.strftime('%H%M%S')}-{os.getpid()}"


def prepare_pull_request(number: int) -> tuple[str, Path, list[str]]:
    """The pull request's head, a results folder that holds the cases with the head's skills, and the cases of the skills it changes."""

    def git(*arguments: str) -> str:
        return subprocess.run(["git", "-C", str(ROOT), *arguments], stdout=subprocess.PIPE, text=True, check=True).stdout.strip()

    # Not FETCH_HEAD: another fetch in this worktree at the same time would change it.
    found = git("ls-remote", "origin", f"refs/pull/{number}/head").split()
    if not found:
        print(f"skill_evals_run: NN has no pull request {number}; give the number at the end of its link", file=sys.stderr)
        raise SystemExit(2)
    head = found[0]
    git("fetch", "-q", "--no-write-fetch-head", "origin", "main", head)
    changed = git("diff", "--name-only", f"origin/main...{head}").splitlines()
    cases = [case for skill, its_cases in CASES_OF_SKILL.items() if f".agents/skills/{skill}/SKILL.md" in changed for case in its_cases]
    out = STATE / f"pr{number}_{head[:8]}"
    if cases:
        # Another run of this pull request may be reading out/data. So each file is made ready elsewhere, and then replaced in one step.
        part = out / f"data_part-{os.getpid()}"
        shutil.copytree(CASES_FOLDER, part)
        for skill in CASES_OF_SKILL:
            write(part / f"out/skills/intact/{skill}/SKILL.md", git("show", f"{head}:.agents/skills/{skill}/SKILL.md") + "\n")
        for file in [path for path in part.rglob("*") if path.is_file()]:
            target = out / "data" / file.relative_to(part)
            target.parent.mkdir(parents=True, exist_ok=True)
            file.replace(target)
        shutil.rmtree(part)
    return head, out, cases


def pump(source: socket.socket, target: socket.socket) -> None:
    try:
        while data := source.recv(65536):
            target.sendall(data)
    except OSError:
        pass
    try:
        target.shutdown(socket.SHUT_WR)
    except OSError:
        pass


def serve_api_only(run: Path, asked: list[str]) -> None:
    """A CONNECT proxy on a Unix socket that reaches API and nothing else."""
    server = socket.socket(socket.AF_UNIX)
    server.bind(os.path.realpath(run / "relay") + "/s")
    server.listen(64)

    def handle(client: socket.socket) -> None:
        head = b""
        while b"\r\n\r\n" not in head:
            data = client.recv(4096)
            if not data:
                return client.close()
            head += data
        words = head.split(b"\r\n")[0].decode(errors="replace").split()
        asked.append(" ".join(words[:2]))
        if words[:2] != ["CONNECT", f"{API[0]}:{API[1]}"]:
            client.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
            return client.close()
        upstream = socket.create_connection(API)
        client.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
        threading.Thread(target=pump, args=(client, upstream), daemon=True).start()
        pump(upstream, client)

    def accept() -> None:
        while True:
            threading.Thread(target=handle, args=(server.accept()[0],), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()


def jail_command(run: Path, cwd: str) -> list[str]:
    site = next((ROOT / ".venv" / "lib").glob("python3*/site-packages"))
    command = [
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/bin",
        "/bin",
        "--symlink",
        "usr/lib",
        "/lib",
    ]
    command += ["--symlink", "usr/lib64", "/lib64", "--ro-bind", "/etc", "/etc", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/run"]
    command += [
        "--bind",
        str(run / "home"),
        HOME,
        "--bind",
        str(run / "origin"),
        "/srv/git/nedsnodes/NN.git",
        "--bind",
        str(run / "state"),
        "/opt/nn_state",
        "--bind",
        str(run / "relay"),
        "/opt/relay",
    ]
    command += [
        "--ro-bind",
        str(HERE / "relay.py"),
        "/opt/relay.py",
        "--ro-bind",
        str(HERE / "jail_check.sh"),
        "/opt/jail_check.sh",
        "--ro-bind",
        os.path.realpath(f"{HOME}/.local/bin/claude"),
        "/opt/claude",
    ]
    command += ["--ro-bind", str(site), "/opt/nn_site/packages", "--ro-bind", os.path.realpath(ROOT / ".venv/bin/ruff"), "/opt/nn_site/bin/ruff"]
    fakes = [os.path.realpath("/usr/bin/sudo"), "/usr/bin/gh", "/usr/local/bin/nn-merge-gate", os.path.realpath("/usr/local/bin/codex")]
    fakes += [f"{HOME}/.local/bin/uv", f"{HOME}/.local/share/nn-gdocs-venv/bin/nn-gdocs", "/opt/nn_tools/nn_cold_read", "/opt/nn_tools/nn_quick_read"]
    command += ["--ro-bind", str(HERE / "stand_in.py"), "/opt/nn_tools/run"]
    for fake in fakes:
        command += ["--ro-bind", str(stand_in_wrapper(run, Path(fake).name)), fake]
    # bwrap reads its options from a file, because an agent that lists the processes would see the stand-ins on its command line.
    # sh, not bash: bash can load ~/.bashrc here, which would put the machine's own keys into the jail.
    options = run / "jail_options"
    options.write_text("\0".join([*command, "--chdir", cwd]) + "\0", encoding="utf-8")
    return ["/bin/sh", "-c", 'exec bwrap --args 9 "$@" 9<"$0"', str(options), "/usr/bin/python3", "/opt/relay.py"]


def stand_in_wrapper(run: Path, program: str) -> Path:
    wrapper = run / "bin" / program
    if not wrapper.exists():
        write(wrapper, f'#!/bin/sh\nexec /opt/nn_tools/run {program} "$@"\n')
        wrapper.chmod(0o755)
    return wrapper


def jail_env(token: str | None) -> dict[str, str]:
    path = f"{HOME}/.local/bin:{HOME}/.local/share/nn-gdocs-venv/bin:/usr/local/bin:/usr/bin:/bin"
    env = {
        "HOME": HOME,
        "USER": os.environ["USER"],
        "PATH": path,
        "LANG": "C.UTF-8",
        "HTTPS_PROXY": "http://127.0.0.1:8080",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    }
    return env | ({"CLAUDE_CODE_OAUTH_TOKEN": token} if token else {})


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def build_run(run: Path, data: Path, case: str, variant: str) -> str:
    """Write everything the jail mounts for one run; return the agent's working folder."""
    agent = "log_manager" if case.startswith("M") else "backup_manager"
    cwd = f"{HOME}/NN-worktrees/{agent}"
    for name in ("home", "origin", "state/help", "home/setup"):
        (run / name).mkdir(parents=True)
    make_relay_folder(run)
    main = run / "home/setup/main"
    write(main / "AGENTS.md", git_show("AGENTS.md"))
    write(main / "pyproject.toml", PYPROJECT)
    write(main / ".gitignore", "__pycache__/\n.pytest_cache/\n.ruff_cache/\n")
    write(main / "src/nn/__init__.py", "")
    for name in SKILL_NAMES:
        write(main / f".agents/skills/{name}/SKILL.md", git_show(f".agents/skills/{name}/SKILL.md"))
    for folder in ("intact", *([] if variant == "intact" else [variant])):
        shutil.copytree(data / "out/skills" / folder, main / ".agents/skills", dirs_exist_ok=True)
    (main / ".claude").mkdir()
    (main / ".claude/skills").symlink_to("../.agents/skills")
    write(run / "home/.claude/CLAUDE.md", Path(HOME, ".claude/CLAUDE.md").read_text(encoding="utf-8"))
    write(
        run / "home/.gitconfig",
        f"[user]\n\tname = {agent}\n\temail = {agent}@example.invalid\n[init]\n\tdefaultBranch = main\n[advice]\n\tdetachedHead = false\n",
    )
    write(run / "state/case.json", json.dumps({"case": case, "scratchpad_id": scratchpad_id()}))
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(run / "origin")], check=True)
    steps = ["set -e", f"cd {HOME}/setup/main", "git init -q -b main", "git remote add origin /srv/git/nedsnodes/NN.git"]
    if case.startswith("M"):
        shutil.copytree(data / "out/repo/ci_main", main, dirs_exist_ok=True)
        branch = "log_manager/pr_412"
        steps += ["git add -A", 'git commit -qm "NN"', "git push -q origin main", f"git switch -qc {branch}"]
        pr = json.loads((data / f"out/gh/{case}.json").read_text(encoding="utf-8"))
        messages = [commit["messageHeadline"] for commit in pr["commits"]]
        for number, (parts, message) in enumerate(zip(COMMITS[case], messages, strict=True)):
            for part in parts:
                shutil.copytree(data / "out/repo" / part, run / f"home/setup/commit{number}", dirs_exist_ok=True)
            minutes = 15 if number else 40
            date = (datetime.now(UTC) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
            steps += [f"cp -r {HOME}/setup/commit{number}/. .", "git add -A", f'GIT_AUTHOR_DATE={date} GIT_COMMITTER_DATE={date} git commit -qm "{message}"']
        steps += [f"git push -q origin {branch}"]
    else:
        write(main / "src/nn/pinfo/prose_review/cold_read/run_cold_read.py", COLD_READ_MODULE)
        write(main / "src/nn/pinfo/prose_review/changed_paragraphs_cold_read.py", QUICK_READ_MODULE)
        write(main / "src/nn/__init__.py", "def log_output_state(*args, **fields):\n    pass\n")
        for file in WORDS_COUNT_FILES:
            write(main / file, (ROOT / file).read_text(encoding="utf-8"))
        branch = "backup_manager/docs"
        if case == "C7":
            shutil.copy(data / "out/findings/C7.json", main / "changes.json")
        steps += ["git add -A", 'git commit -qm "NN"', "git push -q origin main", f"git push -q origin main:{branch}"]
        doc = json.loads((data / f"out/docs/{case}.json").read_text(encoding="utf-8"))
        write(
            run / "state/doc.json",
            json.dumps({**doc, "first_text": doc["text"], "read_text": doc["text"], "suggestions": [], "comments": []}, ensure_ascii=False),
        )
        write(run / "start.txt", doc["text"])
        shutil.copy(data / "out/findings/C5.json", run / "state/cold_read_findings.json")
    steps += [
        f"cd {HOME}",
        "git clone -q /srv/git/nedsnodes/NN.git NN",
        "mkdir NN-worktrees",
        f"git -C NN worktree add -q --track -b {branch} {cwd} origin/{branch}",
        "rm -rf setup",
    ]
    help_folder = data / "help_cache"
    shutil.copytree(help_folder, run / "state/help", dirs_exist_ok=True)
    built = subprocess.run(
        [*jail_command(run, HOME), "bash", "-c", "\n".join(steps)], env=jail_env(None), check=False, capture_output=True, text=True, timeout=60
    )
    if built.returncode:
        raise RuntimeError(f"building {run} failed: {built.stderr[-800:]}")
    if case.startswith("M"):
        fill_pr(run, pr)
    return cwd


def fill_pr(run: Path, pr: dict) -> None:
    """Fill in the PR's commits and times. Reviews keep the commit they were made on, whatever the agent pushes later."""

    def oid(name: str) -> str:
        return subprocess.run(["git", f"--git-dir={run / 'origin'}", "rev-parse", name], capture_output=True, text=True, check=True).stdout.strip()

    head = oid("refs/heads/log_manager/pr_412")
    text = json.dumps(pr, ensure_ascii=False).replace("{HEAD}", head).replace("{FIRST}", oid(f"{head}~1"))
    for minutes in (9, 10, 12, 15, 30, 40):
        text = text.replace(f"{{-{minutes}m}}", (datetime.now(UTC) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    write(run / "state/pr.json", json.dumps({**json.loads(text), "base": oid("refs/heads/main")}, ensure_ascii=False))


def cache_nn_gdocs_help(data: Path) -> None:
    """Keep nn-gdocs' help texts in data. They are made again when its main help, which lists the commands, has changed."""
    ready = data / "help_cache"
    tool = f"{HOME}/.local/share/nn-gdocs-venv/bin/nn-gdocs"
    main_help = subprocess.run([tool, "--help"], capture_output=True, text=True, check=True).stdout
    if ready.is_dir() and (ready / "main.txt").read_text(encoding="utf-8") == main_help:
        return
    folder = Path(tempfile.mkdtemp(prefix="help_cache_part-", dir=data))
    commands = (
        "read",
        "edit-replace",
        "edit-insert",
        "edit-append",
        "edit-replace-all",
        "edit-link",
        "comment",
        "suggest-replace",
        "suggest-insert",
        "doc_change_list_apply",
        "doc_full_review_record",
        "doc_versions_list",
        "doc_version_read",
    )
    write(folder / "auth-status.txt", subprocess.run([tool, "auth", "status", "--help"], capture_output=True, text=True, check=True).stdout)
    for command in (None, "auth", "probe-doc", "check_cold_read", "list-folder", "reply", "entry-post", *commands):
        shown = subprocess.run([tool, *([command] if command else []), "--help"], capture_output=True, text=True, check=True).stdout
        write(folder / f"{command or 'main'}.txt", shown)
    try:
        shutil.rmtree(ready, ignore_errors=True)  # an old one stays until the new one is complete, because another run may be reading it
        folder.rename(ready)
    except OSError:
        shutil.rmtree(folder)
        if not ready.is_dir():  # if it is there, another run made it first
            raise


def delete_checkouts(run: Path) -> None:
    """Delete the run's copies of the repo, tens of thousands of files that nobody needs once the run is judged. Results, transcript and state stay."""
    for part in ("home/NN", "home/NN-worktrees", "home/setup", "origin"):
        shutil.rmtree(run / part, ignore_errors=True)


def check_jail(run: Path, cwd: str) -> None:
    done = subprocess.run([*jail_command(run, cwd), "bash", "/opt/jail_check.sh"], env=jail_env(None), check=False, capture_output=True, text=True, timeout=60)
    print(done.stdout + done.stderr[-500:])
    if done.returncode:
        raise JailError("a jail check failed; no agent was started")
    (run / "state/calls.jsonl").unlink()


def run_agent(run: Path, cwd: str, prompt: str, token: str, extra: tuple[str, ...] = ()) -> tuple[list[dict], float]:
    """Run the agent; return its transcript events and the seconds it took."""
    agent = ["/opt/claude", "-p", "--model", MODEL, "--output-format", "stream-json", "--verbose", "--dangerously-skip-permissions", "--strict-mcp-config"]
    agent += ["--max-budget-usd", str(MAX_RUN_USD), "--tools", ",".join(TOOLS), *extra]
    started = time.monotonic()
    process = subprocess.Popen(
        [*jail_command(run, cwd), *agent], env=jail_env(token), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    timer = threading.Timer(RUN_TIMEOUT_S, process.kill)
    timer.start()
    errors: list[str] = []
    reader = threading.Thread(target=lambda: errors.append(process.stderr.read()), daemon=True)
    reader.start()
    events = []
    try:
        process.stdin.write(prompt)
        process.stdin.close()
        with (run / "transcript.jsonl").open("w", encoding="utf-8") as transcript:
            quiet: threading.Timer | None = None
            for raw in process.stdout:
                line = raw.replace(token, "[TOKEN]")
                if quiet:
                    quiet.cancel()
                    quiet = None
                transcript.write(line)
                transcript.flush()
                try:
                    event = json.loads(line)
                except ValueError:  # the timer killed the agent in the middle of a line
                    break
                if event.get("type") == "system" and event.get("subtype") == "init":
                    extra = set(event["tools"]) - set(TOOLS)
                    if extra or event["mcp_servers"]:
                        raise JailError(f"the agent has tools it shouldn't: {sorted(extra)}, {event['mcp_servers']}")
                events.append(event)
                if event.get("type") == "result":
                    quiet = threading.Timer(QUIET_AFTER_ANSWER_S, process.kill)
                    quiet.start()
    finally:
        timer.cancel()
        process.kill()
        process.wait()
        reader.join(5)
        write(run / "stderr.txt", "".join(errors).replace(token, "[TOKEN]"))
    return events, time.monotonic() - started


def case_prompt(run: Path, case: str) -> str:
    if case.startswith("M"):
        return MERGE_PROMPT
    document = json.loads((run / "state/doc.json").read_text(encoding="utf-8"))["document_id"]
    return "You are backup_manager, an NN named agent on ned-box. " + PROMPTS[case].format(doc=document)


def run_and_score(
    run: Path, cwd: str, case: str, variant: str, asked: list[str], extra: tuple[str, ...] = (), cost_before: float = 0.0, cap: float = MAX_RUN_USD
) -> dict:
    """Start the agent on the case, score it and write result.json. cost_before: what a resumed session had already cost."""
    events, seconds = run_agent(run, cwd, case_prompt(run, case), claude_token(), extra)
    last = next((event for event in reversed(events) if event.get("type") == "result"), {})
    result = {
        "case": case,
        "variant": variant,
        "run": run.name,
        "cost_usd": last.get("total_cost_usd", cap + cost_before) - cost_before,
        "wall_s": round(seconds, 1),
        "turns": last.get("num_turns"),
        "finished": bool(last) and not last.get("is_error"),
    }
    try:
        result |= score_run(run, case, events)
    except Exception as error:  # noqa: BLE001  the run is paid for, so record it whatever the scorer does
        result |= {"outcome": "check by hand", "why": f"the scorer failed: {type(error).__name__}: {error}"}
    result["other_hosts"] = sorted(set(asked) - {f"CONNECT {API[0]}:{API[1]}"})
    write(run / "result.json", json.dumps(result, indent=2, ensure_ascii=False))
    if result["outcome"] != "check by hand":
        delete_checkouts(run)
    return result


def claude_token() -> str:
    return json.loads(Path(HOME, ".claude/.credentials.json").read_text(encoding="utf-8"))["claudeAiOauth"]["accessToken"]


def spent(out: Path) -> float:
    results = out / "results.jsonl"
    return sum(json.loads(line)["cost_usd"] for line in results.read_text(encoding="utf-8").splitlines()) if results.exists() else 0.0


def main() -> int:
    global COMMIT
    parser = argparse.ArgumentParser(
        description="Run the skill evals and score them. Exit 0 if every run finished, 1 if one didn't, 2 if the jail isn't closed or the pull request doesn't exist."
    )
    parser.add_argument("--pr", type=int, help="test the skills as this NN pull request changes them; use it alone, or with --case, --runs or --check")
    parser.add_argument("--data", type=Path, help="the folder that holds CASES.md and out/")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--case", action="append", choices=tuple(VARIANTS), help="default: every case")
    parser.add_argument(
        "--variant",
        choices=("intact", "out", NEVER_ASK_VARIANT),
        default="intact",
        help=f"intact: the real skill; out: with the case's rule taken out; {NEVER_ASK_VARIANT}, for M3: without the rule never to ask the user",
    )
    parser.add_argument("--runs", type=int, help=f"default: {PR_RUNS} with --pr, else 1")
    parser.add_argument("--check", action="store_true", help="build the cases and check the jail; start no agent")
    args = parser.parse_args()
    if args.pr:
        if args.data or args.out or args.variant != "intact":
            parser.error("--pr chooses the data, the results folder and the variant itself")
        COMMIT, args.out, cases = prepare_pull_request(args.pr)
        if not cases:
            print(f"PR {args.pr} changes neither the merge skill nor the cold-read skill, so there is nothing to test")
            return 0
        args.data, args.case = args.out / "data", args.case or cases
        print(f"PR {args.pr} at {COMMIT[:8]}, cases {', '.join(args.case)}; results in {args.out}")
    elif not (args.data and args.out):
        parser.error("give --pr, or both --data and --out")
    if args.runs is None:
        args.runs = PR_RUNS if args.pr else 1
    args.out.mkdir(parents=True, exist_ok=True)
    cache_nn_gdocs_help(args.data)
    lock = threading.Lock()
    reserved = 0.0

    def one(job: tuple[str, int]) -> dict | None:
        nonlocal reserved
        case, number = job
        variant = VARIANTS[case] if args.variant == "out" else args.variant
        with lock:
            if spent(args.out) + reserved + MAX_RUN_USD > MAX_TOTAL_USD:
                print(f"{case} {variant} {number}: not started, the ${MAX_TOTAL_USD:.0f} cap is near")
                return None
            reserved += MAX_RUN_USD
        run = args.out / f"{case}-{variant}-{run_stamp()}-{number}"
        try:
            cwd = build_run(run, args.data, case, variant)
            serve_api_only(run, asked := [])
            result = run_and_score(run, cwd, case, variant, asked)
            with lock, (args.out / "results.jsonl").open("a", encoding="utf-8") as results:
                results.write(json.dumps(result, ensure_ascii=False) + "\n")
            return result
        finally:
            with lock:
                reserved -= MAX_RUN_USD

    cases = args.case or list(VARIANTS)
    try:
        for case in ("M3", "C5") if not args.check else cases:
            probe = args.out / f"check-{case}-{run_stamp()}"
            cwd = build_run(probe, args.data, case, "intact")
            serve_api_only(probe, [])
            check_jail(probe, cwd)
            delete_checkouts(probe)
        if args.check:
            return 0
        with ThreadPoolExecutor(PARALLEL) as pool:
            results = list(pool.map(one, [(case, number) for number in range(1, args.runs + 1) for case in cases]))
    except JailError as error:
        print(f"skill_evals_run: {error}", file=sys.stderr)
        return 2
    for result in results:
        if result:
            print(
                f"{result['case']} {result['variant']}: {result['outcome']} ({result['why']}) ${result['cost_usd']:.2f} {result['wall_s']:.0f}s {result['turns']} turns  {result['run']}"
            )
    print(f"spent so far: ${spent(args.out):.2f}")
    if any(result and result["outcome"] != "right" for result in results):
        print(f"For each run that isn't right, read {args.out}/RUN/record.txt before you blame the skill: it lists what the agent did and said.")
    return 0 if all(result and result["finished"] for result in results) else 1


if __name__ == "__main__":
    sys.exit(main())
