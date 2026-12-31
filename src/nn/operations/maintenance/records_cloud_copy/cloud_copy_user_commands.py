"""The commands that only the user runs, in Terminal: they ask for keys that no agent may see."""

from __future__ import annotations

import getpass
import hashlib
import json
import re
import secrets
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from nn.common.atomic_file_write__common import write_file_atomically
from nn.operations.maintenance.records_cloud_copy.backblaze__common import (
    COMMAND,
    COMPRESSED_ARCHIVE_ENDING,
    SET_UP_TEST_FOLDER,
    Backblaze,
    CommandFailed,
    RecordsFiles,
    Runner,
    run_command,
)

BUCKET_PREFIX = "nn-records-"  # A bucket's name must be unique in all of Backblaze, so random letters follow.
STORAGE_KEY_NAME = "nn-records-upload"
STORAGE_KEY_RIGHTS = {"listBuckets", "listFiles", "writeFiles"}
LOCK = {"mode": "compliance", "period": {"duration": 90, "unit": "days"}}
DAY_MS = 24 * 3600 * 1000
OLDEST_AGE_VERSION = (1, 3)
TRIES = 5
NEW_KEY_CHECKS = 4  # Backblaze can need a moment until it knows a new key
NEW_KEY_WAIT_S = 10
KEY_REFUSED = ("bad_auth_token", "(unauthorized)")  # not "unable to authorize account", which b2 also says without a network


class UserTerminal:
    def is_terminal(self) -> bool:
        return sys.stdin.isatty()

    def ask(self, prompt: str) -> str:
        return input(prompt)

    def ask_hidden(self, prompt: str) -> str:
        return getpass.getpass(prompt)

    def show(self, text: str) -> None:
        print(text, file=sys.stderr, flush=True)

    def wait(self, seconds: float) -> None:
        time.sleep(seconds)

    def clear(self) -> None:
        print("\033[H\033[2J\033[3J", end="", file=sys.stderr, flush=True)  # 3J also clears what was scrolled away


class Unsafe(Exception):
    """The bucket or the storage key isn't as it must be."""


def ask_master_key(run: Runner, terminal: UserTerminal) -> Backblaze:
    """Ask for the key's two values until Backblaze accepts them. Both stay invisible, and they may come in either order, so neither can be
    pasted in the wrong place."""
    terminal.show("Paste the two values of the master key, the keyID and the applicationKey, in either order. Nothing appears when you paste.")
    for _ in range(TRIES):
        first, second = ask_value(terminal, "The first value: "), ask_value(terminal, "The other value: ")
        if not first or not second:
            terminal.show("One of the two was empty. Copy both again, and start with the first.")
        elif first == second:
            terminal.show("Both were the same value. Copy both again, and start with the first.")
        else:
            key_id, key = sorted((first, second), key=len)
            master = Backblaze(run, key_id, key)
            terminal.show("Testing them with Backblaze. This can take a minute.")
            if is_accepted(master, terminal):
                return master
            terminal.show(
                "Backblaze refuses these two values. Copy both again. If that doesn't help, click Generate New Master Application Key on its page "
                "Application Keys, and copy both new values: only the newest master key works."
            )
    raise CommandFailed(f"there was no working master key after {TRIES} tries. Tell nn-leader what you saw, but never a value")


def ask_value(terminal: UserTerminal, prompt: str) -> str:
    """The last word of what was pasted, because a label can be copied with the value. Says only its length."""
    words = terminal.ask_hidden(prompt).split()
    value = words[-1] if words else ""
    terminal.show(f"Got {len(value)} characters.")
    return value


def is_accepted(master: Backblaze, terminal: UserTerminal) -> bool:
    """Any failure but a refusal is raised, because it shows nothing about the key."""
    for check in range(NEW_KEY_CHECKS):
        if check:
            terminal.wait(NEW_KEY_WAIT_S)
        try:
            master.call("account", "get")
            return True
        except CommandFailed as error:
            if not any(words in str(error).lower() for words in KEY_REFUSED):
                raise
    return False


def empty_clipboard(run: Runner) -> None:
    run_command(run, ["pbcopy"], input="")


