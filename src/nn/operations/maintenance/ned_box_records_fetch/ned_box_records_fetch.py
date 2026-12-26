"""Keep a compressed copy of ned-box's durable records on the Mac, in ~/NN_records_from_ned-box.

launchd runs it on the Mac every night (nn-ned-box-records-fetch.plist). The Mac fetches, so ned-box needs no access to it.
ned-box packs the files, and the Mac only saves the .tar.zst packs. No pack is ever changed or deleted.

- Records that still change: each run saves, for each folder, one pack of the files that changed since the folder's last pack.
- Old logs, which don't change: each item of their folders becomes one pack, once.
"""

import argparse
import json
import os
import shlex
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

_TOOL_NAME = "ned_box_records_fetch"
NED_BOX = "ned-box"
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=30"]

# Folders are below ned-box's home folder. A name left out is a path below its folder; it may have wildcards.
CHANGING_FOLDERS: dict[str, tuple[str, ...]] = {
    ".claude/projects": (),
    ".codex/sessions": (),
    ".gemini/antigravity-cli/brain": (),
    ".gemini/antigravity-cli/conversations": (),
    ".local/state/NN_logs": (),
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
    with unfinished.open("wb") as file:
        run_on_ned_box(script, run, stdout=file)
    size = unfinished.stat().st_size
    if size:
        unfinished.rename(pack)
    else:
        unfinished.unlink()
    return size


def build_changed_files_script(folder: str, left_out: tuple[str, ...], since: datetime | None) -> str:
    """Pack the folder's files that changed since then. tar exits 1 if a file grows while it is read; the next pack has the rest."""
    skipped = "".join(f" -not -path {shlex.quote(f'./{name}')} -not -path {shlex.quote(f'./{name}/*')}" for name in left_out)
    changed = f" -newerct @{int(since.timestamp())}" if since else ""
    return (
        f"set -o pipefail; cd {folder} && list=$(mktemp) && trap 'rm -f \"$list\"' EXIT && "
        f'find . -type f -not -name {SIGN_IN_FILE}{skipped}{changed} -print0 > "$list" && '
        f'if [ -s "$list" ]; then {{ nice {TAR} --null -T "$list" -cf - || [ $? -eq 1 ]; }} | {COMPRESS}; fi'
    )


def save_changed_files(folder: str, target: Path, run: Runner, now: datetime) -> int:
    packs = sorted(target.glob("*.tar.zst"))
    since = datetime.strptime(packs[-1].name.removesuffix(".tar.zst"), PACK_TIME).replace(tzinfo=UTC) - OVERLAP if packs else None
    script = build_changed_files_script(folder, CHANGING_FOLDERS[folder], since)
    return save_pack(script, target / f"{now.astimezone(UTC).strftime(PACK_TIME)}.tar.zst", run)


def save_old_logs(folder: str, target: Path, run: Runner) -> int:
    items = run_on_ned_box(f"cd {folder} && find . -mindepth 1 -maxdepth 1 -print0", run).split("\0")
    size = 0
    failures = []
    for item in sorted(name.removeprefix("./") for name in items if name):
        pack = target / f"{item}.tar.zst"
        if item not in OLD_LOG_FOLDERS[folder] and not pack.exists():
            script = f"set -o pipefail; cd {folder} && nice {TAR} -cf - --exclude={SIGN_IN_FILE} -- {shlex.quote(item)} | {COMPRESS}"
            try:
                size += save_pack(script, pack, run)
            except (OSError, subprocess.TimeoutExpired) as error:  # the other items don't depend on it
                failures.append(f"{item}: {error}")
    if failures:
        raise OSError("; ".join(failures))
    return size


def run_ned_box_records_fetch(home: Path, run: Runner, now: datetime, apply: bool) -> dict[str, Any]:
    target = home / "NN_records_from_ned-box"
    result: dict[str, Any] = {"output_state": "fetched", "dry_run": not apply, "changed": True, "time": now.isoformat(timespec="seconds")}
    if not apply:
        return result | {
            "planned_actions": [f"pack what is new in {NED_BOX}:{folder} into {target / folder}" for folder in (*CHANGING_FOLDERS, *OLD_LOG_FOLDERS)]
        }
    saved: dict[str, int] = {}
    reasons = []
    for folder in (*CHANGING_FOLDERS, *OLD_LOG_FOLDERS):
        try:
            if folder in CHANGING_FOLDERS:
                saved[folder] = save_changed_files(folder, target / folder, run, now)
            else:
                saved[folder] = save_old_logs(folder, target / folder, run)
        except (OSError, subprocess.TimeoutExpired) as error:
            reasons.append(f"couldn't fetch all of {NED_BOX}:{folder} ({type(error).__name__}: {error}); the next run tries again")
    result |= {"changed": any(saved.values()), "saved_mb": {folder: round(size / 1e6, 1) for folder, size in saved.items()}}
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
    parser = argparse.ArgumentParser(
        prog=f"uv run python -m nn.operations.maintenance.{_TOOL_NAME}",
        description=(
            f"Save what is new in {NED_BOX}'s durable records in the Mac's ~/NN_records_from_ned-box, as .tar.zst packs. "
            "Without --apply, only list the folders. Exit 0 if everything new was saved, 2 if not."
        ),
        allow_abbrev=False,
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
