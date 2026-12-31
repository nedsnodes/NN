"""Encrypt and upload each new compressed archive, and compare what was ever uploaded with what the bucket holds."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from nn.common.json_file__common import append_json_line, read_JSON_lines
from nn.operations.maintenance.records_cloud_copy.backblaze__common import (
    COMMAND,
    SET_UP_TEST_FOLDER,
    Backblaze,
    CommandFailed,
    RecordsFiles,
    Runner,
    get_sha1,
    run_command,
)

RECIPIENT = "maintenance_manager"
SEND_FROM_NED_BOX = (  # The sender runs claude, which is in ~/.local/bin, as uv is.
    'PATH="$HOME/.local/bin:$PATH" uv run --frozen --project ~/NN python -m nn.agent_systems.named_agents.send_named_agent_message '
    f"--from records-cloud-copy --to {RECIPIENT}"
)
SEND = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "ned-box", SEND_FROM_NED_BOX]


class CapReached(Exception):
    """Backblaze refuses every further upload today."""


class CloudCopyUpload:
    def __init__(self, files: RecordsFiles, run: Runner, now: datetime, public_key_file: Path) -> None:
        self.files = files
        self.run = run
        self.now = now
        self.public_key_file = public_key_file
        self.lines: list[dict[str, Any]] = []
        self.unknown: list[dict[str, Any]] = []  # versions in the bucket that the list doesn't have
        self.differences: list[str] = []
        self.reasons: list[str] = []
        self.uploaded_bytes = 0
        self.can_tell = True

    def read_uploaded_list(self) -> None:
        self.lines = read_JSON_lines(self.files.uploaded_list)

    def find_newest_uploads(self) -> dict[str, dict[str, Any]]:
        return {line["name"]: line for line in self.lines if not line.get("unknown")}

    def find_new_compressed_archives(self) -> list[Path]:
        uploads = self.find_newest_uploads()
        return sorted(
            (compressed_archive for compressed_archive in self.files.list_compressed_archives() if self.name_in_bucket(compressed_archive) not in uploads),
            key=lambda compressed_archive: compressed_archive.stat().st_size,
        )

    def name_in_bucket(self, compressed_archive: Path) -> str:
        return f"{compressed_archive.relative_to(self.files.compressed_archives).as_posix()}.age"

    def add_line(self, line: dict[str, Any]) -> None:
        append_json_line(self.files.uploaded_list, line)
        self.lines.append(line)

    def upload_compressed_archive(self, compressed_archive: Path) -> None:
        name = self.name_in_bucket(compressed_archive)
        folder = self.files.uploaded_list.parent / "records_cloud_copy_temporary"
        shutil.rmtree(folder, ignore_errors=True)  # a run that was killed may have left many GB
        folder.mkdir(parents=True)
        encrypted = folder / "compressed_archive.age"
        try:
            run_command(self.run, ["age", "-R", str(self.public_key_file), "-o", str(encrypted), str(compressed_archive)])
            with encrypted.open("rb") as file:
                sha1 = hashlib.file_digest(file, "sha1").hexdigest()
            version = self.storage.upload(self.bucket, encrypted, name, sha1)
            size = encrypted.stat().st_size
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        self.add_line({"name": name, "size": size, "sha1": sha1, "file_id": version["fileId"], "time": self.now.isoformat(timespec="seconds")})
        self.uploaded_bytes += size

    def upload_compressed_archives(self, compressed_archives: list[Path]) -> None:
        for compressed_archive in compressed_archives:
            try:
                self.upload_compressed_archive(compressed_archive)
            except (CommandFailed, OSError, ValueError, KeyError) as error:
                self.reasons.append(f"couldn't upload {self.name_in_bucket(compressed_archive)}: {error}; the next run tries again")
                if "cap exceeded" in str(error).lower().replace("_", " "):
                    raise CapReached(
                        "Backblaze's daily cap is reached, so the rest wasn't tried. If it happens again tomorrow, "
                        "ask the user through nn-leader to raise it on Backblaze's page Caps & Alerts"
                    ) from error

    def compare(self) -> list[Path]:
        """Note every difference between the list and the bucket. Returns the compressed archives to upload again."""
        versions = self.storage.list_versions(self.bucket)
        by_id = {version["fileId"]: version for version in versions}
        newest: dict[str, dict[str, Any]] = {}
        for version in versions:
            if version["fileName"] not in newest or version["uploadTimestamp"] > newest[version["fileName"]]["uploadTimestamp"]:
                newest[version["fileName"]] = version
        repeat = []
        for name, line in self.find_newest_uploads().items():
            version = by_id.get(line["file_id"])
            if version is None:
                problem = "is gone from the bucket"
            elif version["size"] != line["size"] or get_sha1(version) != line["sha1"]:
                problem = "has another size or checksum in the bucket"
            elif newest[name]["action"] == "hide":
                problem = "is hidden in the bucket"
            else:
                continue
            self.differences.append(f"{name} {problem}; the job now uploads it again")
            repeat.append(self.files.compressed_archives / name.removesuffix(".age"))
        known = {line["file_id"] for line in self.lines}
        self.unknown = [version for version in versions if version["fileId"] not in known and not version["fileName"].startswith(SET_UP_TEST_FOLDER)]
        self.differences += [
            f"the bucket has a version that this job didn't list: {version['fileName']}, {version['action']}, {version['size']} bytes, ID {version['fileId']}"
            for version in self.unknown
        ]
        return repeat

    def tell(self, texts: list[str]) -> bool:
        lines = ["records_cloud_copy: the nightly cloud copy of the records on the Mac has something to tell you.", *(f"- {text}" for text in texts)]
        if self.unknown and texts == self.differences:
            lines += [
                "About a version that this job didn't list (you are told of each only once):",
                "- An upload with the name of a compressed archive that is on the Mac is probably from a run that was cut off. Nothing to do.",
                "- Any other upload, or a hide, may mean that someone has the storage key. Tell nn-leader and identity_and_security_manager at once.",
                "- That key can't delete or read anything, so the older versions are still there.",
            ]
        if any("; the job now uploads it again" in text for text in texts):
            lines += [
                "About a file that the job uploads again:",
                (
                    "- If it is gone or has changed, ask nn-leader whether the user did that at Backblaze, because the job's key can't. "
                    "If not, tell identity_and_security_manager at once."
                ),
            ]
        lines.append(f"The job runs again tomorrow at 05:00. To run it sooner, ask nn-leader to run this on the Mac, in ~/NN: {COMMAND} upload")
        try:
            run_command(self.run, SEND, input="\n".join(lines))
        except CommandFailed as error:
            self.reasons.append(f"{RECIPIENT} may not have been told: {error}")
            self.can_tell = False
        return self.can_tell

    def check_keys(self) -> None:
        if not self.files.storage_key.exists():
            raise CommandFailed(f"there is no storage key. The user makes it with: {COMMAND} storage_set_up")
        if not self.public_key_file.exists():
            raise CommandFailed(
                f"there is no public key in the repo. The user makes it with: {COMMAND} encryption_key_make. Then an agent copies it into the repo"
            )

    def upload_and_compare(self) -> None:
        self.read_uploaded_list()
        self.check_keys()
        key = json.loads(self.files.storage_key.read_text(encoding="utf-8"))
        self.bucket = key["bucket"]
        self.storage = Backblaze(self.run, key["key_id"], key["key"])
        self.upload_compressed_archives(self.find_new_compressed_archives())
        repeat = self.compare()
        # Until maintenance_manager knows of a difference, it stays, so that the next run finds and tells it again.
        if self.differences and self.tell(self.differences):
            for version in self.unknown:
                line = {"unknown": True, "name": version["fileName"], "file_id": version["fileId"], "action": version["action"]}
                self.add_line(line | {"time": self.now.isoformat(timespec="seconds")})
            self.upload_compressed_archives(repeat)

    def upload(self) -> dict[str, Any]:
        try:
            self.upload_and_compare()
        except (CommandFailed, CapReached) as error:
            self.reasons.append(str(error))
        except (OSError, ValueError, KeyError) as error:
            self.reasons.append(f"{type(error).__name__}: {error}")
        if self.reasons and self.can_tell:
            self.tell(list(self.reasons))
        state = "error" if self.reasons else "differences" if self.differences else "uploaded"
        result = {"output_state": state, "changed": bool(self.uploaded_bytes), "uploaded_mb": round(self.uploaded_bytes / 1e6, 1)}
        return result | ({"differences": self.differences} if self.differences else {}) | ({"reasons": self.reasons} if self.reasons else {})


if __name__ == "__main__":
    sys.stderr.write(f"cloud_copy_upload: Run the package instead: {COMMAND}\n")
    sys.exit(2)
