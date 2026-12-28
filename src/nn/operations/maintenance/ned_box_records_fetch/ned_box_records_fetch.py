"""Keep a compressed copy of ned-box's durable records on the Mac, in ~/NN_records_from_ned-box.

launchd runs it on the Mac every night (nn-ned-box-records-fetch.plist). The Mac fetches, so ned-box needs no access to it.
ned-box packs the files, and the Mac only saves the .tar.zst packs. No pack is ever changed or deleted.

- Records that still change: each run saves, for each folder, one pack of the files that changed since the folder's last pack.
- Old logs, which don't change: each item of their folders becomes one pack, once.
"""

import json
import os
import shlex
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser

_TOOL_NAME = "ned_box_records_fetch"
NED_BOX = "ned-box"
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=30"]

# Folders are below ned-box's home folder. A name left out is a path below its folder; it may have wildcards.
CHANGING_FOLDERS: dict[str, tuple[str, ...]] = {
    ".claude/projects": (),
    ".codex/sessions": (),
    ".gemini/antigravity-cli/brain": (),
    ".gemini/antigravity-cli/conversations": (),
    # What each tool remembers between runs. The first two have entries of their own; the others hold experiments' bulky work files.
    ".local/state": ("NN_logs", "nn-agents", "nn-benchmark-systems", "nn-tests/skill_evals"),
    # Hard links to the sessions of .claude/projects, and of the Mac, which has its own.
    ".local/state/NN_logs": ("agent_systems/session_records",),
    # Temporary files, what the Mac sent, and sign-in files, which can be made again.
    ".local/state/nn-agents": ("claude_tmp", "mac-transcripts", "mac-codex-sessions", "mac-state", "github-app", "claude.json*"),
}
OLD_LOG_FOLDERS: dict[str, tuple[str, ...]] = {
    "nedsnodes-logs": (),
    "archive": ("claude-projects-2026-12-08",),  # .claude/projects has all of it
}
SIGN_IN_FILE = ".credentials.json"

PACK_TIME = "%Y-%m-%dT%H%M%SZ"
OVERLAP = timedelta(hours=1)  # the clocks of the two machines may differ
TAR = "tar --warning=no-file-ignored"  # a line for each socket would hide an error
COMPRESS = "nice zstd -q -T4 -3 --long=27"
COMMAND_TIMEOUT_S = 6 * 3600

Runner = Callable[..., subprocess.CompletedProcess]


def run_on_ned_box(script: str, run: Runner, stdout: Any = subprocess.PIPE) -> str:
    done = run([*SSH, NED_BOX, script], stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.PIPE, timeout=COMMAND_TIMEOUT_S)
    if done.returncode:
        raise OSError(f"exit {done.returncode}: {done.stderr.decode(errors='replace').strip()[-500:]}")
    return (done.stdout or b"").decode()


def save_pack(script: str, pack: Path, run: Runner) -> int:
    """Save what the script prints on ned-box as the pack, if it prints anything. Returns the pack's size."""
    pack.parent.mkdir(parents=True, exist_ok=True)
    unfinished = pack.parent / "unfinished"
    try:
        with unfinished.open("wb") as file:
            run_on_ned_box(script, run, stdout=file)
        size = unfinished.stat().st_size
        if size:
            unfinished.rename(pack)
        return size
    finally:
        unfinished.unlink(missing_ok=True)


def build_find_command(folder: str, target: Path) -> str:
    """Find the folder's files that changed since its last pack, or all if it has none."""
    packs = sorted(target.glob("*.tar.zst"))
    changed = ""
    if packs:
        since = datetime.strptime(packs[-1].name.removesuffix(".tar.zst"), PACK_TIME).replace(tzinfo=UTC) - OVERLAP
        changed = f" -newerct @{int(since.timestamp())}"
    left_out = " -o ".join(f"-path {shlex.quote(f'./{name}')}" for name in CHANGING_FOLDERS[folder])
    prune = f"\\( {left_out} \\) -prune -o " if left_out else ""
    # Agents work there all night, so files may vanish while find runs.
    return f"cd {folder} && find . -ignore_readdir_race {prune}-type f -not -name {SIGN_IN_FILE}{changed}"


def save_changed_files(folder: str, target: Path, run: Runner, now: datetime) -> int:
    script = (
        f'set -o pipefail; list=$(mktemp) && trap \'rm -f "$list"\' EXIT && {build_find_command(folder, target)} -print0 > "$list" || exit 1; '
        # A file may vanish before tar reads it, so tar ignores what it can't read. A file that is there but can't be read
        # must stop the pack, because the next packs would leave it out too.
        'unreadable=$(find -files0-from "$list" -not -readable -print 2>/dev/null); '
        'if [ -n "$unreadable" ]; then echo "no permission to read $unreadable" >&2; exit 1; fi; '
        # If a file grows while tar reads it, tar exits 1, and the next pack has the rest.
        f'if [ -s "$list" ]; then {{ nice {TAR} --ignore-failed-read --null -T "$list" -cf - || [ $? -eq 1 ]; }} | {COMPRESS}; fi'
    )
    return save_pack(script, target / f"{now.astimezone(UTC).strftime(PACK_TIME)}.tar.zst", run)


def find_new_old_logs(folder: str, target: Path, run: Runner) -> list[str]:
    """The items of a folder of old logs that have no pack yet."""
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
            planned.append(f"save a pack of {count} files of {folder}")
        return 0

    def handle_old_logs(folder: str) -> int:
        items = find_new_old_logs(folder, target / folder, run)
        if not apply:
            planned.extend(f"save a pack of {folder}/{item}" for item in items)
            return 0
        for item in items:
            script = f"set -o pipefail; cd {folder} && nice {TAR} -cf - --exclude={SIGN_IN_FILE} -- {shlex.quote(item)} | {COMPRESS}"
            attempt(folder, f"{folder}/{item}", lambda script=script, item=item: save_pack(script, target / folder / f"{item}.tar.zst", run))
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
            f"Save what is new in {NED_BOX}'s durable records in the Mac's ~/NN_records_from_ned-box, as .tar.zst packs. "
            "Without --apply, only list what is new. Exit 0 if everything new was saved, 2 if not."
        ),
    )
    parser.add_argument("--apply", action="store_true", help="save the packs")
    args = parser.parse_args(argv)
    os.umask(0o077)  # the records are private
    try:
        if platform() != "darwin":
            raise RuntimeError("this runs only on the Mac, which keeps the copy. Nothing was done")
        result = run_ned_box_records_fetch(home or Path.home(), run, now(), args.apply)
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    if result["output_state"] == "error":
        sys.stderr.write(f"{_TOOL_NAME}: {' '.join('; '.join(result['reasons']).split())}\n")
    print(json.dumps(result, indent=None if args.apply else 2, ensure_ascii=False))
    return 2 if result["output_state"] == "error" else 0


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.{_TOOL_NAME}\n")
    sys.exit(2)
