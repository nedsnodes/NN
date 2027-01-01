"""Run one combined test as the Unix user nn-merge-test: the half of the combined test that touches the PR's code.

pull_request_combined_test passes this file's text to python3 -I -c, because nn-merge-test can't read the merge gate's
checkout. So it is stdlib only, imports nothing from NN, and runs on the machine's own python3.

Input: one JSON argument (limit_s, sync and commands as [folder, command] pairs, and memory_folder, where the run's folder
goes, or null for nn-merge-test's home, and private_folders, which the commands may not see), and a tar of the combined files on
stdin. Each command runs in its own bwrap jail with an empty home, no other account's files and its own process list,
so nothing outlives it. The PR's code can't change the verdict: this process, outside the jail, reads the exit codes.

Output: one JSON object on stdout. state is "ran" (results has each command's returncode, failed tests and the end of
its output) or "not_run" (reason says why). Exit 0 either way; anything else means that it couldn't report.
"""

import json
import os
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from types import FrameType

OUTPUT_TAIL_CHARACTERS = 3000
# Running the merge again helps only when a download failed.
SYNC_FAILURE_ADVICE = (
    "Unless this is a failed download (failed to fetch, connection or DNS error), merge the base branch into the PR's branch and fix that there"
)
TIME_OUT_ADVICE = "Tell test_systems_manager too, because ned-box may be running too many tests at once"
FAILED_TESTS_LISTED = 20
# Where other accounts keep files, temporary ones and mounted disks included.
HIDDEN_FOLDERS = ("/home", "/tmp", "/var/tmp", "/run", "/mnt", "/media")
RESOLVER_FOLDER = Path("/run/systemd/resolve")
# nn-merge-test's own uv, which merge_gate_install puts there.
UV_PATH = Path.home() / ".local" / "bin" / "uv"


def end_on_sigterm(_signal_number: int, _frame: FrameType | None) -> None:
    """By default SIGTERM ends Python at once, which would leave the run's folder behind."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    sys.exit(2)


def build_jail_command(run_folder: Path, folder: str, command: str, private_folders: list[str]) -> list[str]:
    jail = ["bwrap", "--ro-bind", "/", "/"]
    for hidden in (*private_folders, *HIDDEN_FOLDERS):
        if os.path.isdir(hidden):
            jail += ["--tmpfs", hidden]
    if RESOLVER_FOLDER.is_dir():
        jail += ["--ro-bind", str(RESOLVER_FOLDER), str(RESOLVER_FOLDER)]
    jail += ["--dev", "/dev", "--proc", "/proc", "--ro-bind", str(UV_PATH), "/tmp/bin/uv"]
    # Only these two can be written. The logs stay outside: the PR's code could turn one into a link to another file.
    for writable in (run_folder / "tree", run_folder / "home"):
        jail += ["--bind", str(writable), str(writable)]
    jail += ["--clearenv", "--setenv", "PATH", "/tmp/bin:/usr/local/bin:/usr/bin:/bin", "--setenv", "HOME", str(run_folder / "home")]
    jail += ["--setenv", "LANG", "C.UTF-8", "--chdir", str(run_folder / "tree" / folder)]
    # With its own process list and --die-with-parent, killing bwrap ends everything the command started.
    return [*jail, "--unshare-pid", "--die-with-parent", "--new-session", "bash", "-c", command]


def run_commands(run_folder: Path, commands: list[list[str]], private_folders: list[str], deadline: float) -> list[dict]:
    """Run the commands at the same time; a command still running at the deadline is killed, with returncode None."""
    started = []
    try:
        for number, (folder, command) in enumerate(commands):
            log = run_folder / "logs" / f"command-{number}.log"
            with log.open("wb") as output:
                process = subprocess.Popen(
                    build_jail_command(run_folder, folder, command, private_folders), stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT
                )
            started.append((folder, command, log, process))
        results = []
        for folder, command, log, process in started:
            try:
                returncode = process.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                returncode = None
            text = log.read_text(encoding="utf-8", errors="replace")
            failed = re.findall(r"^(?:FAILED|ERROR) (\S+\.py.*?)(?: - .*)?$", text, flags=re.MULTILINE)[:FAILED_TESTS_LISTED]
            name = f"{command} (in {folder})" if folder else command
            results.append({"command": name, "returncode": returncode, "failed_tests": failed, "output_tail": text[-OUTPUT_TAIL_CHARACTERS:]})
    finally:
        # After a stop, some still run. They must end before the folder that they write to is deleted.
        for *_rest, process in started:
            process.kill()
            process.wait()
    return results


def run_combined_test(spec: dict, run_folder: Path) -> dict:
    deadline = time.monotonic() + spec["limit_s"]
    (run_folder / "home").mkdir()
    (run_folder / "logs").mkdir()
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
        archive.extractall(run_folder / "tree", filter="data")
    for sync in run_commands(run_folder, spec["sync"], spec["private_folders"], deadline):
        if sync["returncode"] != 0:
            ended = "ran out of time" if sync["returncode"] is None else f"exited {sync['returncode']}"
            advice = "" if sync["returncode"] is None else f". {SYNC_FAILURE_ADVICE}"
            return {"state": "not_run", "reason": f"{sync['command']} {ended}: {sync['output_tail'].strip()}{advice}"}
    results = run_commands(run_folder, spec["commands"], spec["private_folders"], deadline)
    late = [result["command"] for result in results if result["returncode"] is None]
    if late and all(result["returncode"] in (0, None) for result in results):
        return {"state": "not_run", "reason": f"time ran out while these were running: {', '.join(late)}. {TIME_OUT_ADVICE}"}
    return {"state": "ran", "results": results}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.stderr.write("pull_request_combined_test_run: Run the merge tool instead: uv run python -m nn.design_to_main.merge.pull_request_merge\n")
        sys.exit(2)
    signal.signal(signal.SIGTERM, end_on_sigterm)
    spec = json.loads(sys.argv[1])
    with tempfile.TemporaryDirectory(prefix="run-", dir=spec["memory_folder"] or Path.home(), ignore_cleanup_errors=True) as folder:
        try:
            report = run_combined_test(spec, Path(folder))
        except (OSError, tarfile.TarError) as exc:
            report = {"state": "not_run", "reason": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(report))
