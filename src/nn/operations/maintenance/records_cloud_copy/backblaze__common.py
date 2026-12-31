"""What the commands of records_cloud_copy share: Backblaze's program b2, run with one key, and the files on the Mac."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

COMMAND = "uv run python -m nn.operations.maintenance.records_cloud_copy"
# The date also fixes the versions of what b2 needs, so that no newer package can get hold of a key.
B2 = ["uvx", "--exclude-newer", "2026-12-28", "--from", "b2==5.0.4", "b2"]
COMMAND_TIMEOUT_S = 6 * 3600
COMPRESSED_ARCHIVE_ENDING = ".tar.zst"
SET_UP_TEST_FOLDER = "set_up_test/"

Runner = Callable[..., subprocess.CompletedProcess]


class CommandFailed(Exception):
    """An outside program couldn't be started, took too long or exited with an error."""


def run_command(run: Runner, command: list[str], **options: Any) -> str:
    try:
        done = run(command, capture_output=True, text=True, timeout=COMMAND_TIMEOUT_S, **options)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CommandFailed(f"{command[0]}: {type(error).__name__}") from error  # not its text, which has the arguments
    if done.returncode:
        raise CommandFailed(f"{Path(command[0]).name} exit {done.returncode}: {' '.join(done.stderr.split())[-600:]}")
    return done.stdout


@dataclass(frozen=True)
class RecordsFiles:
    home: Path

    @property
    def compressed_archives(self) -> Path:
        return self.home / "NN_records_from_ned-box"

    @property
    def storage_key(self) -> Path:
        return self.home / ".config/nedsnodes/records_cloud_copy_storage_key.json"

    @property
    def new_public_key(self) -> Path:
        return self.home / ".config/nedsnodes/records_cloud_copy_public_key.txt"

    @property
    def uploaded_list(self) -> Path:
        return self.home / ".local/state/nn-agents/records_cloud_copy_uploaded.jsonl"

    def list_compressed_archives(self) -> list[Path]:
        """Raises OSError if a folder can't be read, because its compressed archives would be left out without a word."""

        def refuse(error: OSError) -> None:
            raise error

        paths = [folder / name for folder, _, names in self.compressed_archives.walk(on_error=refuse) for name in names]
        return [path for path in paths if path.name.endswith(COMPRESSED_ARCHIVE_ENDING) and path.is_file()]


@dataclass(frozen=True)
class Backblaze:
    """b2 with one key. With its key in the environment, b2 keeps its sign-in in memory and writes it to no file."""

    run: Runner
    key_id: str
    key: str

    def call(self, *arguments: str) -> str:
        environment = {**os.environ, "B2_APPLICATION_KEY_ID": self.key_id, "B2_APPLICATION_KEY": self.key}
        try:
            return run_command(self.run, [*B2, *arguments], env=environment, stdin=subprocess.DEVNULL)
        except CommandFailed as error:
            raise CommandFailed(str(error).replace(self.key, "THE_KEY")) from None

    def upload(self, bucket: str, path: Path, name: str, sha1: str) -> dict[str, Any]:
        """Upload a file, and return Backblaze's record of it, once its size and checksum are right."""
        output = self.call("file", "upload", "--no-progress", "--sha1", sha1, bucket, str(path), name)
        version = json.loads(output[output.index("{") :])  # two lines with addresses come first
        if version["size"] != path.stat().st_size or get_sha1(version) != sha1:
            raise CommandFailed(f"Backblaze confirmed another size or checksum for {name}")
        return version

    def list_versions(self, bucket: str) -> list[dict[str, Any]]:
        return json.loads(self.call("ls", "--json", "--recursive", "--versions", f"b2://{bucket}"))


def get_sha1(version: dict[str, Any]) -> str | None:
    """The checksum of a whole file. For one that was uploaded in parts, Backblaze has it in fileInfo."""
    sha1 = version.get("contentSha1")
    return version["fileInfo"].get("large_file_sha1") if sha1 in (None, "none") else sha1.removeprefix("unverified:")


if __name__ == "__main__":
    sys.stderr.write(f"backblaze__common: Run the package instead: {COMMAND}\n")
    sys.exit(2)
