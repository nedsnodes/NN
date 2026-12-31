"""Keep an encrypted copy, at Backblaze B2, of the compressed archives of ned-box's records on the Mac. records_cloud_copy__HLD has the design."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.file_lock__common import hold_lock
from nn.operations.maintenance.records_cloud_copy.backblaze__common import COMMAND, CommandFailed, RecordsFiles, Runner
from nn.operations.maintenance.records_cloud_copy.cloud_copy_upload import CloudCopyUpload
from nn.operations.maintenance.records_cloud_copy.cloud_copy_user_commands import (
    UserTerminal,
    encryption_key_make,
    restore_all,
    restore_test,
    storage_set_up,
)

_TOOL_NAME = "records_cloud_copy"
PUBLIC_KEY_FILE = Path(__file__).with_name("records_cloud_copy_public_key.txt")
EXIT_CODES = {
    "uploaded": 0,
    "set_up": 0,
    "saved": 0,
    "restored": 0,
    "all_restored": 0,
    "differences": 1,
    "unsafe": 1,
    "exists": 1,
    "not_saved": 1,
    "different": 1,
}
LAST_WORDS = {
    "set_up": "Storage is set up",
    "saved": "The encryption key is saved",
    "not_saved": "The encryption key is not saved",
    "restored": "The restore works",
    "all_restored": "All compressed archives are restored",
}


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=_TOOL_NAME,
        prog=COMMAND,
        description=(
            "On the Mac, keep an encrypted copy of the compressed archives in ~/NN_records_from_ned-box at Backblaze B2. "
            "Exit 0 if the command did all of its work, 1 if it found something wrong or refused, 2 if it couldn't finish."
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True)
    upload = commands.add_parser(
        "upload", help="upload each new compressed archive, and compare the bucket with the list of uploads (launchd runs it every night)"
    )
    upload.add_argument("--dry_run", action="store_true", help="only list the compressed archives that aren't uploaded yet; ask Backblaze nothing")
    commands.add_parser("storage_set_up", help="only for the user, in Terminal: make and test the bucket and the storage key")
    commands.add_parser("encryption_key_make", help="only for the user, in Terminal: make the encryption key")
    restore = commands.add_parser("restore_test", help="only for the user, in Terminal: decrypt a downloaded compressed archive and compare it with the Mac's")
    restore.add_argument("--file", type=Path, metavar="PATH", help="the downloaded file (default: the newest .age file in ~/Downloads)")
    everything = commands.add_parser("restore_all", help="only for the user, in Terminal, on any computer: download and decrypt every compressed archive")
    everything.add_argument(
        "--to", type=Path, metavar="FOLDER", required=True, help="where the compressed archives go; a compressed archive that is there already is skipped"
    )
    return parser


def run_records_cloud_copy_cli(
    argv: list[str] | None = None,
    home: Path | None = None,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    platform: Callable[[], str] = lambda: sys.platform,
    terminal: UserTerminal | None = None,
    public_key_file: Path = PUBLIC_KEY_FILE,
) -> int:
    args = build_parser().parse_args(argv)
    files = RecordsFiles(home or Path.home())
    terminal = terminal or UserTerminal()
    started = now()
    os.umask(0o077)  # the keys, the list and the encrypted compressed archives are private

    def run_chosen_command() -> dict[str, Any]:
        if platform() != "darwin" and args.command != "restore_all":
            raise CommandFailed("this runs only on the Mac, which has the compressed archives. Nothing was done")
        if args.command == "upload":
            job = CloudCopyUpload(files, run, started, public_key_file)
            if args.dry_run:
                job.read_uploaded_list()
                job.check_keys()
                planned = [f"upload {job.name_in_bucket(compressed_archive)}" for compressed_archive in job.find_new_compressed_archives()]
                return {"output_state": "uploaded", "dry_run": True, "changed": bool(planned), "planned_actions": planned}
            with hold_lock(files.uploaded_list.with_suffix(".lock")) as is_mine:
                if not is_mine:  # two runs would encrypt into the same temporary file
                    raise CommandFailed("another upload is still at work. Nothing was done")
                return job.upload()
        if not terminal.is_terminal():
            raise CommandFailed("only the user runs this, in Terminal. Nothing was done")
        if args.command == "storage_set_up":
            return storage_set_up(files, run, terminal, started)
        if args.command == "encryption_key_make":
            return encryption_key_make(files, run, terminal, public_key_file)
        if args.command == "restore_all":
            return restore_all(run, terminal, args.to, on_mac=platform() == "darwin")
        return restore_test(files, run, terminal, args.file)

    try:
        result = run_chosen_command()
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [str(exc) if isinstance(exc, CommandFailed) else f"{type(exc).__name__}: {exc}"]}
        if args.command == "upload" and args.dry_run:
            result |= {"dry_run": True, "changed": False, "planned_actions": []}
    result["time"] = started.isoformat(timespec="seconds")
    exit_code = print_tool_output(_TOOL_NAME, result, EXIT_CODES, one_line=args.command == "upload" and not args.dry_run)
    if result["output_state"] in LAST_WORDS:
        terminal.show(LAST_WORDS[result["output_state"]])
    return exit_code


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: {COMMAND}\n")
    sys.exit(2)