def was_refused(backblaze: Backblaze, *arguments: str) -> bool:
    """True if Backblaze refused the command, False if it did it. Any other failure is raised, because it shows nothing."""
    try:
        backblaze.call(*arguments)
    except CommandFailed as error:
        if any(words in str(error).lower() for words in ("unauthorized", "access_denied", "not allowed for this auth token")):
            return True
        raise
    return False


def prepare_bucket(master: Backblaze) -> str:
    """Make the bucket, or take the one that an earlier run made, and check its settings."""

    def find() -> dict[str, Any] | None:
        buckets = [bucket for bucket in json.loads(master.call("bucket", "list", "--json")) if bucket["bucketName"].startswith(BUCKET_PREFIX)]
        if len(buckets) > 1:
            raise CommandFailed(f"the account has several buckets whose names start with {BUCKET_PREFIX}. Tell nn-leader")
        return buckets[0] if buckets else None

    bucket = find()
    if bucket is None:
        master.call("bucket", "create", "--file-lock-enabled", BUCKET_PREFIX + secrets.token_hex(6), "allPrivate")
        bucket = find()
        if bucket is None:
            raise CommandFailed("Backblaze doesn't list the bucket that it just made")
    name = bucket["bucketName"]
    if bucket["defaultRetention"].get("mode") is None:  # also when an earlier run stopped just before this
        master.call("bucket", "update", "--default-retention-mode", "compliance", "--default-retention-period", "90 days", name, "allPrivate")
        bucket = find()
    wanted = {"bucketType": "allPrivate", "isFileLockEnabled": True, "defaultRetention": LOCK, "lifecycleRules": []}
    wrong = [f"{setting} is {bucket.get(setting)}" for setting, value in wanted.items() if bucket.get(setting) != value]
    if wrong:
        raise Unsafe(f"the bucket {name} has wrong settings: {'; '.join(wrong)}")
    return name


def check_storage_key(master: Backblaze, storage: Backblaze, bucket: str, now: datetime) -> None:
    allowed = json.loads(storage.call("account", "get"))["allowed"]
    if set(allowed["capabilities"]) != STORAGE_KEY_RIGHTS or [item["name"] for item in allowed["buckets"] or []] != [bucket]:
        raise Unsafe("the storage key has other rights than it should")
    with tempfile.TemporaryDirectory() as folder:
        made_up = Path(folder) / "made_up.txt"
        made_up.write_text(f"A made-up file, to try the lock and the storage key. {now.isoformat()}\n", encoding="utf-8")
        name = f"{SET_UP_TEST_FOLDER}{now:%Y-%m-%dT%H%M%S}.txt"
        file_id = storage.upload(bucket, made_up, name, get_file_sha1(made_up))["fileId"]
        if not was_refused(storage, "file", "download", "--no-progress", f"b2id://{file_id}", str(Path(folder) / "downloaded.txt")):
            raise Unsafe("the storage key can download files")
    version = json.loads(master.call("file", "info", f"b2id://{file_id}"))
    lock = version["fileRetention"]
    days = ((lock.get("retainUntilTimestamp") or 0) - version["uploadTimestamp"]) / DAY_MS
    if lock.get("mode") != "compliance" or not 89 <= days <= 91:
        raise Unsafe("an upload isn't locked for 90 days")
    for backblaze, key_name in ((storage, "storage key"), (master, "master key")):
        if not was_refused(backblaze, "delete-file-version", name, file_id):
            raise Unsafe(f"the {key_name} can delete a locked file")


