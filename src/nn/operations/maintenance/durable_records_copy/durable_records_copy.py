"""Copy the durable records of ned-box and the Mac to the Mac's external drive.

launchd runs it on the Mac every night and whenever a drive is connected (nn-durable-records-copy.plist). The Mac fetches,
so ned-box needs no access to the Mac. It only adds and updates: nothing on the drive is ever deleted.

- Records that still change are copied as plain files with rsync.
- ned-box's old logs are millions of small files, which an external drive writes slowly. So ned-box packs each item of
  their folders into one .tar.zst file, which is copied once and never again.
"""

import argparse
import json
import os
import shlex
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

_TOOL_NAME = "durable_records_copy"
NED_BOX = "ned-box"
SSH = "ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=30"

# Paths are below the home folder, and keep their names on the drive, below from_ned-box or from_mac.
NED_BOX_FOLDERS = (
    ".claude/projects",
    ".codex/sessions",
    ".gemini/antigravity-cli/brain",
    ".gemini/antigravity-cli/conversations",
    ".local/state/NN_logs",
    ".local/state/nn-agents",
)
MAC_FOLDERS = (".claude/projects", ".codex/sessions", "claude-transcripts-backup-2026-09-05", "old-logs-kept-2026-12-26")
PACKED_NED_BOX_FOLDERS = ("nedsnodes-logs", "archive")
# Temporary files, what the Mac sent to ned-box, and sign-in files, which can be made again. A leading / means the top of a folder.
LEFT_OUT = ("/claude_tmp", "/mac-transcripts", "/mac-codex-sessions", "/mac-state", "/github-app", "/claude.json*", ".credentials.json")

COMPLETE_FILE = "last_complete_copy.txt"
PAUSE = timedelta(hours=20)  # connecting any drive starts a run, and one a day is enough
COMMAND_TIMEOUT_S = 12 * 3600  # the first copy may take hours

Runner = Callable[..., subprocess.CompletedProcess]


def build_rsync_command(source: str, target: Path) -> list[str]:
    return ["rsync", "-rlt", *(f"--exclude={name}" for name in LEFT_OUT), "-e", f"{SSH} -C", f"{source}/", f"{target}/"]


def call(command: list[str], run: Runner, **options: Any) -> str:
    done = run(command, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=COMMAND_TIMEOUT_S, **options)
    if done.returncode:
        raise OSError(f"exit {done.returncode}: {done.stderr.decode(errors='replace').strip()[-500:]}")
    return (done.stdout or b"").decode()


def copy_folder(source: str, target: Path, run: Runner) -> None:
    target.mkdir(parents=True, exist_ok=True)
    call(build_rsync_command(source, target), run)


def copy_packed_items(folder: str, target: Path, run: Runner) -> int:
    """Copy each item of ned-box's folder that the drive doesn't have yet, as one packed file. Returns how many."""
    listing = call([*SSH.split(), NED_BOX, f"cd {folder} && find . -mindepth 1 -maxdepth 1 -print0"], run, stdout=subprocess.PIPE)
    target.mkdir(parents=True, exist_ok=True)
    copied = 0
    for item in sorted(name.removeprefix("./") for name in listing.split("\0") if name):
        packed = target / f"{item}.tar.zst"
        if packed.exists():
            continue
        pack = f"set -o pipefail; cd {folder} && nice tar -cf - --exclude=.credentials.json -- {shlex.quote(item)} | nice zstd -q -T4 -3 --long=27"
        unfinished = target / "unfinished.tar.zst"
        with unfinished.open("wb") as file:
            call([*SSH.split(), NED_BOX, pack], run, stdout=file)
        unfinished.rename(packed)
        copied += 1
    return copied


def run_durable_records_copy(drive_folder: Path, home: Path, run: Runner, now: datetime, apply: bool) -> dict[str, Any]:
    result: dict[str, Any] = {"output_state": "copied", "dry_run": not apply, "changed": False, "time": now.isoformat(timespec="seconds")}
    if not drive_folder.is_dir():  # never made here: without the drive, that would fill the Mac's own disk
        return result | {"output_state": "drive_absent"}
    complete = drive_folder / COMPLETE_FILE
    if complete.exists() and now - datetime.fromisoformat(complete.read_text().strip()) < PAUSE:
        return result | {"output_state": "recently_copied"}

    from_ned_box, from_mac = drive_folder / "from_ned-box", drive_folder / "from_mac"
    steps: list[tuple[str, Callable[[], Any]]] = []
    for name in NED_BOX_FOLDERS:
        steps.append((f"{NED_BOX}:{name}", lambda name=name: copy_folder(f"{NED_BOX}:{name}", from_ned_box / name, run)))
    for name in MAC_FOLDERS:
        steps.append((f"the Mac's {name}", lambda name=name: copy_folder(str(home / name), from_mac / name, run)))
    for name in PACKED_NED_BOX_FOLDERS:
        steps.append((f"{NED_BOX}:{name}, packed", lambda name=name: copy_packed_items(name, from_ned_box / name, run)))
    result["changed"] = True
    if not apply:
        return result | {"planned_actions": [f"copy {what} to {drive_folder}" for what, _ in steps]}

    reasons = []
    for what, step in steps:
        try:
            step()
        except (OSError, subprocess.TimeoutExpired) as error:
            reasons.append(f"couldn't copy all of {what} ({type(error).__name__}: {error}); the next run goes on from there")
    if reasons:
        return result | {"output_state": "error", "reasons": reasons}
    complete.write_text(f"{now.isoformat(timespec='seconds')}\n")
    return result


def run_durable_records_copy_cli(
    argv: list[str] | None = None,
    home: Path | None = None,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    platform: Callable[[], str] = lambda: sys.platform,
) -> int:
    parser = argparse.ArgumentParser(
        prog=f"uv run python -m nn.operations.maintenance.{_TOOL_NAME}",
        description=(
            f"Copy the durable records of {NED_BOX} and the Mac to a folder on the Mac's external drive. It deletes nothing there. "
            "Without --apply, only list what would be copied. Exit 0 if everything was copied, now or in the last "
            f"{PAUSE.seconds // 3600} hours, 1 if the drive isn't connected, 2 if something couldn't be copied."
        ),
        allow_abbrev=False,
    )
    parser.add_argument("drive_folder", type=Path, help="the folder on the drive. It must exist, because its absence means that the drive isn't connected")
    parser.add_argument("--apply", action="store_true", help="copy the records")
    args = parser.parse_args(argv)
    os.umask(0o077)  # the records are private
    try:
        if platform() != "darwin":
            raise RuntimeError("this runs only on the Mac, which the drive is connected to. Nothing was done")
        result = run_durable_records_copy(args.drive_folder, home or Path.home(), run, now(), args.apply)
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    if result["output_state"] == "error":
        sys.stderr.write(f"{_TOOL_NAME}: {' '.join('; '.join(result['reasons']).split())}\n")
    print(json.dumps(result, indent=None if args.apply else 2, ensure_ascii=False))
    return {"error": 2, "drive_absent": 1}.get(result["output_state"], 0)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.{_TOOL_NAME}\n")
    sys.exit(2)
