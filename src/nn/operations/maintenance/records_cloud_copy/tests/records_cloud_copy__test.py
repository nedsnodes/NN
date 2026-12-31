"""records_cloud_copy (maintenance__contract, section 20): what would lose records, leak a key or report a false success."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.records_cloud_copy.tests.cloud_copy_fakes__common import (
    CLOCK,
    COMPLIANCE,
    DAY_MS,
    MASTER_ID,
    MASTER_KEY,
    OTHER_SECRET,
    PUBLIC_KEYS,
    RIGHTS,
    SECRET,
    ZSTD_END,
    ZSTD_MAGIC,
    Mac,
    seal,
    unseal,
)

SMALL, SAME_TIME, LARGE = ".codex/sessions/2026-12-27T113000Z.tar.zst", ".local/state/2026-12-27T113000Z.tar.zst", "nedsnodes-logs/large logs.tar.zst"
KEY_COMMANDS = ["storage_set_up", "encryption_key_make", "restore_test", "restore_all"]
OK, TOLD, ERROR = (0, "uploaded"), (1, "differences"), (2, "error")
NO_NETWORK = "unable to authorize account: Connection error: HTTPSConnectionPool(host='api.backblazeb2.com', port=443): Max retries exceeded"


@pytest.fixture
def mac(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> Mac:
    made = Mac(tmp_path, capsys)
    monkeypatch.setattr(tempfile, "tempdir", str(made.temp))
    monkeypatch.setenv("TMPDIR", str(made.temp))
    return made


@pytest.fixture
def ready(mac: Mac) -> Mac:
    """A Mac that is set up, with three compressed archives."""
    mac.set_up()
    mac.compressed_archive(LARGE, "old logs " * 50)
    mac.compressed_archive(SMALL, "sessions")
    mac.compressed_archive(SAME_TIME, "state of the same time")
    mac.compressed_archive(".codex/sessions/unfinished", "half a compressed archive")
    return mac


def _run(mac: Mac, *argv: str) -> tuple[int, str]:
    code, output = mac.run(*argv)
    return code, output["output_state"]


def _upload(mac: Mac) -> tuple[int, str]:
    mac.cloud.calls.clear()
    return _run(mac, "upload")


# upload


def test_each_compressed_archive_is_uploaded_once_encrypted(ready: Mac) -> None:
    before = ready.files()
    code, output = ready.run("upload", "--dry_run")
    assert code == 0 and len(output["planned_actions"]) == 3
    assert not ready.cloud.calls and ready.files() == before
    ready.new_public_key_file.write_text(PUBLIC_KEYS[OTHER_SECRET])  # upload uses only the one in the repo

    ready.at_a_terminal = False  # launchd gives it none
    code, output = ready.run("upload")
    assert (code, output["output_state"], output["changed"]) == (0, "uploaded", True)
    names = [f"{name}.age" for name in (SMALL, SAME_TIME, LARGE)]
    assert ready.cloud.uploads() == names
    lines = {line["name"]: line for line in ready.uploaded_lines()}
    assert list(lines) == names
    for version in ready.cloud.versions:
        name, content = version["fileName"], ready.cloud.content[version["fileId"]]
        if name in lines:
            assert unseal(content, SECRET) == (ready.compressed_archives / name.removesuffix(".age")).read_bytes()
            assert {len(content), hashlib.sha1(content).hexdigest(), version["fileId"]} <= set(lines[name].values())

    assert _upload(ready) == OK
    assert not ready.cloud.uploads() and not ready.messages


@pytest.mark.parametrize("fault", ["b2 fails", "b2 is missing", "b2 hangs", "another size", "another checksum", "age fails"])
def test_a_compressed_archive_that_failed_is_not_listed_and_is_sent_the_next_night(ready: Mac, fault: str) -> None:
    others = {f"{SAME_TIME}.age", f"{LARGE}.age"}
    match fault:
        case "b2 fails":
            ready.cloud.failing[SMALL] = "connection lost"
        case "b2 is missing":
            ready.cloud.failing[SMALL] = FileNotFoundError("uvx")
        case "b2 hangs":
            ready.cloud.failing[SMALL] = subprocess.TimeoutExpired("uvx", 6 * 60 * 60)
        case "another size":
            ready.cloud.wrong["upload"] = {"size": 7}
            others = set()
        case "another checksum":
            ready.cloud.wrong["upload"] = {"contentSha1": "0" * 40}
            others = set()
        case "age fails":
            ready.age_fails_for = b"sessions"
    code, output = ready.run("upload")
    assert code == 2 and SMALL in " ".join(output["reasons"])
    assert {line["name"] for line in ready.uploaded_lines()} >= others
    assert f"{SMALL}.age" not in {line["name"] for line in ready.uploaded_lines() if "unknown" not in json.dumps(line)}
    assert ready.messages

    ready.cloud.failing.clear()
    ready.cloud.wrong.clear()
    ready.age_fails_for = b""
    assert _upload(ready) in (OK, TOLD)  # TOLD if Backblaze took a version that never got its line
    assert f"{SMALL}.age" in ready.cloud.uploads()
    assert _upload(ready) == OK


def test_a_reached_cap_stops_the_run(ready: Mac) -> None:
    ready.cloud.failing["file upload"] = "Cannot upload or copy files, storage cap exceeded."
    code, output = ready.run("upload")
    assert code == 2 and "Caps & Alerts" in " ".join(output["reasons"])
    assert len(ready.cloud.uploads()) == 1 and not ready.uploaded_lines() and ready.messages


@pytest.mark.parametrize("name", [SMALL, LARGE])
@pytest.mark.parametrize("difference", ["gone", "size", "checksum", "hidden"])
def test_a_damaged_upload_is_told_and_then_sent_again(ready: Mac, name: str, difference: str) -> None:
    assert _upload(ready) == OK
    (version,) = [version for version in ready.cloud.versions if version["fileName"] == f"{name}.age"]
    match difference:
        case "gone":
            ready.cloud.versions.remove(version)
        case "size":
            version["size"] += 1
        case "checksum" if version["contentSha1"] == "none":
            version["fileInfo"] = {"large_file_sha1": "0" * 40}
        case "checksum":
            version["contentSha1"] = "0" * 40
        case "hidden":
            ready.cloud.add_version(f"{name}.age", b"", "hide")
    ready.ned_box_is_off = True
    for _ in range(2):
        assert _upload(ready) == ERROR and not ready.cloud.uploads()
    ready.ned_box_is_off = False
    assert _upload(ready) == TOLD
    assert ready.cloud.uploads() == [f"{name}.age"]
    told = " ".join(ready.messages)
    advised = {"gone": "gone", "hidden": "hide"}.get(difference, "changed")
    assert name in told and re.search(rf"\b{advised}\b.*nn-leader.*identity_and_security_manager", told)  # in one line
    assert "that is all" not in told and "needs nothing" not in told  # the storage key may be stolen
    assert _upload(ready) == OK
    assert not ready.messages and not ready.cloud.uploads()


def test_a_version_that_is_not_in_the_list_is_told_once(ready: Mac) -> None:
    ready.cloud.wrong["cut off"] = True
    ready.stop_with_ctrl_c("upload")  # Backblaze has the first compressed archive, and the list doesn't
    ready.cloud.wrong.clear()
    strange = ready.cloud.add_version("strange.tar.zst.age", b"other bytes")
    versions = list(ready.cloud.versions)
    ready.ned_box_is_off = True
    assert _upload(ready) == ERROR
    assert f"{SMALL}.age" in ready.cloud.uploads()
    ready.ned_box_is_off = False
    assert _upload(ready) == TOLD
    told = " ".join(ready.messages)
    assert SMALL in told and strange["fileName"] in told and "set_up_test/" not in told
    assert not ready.cloud.uploads()
    assert _upload(ready) == OK and not ready.messages
    assert all(version in ready.cloud.versions for version in versions)


@pytest.mark.parametrize("listing", ["b2 fails", "nothing", "cut off"])
def test_a_bucket_that_cannot_be_read_is_an_error(ready: Mac, listing: str) -> None:
    assert _upload(ready) == OK
    if listing == "b2 fails":
        ready.cloud.failing["ls"] = "connection lost"
    ready.cloud.wrong["ls"] = lambda text: "" if listing == "nothing" else text[: len(text) // 2]
    assert _upload(ready) == ERROR
    assert not ready.cloud.uploads() and ready.messages


@pytest.mark.parametrize("fault", ["closed folder", "damaged line"])
def test_what_cannot_be_read_on_the_mac_is_told_and_nothing_is_uploaded(ready: Mac, fault: str) -> None:
    assert _upload(ready) == OK
    ready.compressed_archive("archive/new.tar.zst", "new")
    folder, listed = ready.compressed_archives / ".codex", ready.list_file.read_bytes()
    if fault == "closed folder":
        folder.chmod(0)
    else:
        ready.list_file.write_bytes(listed[:-20])  # as after a full disk
    before = ready.list_file.read_bytes()
    assert _upload(ready) == ERROR
    assert not ready.cloud.uploads() and ready.messages and ready.list_file.read_bytes() == before

    folder.chmod(0o700)
    ready.list_file.write_bytes(listed)
    assert _upload(ready) == OK
    assert ready.cloud.uploads() == ["archive/new.tar.zst.age"]


def test_a_second_upload_at_the_same_time_does_nothing(ready: Mac) -> None:
    second: list[tuple[int, dict[str, Any], list[list[str]]]] = []
    ready.cloud.during_upload = lambda: second.append(ready.upload_beside_another())
    assert _upload(ready) == OK
    ((code, output, started),) = second
    assert (code, output["output_state"], started) == (2, "error", [])
    assert len(ready.cloud.uploads()) == len(ready.uploaded_lines()) == 3 and not ready.messages


@pytest.mark.parametrize(("missing", "command"), [("storage key", "storage_set_up"), ("public key", "encryption_key_make")])
def test_upload_needs_both_keys(ready: Mac, missing: str, command: str) -> None:
    (ready.storage_key_file if missing == "storage key" else ready.public_key_file).unlink()
    code, output = ready.run("upload")
    assert code == 2 and command in " ".join(output["reasons"])
    assert not ready.cloud.uploads() and not ready.list_file.exists() and ready.messages

    before = ready.files()
    ready.cloud.calls.clear()
    code, output = ready.run("upload", "--dry_run")
    assert code == 2 and command in " ".join(output["reasons"])
    assert (output["dry_run"], output["changed"], output["planned_actions"]) == (True, False, [])
    assert not ready.cloud.calls and not ready.messages and ready.files() == before


# Where the commands run


@pytest.mark.parametrize(
    ("command", "place"),
    [(command, "no terminal") for command in KEY_COMMANDS] + [(command, "linux") for command in ("upload", *KEY_COMMANDS) if command != "restore_all"],
)
def test_no_command_runs_in_the_wrong_place(mac: Mac, command: str, place: str) -> None:
    mac.platform = "linux" if place == "linux" else "darwin"
    mac.at_a_terminal = place == "linux"
    assert _run(mac, command, *(["--to", str(mac.home / "restored")] if command == "restore_all" else [])) == ERROR
    assert not mac.programs and not mac.asked and not mac.files()


# storage_set_up


@pytest.mark.parametrize("earlier", ["no bucket", "finished", "without its lock"])
def test_storage_set_up_makes_a_locked_bucket_and_a_narrow_key(mac: Mac, earlier: str) -> None:
    mac.cloud.add_bucket("someone-elses", bucketType="allPublic")
    if earlier != "no bucket":
        mac.cloud.add_bucket(defaultRetention=COMPLIANCE if earlier == "finished" else {"mode": None})
    mac.answers = [MASTER_ID, MASTER_KEY]
    assert _run(mac, "storage_set_up") == (0, "set_up")
    (name,) = [name for name in mac.cloud.buckets if name.startswith("nn-records-")]
    bucket = mac.cloud.buckets[name]
    assert (bucket["bucketType"], bucket["isFileLockEnabled"], bucket["defaultRetention"]) == ("allPrivate", True, COMPLIANCE)
    ((key_id, (key, rights, key_bucket)),) = mac.cloud.keys.items()
    assert sorted(rights) == RIGHTS and key_bucket == name
    assert {name, key_id, key} <= set(json.loads(mac.storage_key_file.read_text()).values())
    assert MASTER_ID not in mac.storage_key_file.read_text() and mac.clipboard == ""
    assert mac.terminal_calls.count("hidden") == 2

    before = mac.files()
    assert _run(mac, "storage_set_up") == (1, "exists")
    assert mac.files() == before and len(mac.cloud.keys) == 1 and not mac.asked


@pytest.mark.parametrize("command", ["storage_set_up", "restore_all"])
def test_the_master_key_is_tested_before_it_is_used_and_asked_for_again_up_to_five_times(mac: Mac, command: str) -> None:
    mac.cloud.add_bucket()
    mac.cloud.add_version(f"{SMALL}.age", seal(_zstd("sessions")))
    argv = [command, *(["--to", str(mac.home / "restored")] if command == "restore_all" else [])]
    test, unusable, refused = ["account", "get"], [MASTER_ID, "", MASTER_KEY, MASTER_KEY], [MASTER_ID, "K005" + "w" * 27]

    def run() -> int:
        mac.cloud.calls.clear()
        code, output = mac.run(*argv)
        seen = json.dumps(output) + "".join(mac.asked + mac.shown)
        assert not any(value in seen for value in (MASTER_ID, MASTER_KEY, refused[1])) and not mac.answers and mac.clipboard == ""
        return code

    mac.answers = [*unusable, *refused * 3]
    assert run() == 2
    assert (mac.cloud.calls, mac.waits) == ([test] * 12, [10] * 9)

    mac.cloud.failing["account get"] = NO_NETWORK
    mac.answers = [MASTER_ID, MASTER_KEY]
    code, _ = mac.run(*argv)
    assert (code, mac.waits, len(mac.asked)) == (2, [], 2)
    mac.cloud.failing.clear()

    mac.cloud.refusing_sign_in = ["(bad_auth_token)", "unable to authorize account:  (unauthorized)", "(bad_auth_token)"]
    mac.answers = [*unusable, *refused[::-1], f"applicationKey: {MASTER_KEY} ", f"keyID {MASTER_ID}", *([SECRET] if command == "restore_all" else [])]
    assert run() == 0
    assert mac.cloud.calls[:8] == [test] * 8 and mac.waits == [10] * 6


@pytest.mark.parametrize(
    ("bucket", "wrong"),
    [
        ({"bucketType": "allPublic"}, {}),
        ({"isFileLockEnabled": False, "defaultRetention": {"mode": None}}, {}),
        ({"defaultRetention": {"mode": "governance", "period": {"duration": 90, "unit": "days"}}}, {}),
        ({"defaultRetention": {"mode": "compliance", "period": {"duration": 30, "unit": "days"}}}, {}),
        ({"defaultRetention": {"mode": "compliance", "period": {"duration": 90, "unit": "years"}}}, {}),
        ({"lifecycleRules": [{"daysFromHidingToDeleting": 1, "daysFromUploadingToHiding": None, "fileNamePrefix": ""}]}, {}),
        ({}, {"allowed": {"capabilities": [*RIGHTS, "deleteFiles"]}}),
        ({}, {"allowed": {"capabilities": RIGHTS[:2]}}),
        ({}, {"allowed": {"buckets": None}}),
        ({}, {"allowed": {"buckets": [{"id": "1", "name": "nn-records-abc123"}, {"id": "2", "name": "another"}]}}),
        ({}, {"not refused": ["readFiles"]}),
        ({}, {"not refused": ["deleteFiles"]}),
        ({}, {"lock": "open"}),
        ({}, {"retention": {"mode": None, "retainUntilTimestamp": None}}),
        ({}, {"retention": {"mode": "governance"}}),
        ({}, {"retention": {"retainUntilTimestamp": int(CLOCK.timestamp() * 1000) + 30 * DAY_MS}}),
    ],
)
def test_storage_that_is_not_safe_is_not_used(mac: Mac, bucket: dict[str, Any], wrong: dict[str, Any]) -> None:
    mac.cloud.add_bucket(**bucket)
    mac.cloud.wrong = wrong
    mac.answers = [MASTER_ID, MASTER_KEY]
    code, output = mac.run("storage_set_up")
    assert (code, output["output_state"]) == (1, "unsafe") and output["reasons"]
    assert not mac.cloud.keys and not mac.storage_key_file.exists() and mac.clipboard == ""


@pytest.mark.parametrize(
    "step",
    [
        "bucket list",
        "bucket create",
        "bucket update",
        "key create",
        "account get",
        "storage key: account get",
        "file upload",
        "file download",
        "file info",
        "delete-file-version",
    ],
)
def test_a_failed_step_is_not_taken_for_a_refusal(mac: Mac, step: str) -> None:
    mac.cloud.failing[step] = NO_NETWORK
    mac.answers = [MASTER_ID, MASTER_KEY]
    assert _run(mac, "storage_set_up") == ERROR
    assert not mac.cloud.keys and not mac.storage_key_file.exists() and mac.clipboard == ""

    mac.cloud.failing.clear()
    mac.answers = [MASTER_ID, MASTER_KEY]
    assert _run(mac, "storage_set_up") == (0, "set_up")
    assert len(mac.cloud.buckets) == 1


def test_a_storage_key_that_cannot_be_deleted_is_named(mac: Mac) -> None:
    mac.cloud.failing = {"file upload": "connection lost", "key delete": "connection lost"}
    mac.answers = [MASTER_ID, MASTER_KEY]
    code, output = mac.run("storage_set_up")
    (key_id,) = mac.cloud.keys
    assert code == 2 and key_id in " ".join(output["reasons"])
    assert not mac.storage_key_file.exists()


# encryption_key_make


@pytest.mark.parametrize("wrong_answers", [0, 4])
def test_the_public_key_is_saved_when_both_copies_are_right(mac: Mac, wrong_answers: int) -> None:
    typed = f"{SECRET[:30].lower()} {SECRET[30:].lower()} "
    mac.answers = ["", *[OTHER_SECRET] * wrong_answers, SECRET, *[""] * wrong_answers, typed]
    assert _run(mac, "encryption_key_make") == (0, "saved")
    assert not mac.answers and mac.clipboard == ""
    assert mac.new_public_key_file.read_text().strip() == PUBLIC_KEYS[SECRET]
    calls = mac.terminal_calls
    assert calls.count("show key") == 1 and calls.index("show key") < calls.index("clear") < calls.index("hidden")
    assert calls.count("hidden") == 2 + 2 * wrong_answers


@pytest.mark.parametrize("answers", [[OTHER_SECRET] * 5, [SECRET, *[OTHER_SECRET] * 5]])
def test_no_public_key_is_saved_for_a_wrong_copy(mac: Mac, answers: list[str]) -> None:
    mac.answers = ["", *answers]
    assert _run(mac, "encryption_key_make") == (1, "not_saved")
    assert not mac.answers and not mac.files() and mac.clipboard == ""


@pytest.mark.parametrize("place", ["file", "repo"])
def test_a_public_key_is_never_replaced(mac: Mac, place: str) -> None:
    path = mac.new_public_key_file if place == "file" else mac.public_key_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(PUBLIC_KEYS[OTHER_SECRET] + "\n")
    path.chmod(0o600)
    before = mac.files()
    assert _run(mac, "encryption_key_make") == (1, "exists")
    assert mac.files() == before and path.read_text() == PUBLIC_KEYS[OTHER_SECRET] + "\n" and not mac.asked


def test_an_old_age_makes_no_key(mac: Mac) -> None:
    mac.age_version = "v1.2.1"
    assert _run(mac, "encryption_key_make") == ERROR
    assert not mac.files() and "show key" not in mac.terminal_calls


# restore_test


def _download(mac: Mac, name: str, content: bytes, age: int = 0) -> Path:
    path = mac.home / "Downloads" / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (CLOCK.timestamp() - age, CLOCK.timestamp() - age))
    return path


@pytest.mark.parametrize(
    ("name", "typed", "is_named"),
    [
        ("2026-12-27T113000Z.tar.zst.age", SECRET, False),
        ("2026-12-27T113000Z (1).tar.zst.age", f" {SECRET.lower()} ", False),
        ("2026-12-27T113000Z-1.tar.zst.age", SECRET, True),
    ],
)
def test_restore_test_finds_the_compressed_archive_that_is_the_same(ready: Mac, name: str, typed: str, is_named: bool) -> None:
    other = _download(ready, "other.tar.zst.age", b"no age file", age=-60 if is_named else 60)
    path = _download(ready, name, seal((ready.compressed_archives / SAME_TIME).read_bytes()))
    ready.answers = [typed]
    code, output = ready.run("restore_test", *(["--file", str(path)] if is_named else []))
    assert (code, output["output_state"]) == (0, "restored")
    assert SAME_TIME in json.dumps(output) and SMALL not in json.dumps(output)
    assert path.exists() and other.exists() and not ready.decrypted_to_disk and ready.clipboard == ""


@pytest.mark.parametrize("fault", ["changed", "cut off", "longer", "empty", "a compressed archive of another name", "no such compressed archive"])
def test_a_file_that_equals_no_compressed_archive_is_different(ready: Mac, fault: str) -> None:
    compressed_archive = (ready.compressed_archives / SMALL).read_bytes()
    content = {
        "changed": compressed_archive[:-1] + b"!",
        "cut off": compressed_archive[:-1],
        "longer": compressed_archive + b"!",
        "empty": b"",
        "a compressed archive of another name": (ready.compressed_archives / LARGE).read_bytes(),
    }
    name = "2020-01-01T000000Z.tar.zst.age" if fault == "no such compressed archive" else f"{Path(SMALL).name}.age"
    path = _download(ready, name, seal(content.get(fault, compressed_archive)))
    ready.answers = [SECRET]
    assert _run(ready, "restore_test") == (1, "different")
    assert path.exists() and not ready.decrypted_to_disk and ready.clipboard == ""


@pytest.mark.parametrize("fault", ["no file", "wrong key", "not encrypted", "age stops halfway"])
def test_a_file_that_cannot_be_decrypted_is_an_error(ready: Mac, fault: str) -> None:
    compressed_archive = (ready.compressed_archives / SMALL).read_bytes()
    if fault != "no file":
        _download(ready, f"{Path(SMALL).name}.age", compressed_archive if fault == "not encrypted" else seal(compressed_archive))
    ready.age_fails_for = b"sessions" if fault == "age stops halfway" else b""
    ready.answers = [OTHER_SECRET if fault == "wrong key" else SECRET]
    assert _run(ready, "restore_test") == ERROR
    assert not ready.decrypted_to_disk


# Ctrl-C


@pytest.mark.parametrize(
    ("command", "answers"),
    [
        ("storage_set_up", [KeyboardInterrupt()]),
        ("storage_set_up", [MASTER_ID, KeyboardInterrupt()]),
        ("encryption_key_make", [KeyboardInterrupt()]),
        ("encryption_key_make", ["", SECRET, KeyboardInterrupt()]),
        ("restore_test", [KeyboardInterrupt()]),
    ],
)
def test_ctrl_c_empties_the_clipboard(mac: Mac, command: str, answers: list[str | BaseException]) -> None:
    compressed_archive = mac.compressed_archive(SMALL, "sessions")
    _download(mac, f"{Path(SMALL).name}.age", seal(compressed_archive))
    before = mac.files()
    mac.answers = answers
    mac.stop_with_ctrl_c(command)
    assert not mac.answers and mac.clipboard == "" and mac.files() == before


# restore_all


def _zstd(content: str) -> bytes:
    return ZSTD_MAGIC + content.encode() + ZSTD_END


def _restored(folder: Path) -> dict[str, bytes]:
    """Every file in the folder, which only the user may read."""
    assert all(path.stat().st_mode & 0o077 == 0 for path in (folder, *folder.rglob("*")))
    return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_restore_all_saves_the_oldest_whole_version(mac: Mac) -> None:
    mac.platform = "linux"
    mac.cloud.add_bucket()
    good, large = _zstd("sessions"), _zstd("old logs " * 500)
    mac.cloud.add_version("set_up_test/a.age", seal(b"made up"))
    mac.cloud.add_version(f"{SMALL}.age", seal(good)[:-9])  # cut off
    mac.cloud.add_version(f"{SMALL}.age", seal(good, PUBLIC_KEYS[OTHER_SECRET]))
    mac.cloud.add_version(f"{SMALL}.age", seal(good[:-3]))  # opens, but isn't a whole zstd file
    mac.cloud.add_version(f"{SMALL}.age", seal(good))
    mac.cloud.add_version(f"{SMALL}.age", seal(_zstd("a thief's own bytes")))
    mac.cloud.add_version(f"{SMALL}.age", b"", "hide")
    mac.cloud.add_version(f"{LARGE}.age", seal(large))
    mac.cloud.add_version(SMALL, seal(_zstd("planted where the real compressed archive goes")))  # no .age, so it is no compressed archive
    folder = mac.home / "restored"

    mac.cloud.failing[f"file download --no-progress b2id://{mac.cloud.versions[7]['fileId']}"] = "connection lost"
    mac.answers = [MASTER_ID, MASTER_KEY, f"{SECRET.lower()} "]
    code, output = mac.run("restore_all", "--to", str(folder))
    assert code == 2 and LARGE in " ".join(output["reasons"])
    assert _restored(folder) == {SMALL: good} and "pbcopy" not in mac.programs

    mac.platform = "darwin"
    mac.cloud.failing.clear()
    mac.cloud.calls.clear()
    mac.answers = [MASTER_ID, MASTER_KEY, SECRET]
    assert _run(mac, "restore_all", "--to", str(folder)) == (0, "all_restored")
    assert len([call for call in mac.cloud.calls if call[:2] == ["file", "download"]]) == 1
    assert _restored(folder) == {SMALL: good, LARGE: large}
    assert mac.clipboard == "" and mac.cloud.calls[0] == ["account", "get"]
    assert mac.programs[: mac.programs.index("pbcopy")].count("uvx") == 1  # only the test of the master key


def test_restore_all_replaces_an_empty_file_and_goes_on_after_a_folder_that_cannot_be_written(mac: Mac) -> None:
    mac.cloud.add_bucket()
    contents = {name: _zstd(name) for name in (SMALL, SAME_TIME, LARGE)}
    for name, content in contents.items():
        mac.cloud.add_version(f"{name}.age", seal(content))
    folder = mac.home / "restored"
    empty, closed = folder / SAME_TIME, folder / ".codex"  # closed comes first by name
    for path in (folder, closed, folder / ".local", empty.parent):
        path.mkdir(mode=0o700)
    empty.touch(mode=0o600)
    closed.chmod(0o500)
    mac.answers = [MASTER_ID, MASTER_KEY, SECRET]
    code, output = mac.run("restore_all", "--to", str(folder))
    assert code == 2 and SMALL in " ".join(output["reasons"])
    assert _restored(folder) == {name: contents[name] for name in (SAME_TIME, LARGE)}

    closed.chmod(0o700)
    mac.answers = [MASTER_ID, MASTER_KEY, SECRET]
    assert _run(mac, "restore_all", "--to", str(folder)) == (0, "all_restored")
    assert _restored(folder) == contents


@pytest.mark.parametrize("fault", ["wrong key", "no list", "age stops halfway"])
def test_restore_all_never_calls_a_lost_compressed_archive_restored(mac: Mac, fault: str) -> None:
    mac.cloud.add_bucket()
    mac.cloud.add_version(f"{SMALL}.age", seal(_zstd("sessions")))
    if fault == "no list":
        mac.cloud.failing["ls"] = "connection lost"
    mac.age_fails_for = ZSTD_MAGIC if fault == "age stops halfway" else b""
    mac.answers = [MASTER_ID, MASTER_KEY, OTHER_SECRET if fault == "wrong key" else SECRET]
    assert _run(mac, "restore_all", "--to", str(mac.home / "restored")) == ERROR
    assert not (mac.home / "restored" / SMALL).exists()


def test_restore_all_leaves_nothing_unfinished_when_it_is_stopped(mac: Mac) -> None:
    mac.cloud.add_bucket()
    mac.cloud.add_version(f"{SMALL}.age", seal(_zstd("sessions")))
    mac.cloud.failing["file download"] = KeyboardInterrupt()
    mac.answers = [MASTER_ID, MASTER_KEY, SECRET]
    mac.stop_with_ctrl_c("restore_all", "--to", str(mac.home / "restored"))
    assert not mac.files() and mac.clipboard == ""


@pytest.mark.parametrize("fault", ["zstd", "age", "an old age", "a mistyped key"])
def test_restore_all_finds_a_fault_before_it_downloads(mac: Mac, fault: str) -> None:
    mac.cloud.add_bucket()
    mac.cloud.add_version(f"{SMALL}.age", seal(_zstd("sessions")))
    mac.missing_programs = {fault}
    mac.age_version = "v1.2.1" if fault == "an old age" else "v1.3.0"
    mistyped = SECRET[:-1] + "3"
    mac.answers = [MASTER_ID, MASTER_KEY, mistyped]
    code, output = mac.run("restore_all", "--to", str(mac.home / "restored"))
    assert code == 2 and mistyped not in json.dumps(output)
    assert not [call for call in mac.cloud.calls if call[:2] == ["file", "download"]] and not mac.files()
    assert bool(mac.asked) == (fault == "a mistyped key")
    assert fault != "an old age" or "1.3.0" in " ".join(output["reasons"])
