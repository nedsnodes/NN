"""Keep a compressed copy of ned-box's durable records on the Mac, in ~/NN_records_from_ned-box.

launchd runs it on the Mac every night (nn-ned-box-records-fetch.plist). The Mac fetches, so ned-box needs no access to it.
ned-box compresses the files, and the Mac only saves the .tar.zst archives. No compressed archive is ever changed or deleted.

- Records that still change: each run saves, for each folder, one compressed archive of the files that changed since the folder's last compressed archive.
- Old logs, which don't change: each item of their folders becomes one compressed archive, once.
"""

import os
import shlex
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.file_lock__common import refuse_second_writer

_TOOL_NAME = "ned_box_records_fetch"
NED_BOX = "ned-box"
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=30"]

# Folders are below ned-box's home folder. A name left out is a path below its folder; it may have wildcards.
CHANGING_FOLDERS: dict[str, tuple[str, ...]] = {
    ".claude/projects": (),
    ".codex/sessions": (),
    ".gemini/antigravity-cli/brain": (),
    ".gemini/antigravity-cli/conversations": (),
    # What each tool remembers between runs, and experiments. The two names left out have entries of their own.
    ".local/state": ("NN_logs", "nn-agents"),
    # Hard links to the sessions of .claude/projects, and of the Mac, which has its own.
    ".local/state/NN_logs": ("agent_systems/session_records",),
    # Temporary files, what the Mac sent, and sign-in files, which can be made again.
    ".local/state/nn-agents": ("claude_tmp", "agent_temp_files_kept", "mac-transcripts", "mac-codex-sessions", "mac-state", "github-app", "claude.json*"),
    # NN's pages, each folder a Git repository. The Mac also fetches them every minute (mac_files_push), but only this copy goes on to the cloud.
    "NN-pages": (),
    "NN-closed-pages": (),
}
OLD_LOG_FOLDERS: dict[str, tuple[str, ...]] = {
    "nedsnodes-logs": (),
    "archive": ("claude-projects-2026-12-08",),  # .claude/projects has all of it
}
SIGN_IN_FILE = ".credentials.json"

COMPRESSED_ARCHIVE_TIME = "%Y-%m-%dT%H%M%SZ"
OVERLAP = timedelta(hours=1)  # the clocks of the two machines may differ
TAR = "tar --warning=no-file-ignored"  # a line for each socket would hide an error
COMPRESS = "nice zstd -q -T4 -3 --long=27 | tee >(wc -c >&2)"  # the size, to compare with what arrived
COMMAND_TIMEOUT_S = 6 * 3600

Runner = Callable[..., subprocess.CompletedProcess]


def run_script_on_ned_box(script: str, run: Runner, stdout: Any) -> subprocess.CompletedProcess:
    done = run([*SSH, NED_BOX, script], stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.PIPE, timeout=COMMAND_TIMEOUT_S)
    if done.returncode:
        raise OSError(f"exit {done.returncode}: {done.stderr.decode(errors='replace').strip()[-500:]}")
    return done


def run_on_ned_box(script: str, run: Runner) -> str:
    return run_script_on_ned_box(script, run, subprocess.PIPE).stdout.decode()


def save_compressed_archive(script: str, compressed_archive: Path, run: Runner) -> int:
    """Save what the script prints on ned-box as the compressed archive, if it prints anything. Returns the compressed archive's size.

    The script ends with COMPRESS or prints nothing. ssh doesn't fail when the Mac's disk is full, so the size that ned-box sent is compared."""
    compressed_archive.parent.mkdir(parents=True, exist_ok=True)
    if compressed_archive.exists():
        raise FileExistsError(f"another run that started in the same second has saved {compressed_archive.name}")
    unfinished = compressed_archive.parent / "unfinished"
    try:
        with unfinished.open("wb") as file:
            done = run_script_on_ned_box(script, run, stdout=file)
        size = unfinished.stat().st_size
        counts = [int(line) for line in done.stderr.splitlines() if line.strip().isdigit()]
        sent = counts[-1] if counts else 0
        if size != sent:
            raise OSError(f"only {size} of {sent} bytes were saved, perhaps because the Mac's disk is full")
        if size:
            unfinished.rename(compressed_archive)
        return size
    finally:
        unfinished.unlink(missing_ok=True)


def build_find_command(folder: str, target: Path) -> str:
    """Find the folder's files that changed since its last compressed archive, or all if it has none."""
    compressed_archives = sorted(target.glob("*.tar.zst"))
    since = 0  # with a time to compare, find looks at each file, so a folder that it may list but not enter is an error
    if compressed_archives:
        newest = datetime.strptime(compressed_archives[-1].name.removesuffix(".tar.zst"), COMPRESSED_ARCHIVE_TIME).replace(tzinfo=UTC)
        since = int((newest - OVERLAP).timestamp())
    # An overlay mount leaves an empty folder without any permission behind, which find can't list.
    left_out = " -o ".join(["-type d -perm 0", *(f"-path {shlex.quote(f'./{name}')}" for name in CHANGING_FOLDERS[folder])])
    # Agents work there all night, so files may vanish while find runs.
    return f"cd {folder} && find . -ignore_readdir_race \\( {left_out} \\) -prune -o -type f -not -name {SIGN_IN_FILE} -newerct @{since}"