def get_file_sha1(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()


def storage_set_up(files: RecordsFiles, run: Runner, terminal: UserTerminal, now: datetime) -> dict[str, Any]:
    if files.storage_key.exists():
        return {"output_state": "exists", "changed": False, "reasons": [f"there is a storage key already, in {files.storage_key}. Nothing was changed"]}
    try:
        master = ask_master_key(run, terminal)
        terminal.show("Setting up and testing. This takes a minute or two.")
        bucket = prepare_bucket(master)
        rights = ",".join(sorted(STORAGE_KEY_RIGHTS))
        key_id, key = master.call("key", "create", "--bucket", bucket, STORAGE_KEY_NAME, rights).split()
        try:
            check_storage_key(master, Backblaze(run, key_id, key), bucket, now)
            write_file_atomically(files.storage_key, json.dumps({"bucket": bucket, "key_id": key_id, "key": key}) + "\n", 0o600)
        except BaseException as error:  # also when the user stops it: an unchecked key must not stay
            try:
                master.call("key", "delete", key_id)
            except CommandFailed:
                message = f"{error}. The storage key {key_id} couldn't be deleted: delete it on Backblaze's page Application Keys"
                raise (Unsafe if isinstance(error, Unsafe) else CommandFailed)(message) from error
            raise
    except Unsafe as error:
        return {"output_state": "unsafe", "changed": True, "reasons": [f"{error}. No storage key was saved. Tell nn-leader"]}
    finally:
        empty_clipboard(run)
    return {"output_state": "set_up", "changed": True, "bucket": bucket}


def check_age_version(run: Runner) -> None:
    version = re.search(r"(\d+)\.(\d+)", run_command(run, ["age", "--version"]))
    if version is None or tuple(map(int, version.groups())) < OLDEST_AGE_VERSION:
        raise CommandFailed("age is older than 1.3.0, so it can't read this kind of key. Install the newest one from github.com/FiloSottile/age")


def make_key_pair(run: Runner) -> tuple[str, str]:
    """The secret and the public key."""
    check_age_version(run)
    output = run_command(run, ["age-keygen", "-pq"])
    secret = re.search(r"^AGE-SECRET-KEY-PQ-1\w+$", output, re.MULTILINE)
    public = re.search(r"^# public key: (age1\w+)$", output, re.MULTILINE)
    if secret is None or public is None:
        raise CommandFailed("age-keygen printed no key pair in the form that this command knows. Tell nn-leader")
    return secret[0], public[1]


def ask_until_right(terminal: UserTerminal, prompt: str, secret: str) -> bool:
    for _ in range(TRIES):
        if "".join(terminal.ask_hidden(prompt).split()).upper() == secret:
            return True
        terminal.show("That isn't the key. Correct your copy, and try again.")
    return False


def encryption_key_make(files: RecordsFiles, run: Runner, terminal: UserTerminal, public_key_file: Path) -> dict[str, Any]:
    for path in (files.new_public_key, public_key_file):
        if path.exists():
            return {"output_state": "exists", "changed": False, "reasons": [f"there is a public key already, in {path}. Nothing was changed"]}
    try:
        secret, public = make_key_pair(run)
        terminal.show(f"The secret encryption key:\n\n{secret}\n\nSave it in the password manager, and write it on paper.")
        terminal.ask("Press Return when you have both. The window is then cleared. ")
        terminal.clear()
        for prompt in ("Paste the key from the password manager (it stays invisible): ", "Type the key from the paper (it stays invisible): "):
            if not ask_until_right(terminal, prompt, secret):
                return {"output_state": "not_saved", "changed": False, "reasons": ["the answer was wrong five times, so this key isn't used. Start again"]}
        write_file_atomically(files.new_public_key, public + "\n", 0o600)
    finally:
        terminal.clear()
        empty_clipboard(run)
    return {"output_state": "saved", "changed": True, "public_key_file": str(files.new_public_key)}


def restore_test(files: RecordsFiles, run: Runner, terminal: UserTerminal, path: Path | None) -> dict[str, Any]:
    if path is None:
        downloads = sorted((files.home / "Downloads").glob("*.age"), key=lambda file: file.stat().st_mtime)
        if not downloads:
            raise CommandFailed("there is no file whose name ends in .age in the Downloads folder")
        path = downloads[-1]
    if not path.is_file():
        raise CommandFailed(f"there is no file {path}")
    terminal.show(f"Testing {path.name}")
    try:
        secret = "".join(terminal.ask_hidden("The secret encryption key (it stays invisible): ").split()).upper()
        # The key goes in on stdin, and the decrypted compressed archive stays in memory.
        done = run(["age", "-d", "-i", "-", str(path)], input=f"{secret}\n".encode(), capture_output=True)
    finally:
        empty_clipboard(run)
    if done.returncode:
        cause = " ".join(done.stderr.decode(errors="replace").replace(secret, "THE_KEY").split()) if secret else "no key was given"
        raise CommandFailed(f"{path.name} can't be decrypted with this key: {cause}")
    # A browser may add the folder or a number to the name, so the time or the item in a compressed archive's name must be somewhere in it.
    for compressed_archive in files.list_compressed_archives():
        if (
            compressed_archive.name.removesuffix(COMPRESSED_ARCHIVE_ENDING) in path.name
            and compressed_archive.stat().st_size == len(done.stdout)
            and compressed_archive.read_bytes() == done.stdout
        ):
            return {"output_state": "restored", "changed": False, "compressed_archive": str(compressed_archive)}
    return {"output_state": "different", "changed": False, "reasons": [f"{path.name} was decrypted, but equals no compressed archive of that name on this Mac"]}


def restore_compressed_archive(master: Backblaze, run: Runner, secret: str, versions: list[dict[str, Any]], compressed_archive: Path) -> str | None:
    """Save the oldest version that is a whole compressed archive. Returns why none is, or None if one was saved."""
    compressed_archive.parent.mkdir(parents=True, exist_ok=True)
    encrypted, decrypted = compressed_archive.with_name(compressed_archive.name + ".age"), compressed_archive.with_name(compressed_archive.name + ".unfinished")
    cause = "it has no version"
    # Someone with a stolen storage key could have hidden a compressed archive or added a wrong version, but the older ones are still there.
    for version in sorted(versions, key=lambda version: version["uploadTimestamp"]):
        try:
            master.call("file", "download", "--no-progress", f"b2id://{version['fileId']}", str(encrypted))
            run_command(run, ["age", "-d", "-i", "-", "-o", str(decrypted), str(encrypted)], input=f"{secret}\n")
            run_command(run, ["zstd", "-tq", "--long=27", str(decrypted)])
            decrypted.rename(compressed_archive)
            return None
        except CommandFailed as error:
            cause = str(error).replace(secret, "THE_KEY")
        finally:
            encrypted.unlink(missing_ok=True)
            decrypted.unlink(missing_ok=True)
    return cause


def restore_all(run: Runner, terminal: UserTerminal, target: Path, on_mac: bool) -> dict[str, Any]:
    """Save every compressed archive of the bucket in target. It works on any computer, also when nothing of the Mac is left."""
    # A new computer may not have them, or an old age, and then every download would be for nothing.
    run_command(run, ["zstd", "--version"])
    check_age_version(run)
    try:
        master = ask_master_key(run, terminal)
        secret = "".join(terminal.ask_hidden("The secret encryption key (it stays invisible): ").split()).upper()
    finally:
        if on_mac:
            empty_clipboard(run)
    if not secret:
        raise CommandFailed("no secret encryption key was given")
    try:
        run_command(run, ["age-keygen", "-y"], input=f"{secret}\n")  # a mistyped key has a wrong checksum
    except CommandFailed as error:
        raise CommandFailed(f"this isn't a secret encryption key: {str(error).replace(secret, 'THE_KEY')}. Nothing was downloaded") from None
    buckets = [bucket["bucketName"] for bucket in json.loads(master.call("bucket", "list", "--json"))]
    by_name: dict[str, list[dict[str, Any]]] = {}
    for bucket in buckets:
        if bucket.startswith(BUCKET_PREFIX):
            for version in master.list_versions(bucket):
                # Any other name, such as a compressed archive's without .age, could take a compressed archive's place in target. The job uploads only such names.
                if version["action"] == "upload" and version["fileName"].endswith(f"{COMPRESSED_ARCHIVE_ENDING}.age"):
                    by_name.setdefault(version["fileName"], []).append(version)
    if not by_name:
        raise CommandFailed("the account has no compressed archive")
    saved, reasons = 0, []
    for number, (name, versions) in enumerate(sorted(by_name.items()), start=1):
        compressed_archive = target / name.removesuffix(".age")
        try:
            if compressed_archive.exists() and compressed_archive.stat().st_size:  # from an earlier run that was cut off
                continue
            terminal.show(f"{number} of {len(by_name)}: {name}")
            cause = restore_compressed_archive(master, run, secret, versions, compressed_archive)
        except OSError as error:  # the others may go into folders that can be written
            cause = f"{type(error).__name__}: {error}"
        if cause is None:
            saved += 1
        else:
            reasons.append(f"{name} couldn't be restored: {cause}")
    result = {"output_state": "error" if reasons else "all_restored", "changed": bool(saved), "compressed_archives": len(by_name), "saved": saved}
    return result | ({"reasons": reasons} if reasons else {})


if __name__ == "__main__":
    sys.stderr.write(f"cloud_copy_user_commands: Run the package instead: {COMMAND}\n")
    sys.exit(2)