def save_changed_files(folder: str, target: Path, run: Runner, now: datetime) -> int:
    script = (
        f'set -o pipefail; list=$(mktemp) && trap \'rm -f "$list"\' EXIT && {build_find_command(folder, target)} -print0 > "$list" || exit 1; '
        # A file may vanish before tar reads it, so tar ignores what it can't read. A file that is there but can't be read
        # must stop the compressed archive, because the next compressed archives would leave it out too.
        'unreadable=$(find -files0-from "$list" -not -readable -print 2>/dev/null); '
        'if [ -n "$unreadable" ]; then echo "no permission to read $unreadable" >&2; exit 1; fi; '
        # If a file grows while tar reads it, tar exits 1, and the next compressed archive has the rest.
        f'if [ -s "$list" ]; then {{ nice {TAR} --ignore-failed-read --null -T "$list" -cf - || [ $? -eq 1 ]; }} | {COMPRESS}; fi'
    )
    return save_compressed_archive(script, target / f"{now.astimezone(UTC).strftime(COMPRESSED_ARCHIVE_TIME)}.tar.zst", run)


def find_new_old_logs(folder: str, target: Path, run: Runner) -> list[str]:
    """The items of a folder of old logs that have no compressed archive yet."""
    items = run_on_ned_box(f"cd {folder} && find . -mindepth 1 -maxdepth 1 -print0", run).split("\0")
    names = sorted(item.removeprefix("./") for item in items if item)
    return [name for name in names if name not in OLD_LOG_FOLDERS[folder] and not (target / f"{name}.tar.zst").exists()]


def run_ned_box_records_fetch(home: Path, run: Runner, now: datetime, apply: bool) -> dict[str, Any]:
    target = home / "NN_records_from_ned-box"
    result: dict[str, Any] = {"output_state": "fetched", "dry_run": not apply, "time": now.isoformat(timespec="seconds")}
    saved: Counter[str] = Counter()
    planned: list[str] = []
    reasons: list[str] = []

    def attempt(folder: str, what: str, save: Callable[[], int]) -> None:
        try:
            size = save()  # not in the next line: save may itself add to the folder's total
            saved[folder] += size
        except (OSError, subprocess.TimeoutExpired) as error:  # the rest doesn't depend on it
            reasons.append(f"couldn't {'save' if apply else 'list'} {NED_BOX}:{what} ({type(error).__name__}: {error}); the next run tries again")

    def list_changed_files(folder: str) -> int:
        count = int(run_on_ned_box(f"set -o pipefail; {build_find_command(folder, target / folder)} -printf x | wc -c", run))
        if count:
            planned.append(f"save a compressed archive of {count} files of {folder}")
        return 0

    def handle_old_logs(folder: str) -> int:
        items = find_new_old_logs(folder, target / folder, run)
        if not apply:
            planned.extend(f"save a compressed archive of {folder}/{item}" for item in items)
            return 0
        for item in items:
            script = f"set -o pipefail; cd {folder} && nice {TAR} -cf - --exclude={SIGN_IN_FILE} -- {shlex.quote(item)} | {COMPRESS}"
            attempt(folder, f"{folder}/{item}", lambda script=script, item=item: save_compressed_archive(script, target / folder / f"{item}.tar.zst", run))
        return 0

    for folder in CHANGING_FOLDERS:
        attempt(folder, folder, lambda folder=folder: save_changed_files(folder, target / folder, run, now) if apply else list_changed_files(folder))
    for folder in OLD_LOG_FOLDERS:
        attempt(folder, folder, lambda folder=folder: handle_old_logs(folder))
    if apply:
        result |= {"changed": any(saved.values()), "saved_mb": {folder: round(size / 1e6, 1) for folder, size in saved.items()}}
    else:
        result |= {"changed": bool(planned), "planned_actions": planned}
    if reasons:
        result |= {"output_state": "error", "reasons": reasons}
    return result


def run_ned_box_records_fetch_cli(
    argv: list[str] | None = None,
    home: Path | None = None,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    platform: Callable[[], str] = lambda: sys.platform,
) -> int:
    parser = ToolArgumentParser(
        tool_name=_TOOL_NAME,
        prog=f"uv run python -m nn.operations.maintenance.{_TOOL_NAME}",
        description=(
            f"Save what is new in {NED_BOX}'s durable records in the Mac's ~/NN_records_from_ned-box, as .tar.zst compressed archives. "
            "Without --apply, only list what is new. Exit 0 if everything new was saved, 2 if not."
        ),
    )
    parser.add_argument("--apply", action="store_true", help="save the compressed archives")
    args = parser.parse_args(argv)
    os.umask(0o077)  # the records are private
    try:
        if platform() != "darwin":
            raise RuntimeError("this runs only on the Mac, which keeps the copy. Nothing was done")
        home = home or Path.home()
        target = home / "NN_records_from_ned-box"
        if args.apply:
            target.mkdir(parents=True, exist_ok=True)
        with refuse_second_writer(target) if args.apply else nullcontext():
            result = run_ned_box_records_fetch(home, run, now(), args.apply)
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    return print_tool_output(_TOOL_NAME, result, {"fetched": 0}, one_line=args.apply)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.{_TOOL_NAME}\n")
    sys.exit(2)
