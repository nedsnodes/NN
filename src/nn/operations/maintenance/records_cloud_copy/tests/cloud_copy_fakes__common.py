"""A Mac, its Terminal, age and Backblaze, all made up, for the tests of records_cloud_copy (maintenance__contract, section 20)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import subprocess
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.records_cloud_copy.records_cloud_copy import run_records_cloud_copy_cli
from nn.operations.maintenance.tests.command_output__common import read_command_output

MASTER_ID, MASTER_KEY = "0051masterkeyid", "K005masterapplicationkeyabcdefg"
SECRET = "AGE-SECRET-KEY-PQ-1" + "QPZRY9X8GF2TVDW0S3JN54KHCE6MUA7L" + "QPZRY9X8GF2TVDW0S3JN54KHCE"
OTHER_SECRET = SECRET[:-1] + "Q"
PUBLIC_KEYS = {secret: "age1pq1" + hashlib.sha256(secret.encode()).hexdigest() * 30 for secret in (SECRET, OTHER_SECRET)}
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
ZSTD_END = b"the made-up end of a whole zstd file"
AGE_MAGIC = b"age-encryption.org/v1\n"
RIGHTS = ["listBuckets", "listFiles", "writeFiles"]
COMPLIANCE = {"mode": "compliance", "period": {"duration": 90, "unit": "days"}}
CLOCK = datetime(2026, 12, 29, 5, 0, tzinfo=UTC)
DAY_MS = 24 * 60 * 60 * 1000
LAST_WORDS = {
    "set_up": "Storage is set up",
    "saved": "The encryption key is saved",
    "not_saved": "The encryption key is not saved",
    "restored": "The restore works",
    "all_restored": "All compressed archives are restored",
}


def seal(data: bytes, public_key: str = PUBLIC_KEYS[SECRET]) -> bytes:
    """What the made-up age writes: it can be opened only with the right key, and not if it was cut off."""
    return AGE_MAGIC + public_key.encode() + b"\n" + bytes(byte ^ 0x5A for byte in data) + b"END"


def unseal(sealed: bytes, secret: str) -> bytes | None:
    start = AGE_MAGIC + PUBLIC_KEYS.get(secret, "no such key").encode() + b"\n"
    if not sealed.startswith(start) or not sealed.endswith(b"END"):
        return None
    return bytes(byte ^ 0x5A for byte in sealed[len(start) : -3])


class Refused(Exception):
    """The made-up program exits 1 and says this on stderr."""


class Backblaze:
    """Buckets, keys, and every version of every file. It refuses what a key has no right to."""

    def __init__(self) -> None:
        self.buckets: dict[str, dict[str, Any]] = {}
        self.keys: dict[str, tuple[str, list[str], str]] = {}  # ID: the key, its rights and its bucket
        self.versions: list[dict[str, Any]] = []
        self.content: dict[str, bytes] = {}
        self.calls: list[list[str]] = []
        self.wrong: dict[str, Any] = {}  # a wrong answer to give: a field, or a refusal that doesn't come
        self.failing: dict[str, str | BaseException] = {}  # the start of a call, or a part of an upload's name: how it fails
        self.refusing_sign_in: list[str] = []  # what the next calls with the master key are refused with
        self.during_upload: Callable[[], object] | None = None  # done once, while a file is being uploaded
        self.count = 0

    def add_bucket(self, name: str = "nn-records-abc123", **settings: Any) -> str:
        ordinary = {"bucketType": "allPrivate", "isFileLockEnabled": True, "defaultRetention": COMPLIANCE, "lifecycleRules": []}
        self.buckets[name] = {"bucketName": name, "bucketId": f"id-{name}", **ordinary, **settings}
        return name

    def add_version(self, name: str, content: bytes, action: str = "upload") -> dict[str, Any]:
        self.count += 1
        sha1 = hashlib.sha1(content).hexdigest()
        in_parts = "large" in name
        version = {
            "fileId": f"4_z{self.count:04}",
            "fileName": name,
            "action": action,
            "size": len(content),
            "contentSha1": "none" if in_parts else sha1,
            "fileInfo": {"large_file_sha1": sha1} if in_parts else {},
            "uploadTimestamp": int(CLOCK.timestamp() * 1000) + self.count,
        }
        if action == "hide":
            version |= {"size": 0, "contentSha1": None, "fileInfo": {}}
        self.versions.append(version)
        self.content[version["fileId"]] = content
        return version

    def uploads(self) -> list[str]:
        """The names that upload was asked for, in order."""
        return [call[-1] for call in self.calls if call[:2] == ["file", "upload"]]

    def _version(self, file_id: str) -> dict[str, Any]:
        found = [version for version in self.versions if version["fileId"] == file_id]
        if not found:
            raise Refused("ERROR: File not present (not_found)")
        return found[0]

    def answer(self, arguments: list[str], key_id: str, key: str) -> str:
        self.calls.append(arguments)
        for start, failure in self.failing.items():
            call = " ".join(arguments)
            if (
                call.startswith(start)
                or (key_id != MASTER_ID and f"storage key: {call}".startswith(start))
                or (arguments[:2] == ["file", "upload"] and start in arguments[-1])
            ):
                if arguments[:2] == ["file", "download"]:
                    Path(arguments[-1]).write_bytes(AGE_MAGIC)  # what a broken download leaves
                if isinstance(failure, BaseException):
                    raise failure
                raise Refused(f"ERROR: {failure}, signed in with {key_id} {key}")
        if key_id == MASTER_ID and key == MASTER_KEY:
            if self.refusing_sign_in:
                raise Refused(f"ERROR: {self.refusing_sign_in.pop(0)}, signed in with {key}")
            rights, bucket = ["*"], ""
        elif key_id in self.keys and self.keys[key_id][0] == key:
            _, rights, bucket = self.keys[key_id]
        else:
            raise Refused("ERROR: Invalid authorization token (bad_auth_token)")

        def need(right: str) -> None:
            if "*" not in rights and right not in rights and right not in self.wrong.get("not refused", []):
                raise Refused(f"ERROR: unauthorized for application key with capabilities '{','.join(rights)}' (unauthorized)")

        match arguments:
            case ["bucket", "list", "--json"]:
                need("listBuckets")
                return json.dumps([shown for name, shown in self.buckets.items() if bucket in ("", name)])
            case ["bucket", "create", "--file-lock-enabled", name, "allPrivate"]:
                need("writeBuckets")
                self.add_bucket(name, defaultRetention={"mode": None})
                return f"id-{name}\n"
            case ["bucket", "update", "--default-retention-mode", "compliance", "--default-retention-period", "90 days", name, "allPrivate"]:
                need("writeBucketRetentions")
                self.buckets[name]["defaultRetention"] = COMPLIANCE
                return "{}"
            case ["key", "create", "--bucket", name, "nn-records-upload", names]:
                need("writeKeys")
                new_id = f"0052key{len(self.keys)}"
                self.keys[new_id] = (f"K005storage{len(self.keys)}secret", names.split(","), name)
                return f"{new_id} {self.keys[new_id][0]}\n"
            case ["key", "delete", old_id]:
                need("deleteKeys")
                del self.keys[old_id]
                return f"{old_id}\n"
            case ["account", "get"]:
                buckets = [{"id": f"id-{bucket}", "name": bucket}] if bucket else None
                return json.dumps({"accountId": "0051", "allowed": {"capabilities": rights, "buckets": buckets, **self.wrong.get("allowed", {})}})
            case ["file", "upload", "--no-progress", "--sha1", sha1, name, path, file_name]:
                need("writeFiles")
                if self.during_upload:
                    meanwhile, self.during_upload = self.during_upload, None
                    meanwhile()
                content = Path(path).read_bytes()
                if hashlib.sha1(content).hexdigest() != sha1:
                    raise Refused("ERROR: Checksum did not match data received (bad_request)")
                if name not in self.buckets:
                    raise Refused("ERROR: Bucket not found")
                version = self.add_version(file_name, content)
                if "cut off" in self.wrong:
                    raise KeyboardInterrupt
                shown = version | self.wrong.get("upload", {})
                return f"URL by file name: https://f005.example/{file_name}\nURL by fileId: https://f005.example/{version['fileId']}\n{json.dumps(shown, indent=4)}\n"
            case ["file", "download", "--no-progress", url, path]:
                need("readFiles")
                Path(path).write_bytes(self.content[self._version(url.removeprefix("b2id://"))["fileId"]])
                return ""
            case ["file", "info", url]:
                need("readFiles")
                version = self._version(url.removeprefix("b2id://"))
                until = version["uploadTimestamp"] + 90 * DAY_MS
                return json.dumps(version | {"fileRetention": {"mode": "compliance", "retainUntilTimestamp": until, **self.wrong.get("retention", {})}})
            case ["delete-file-version", _, file_id]:
                need("deleteFiles")
                version = self._version(file_id)
                if "deleteFiles" not in self.wrong.get("not refused", []) and "lock" not in self.wrong:
                    raise Refused("ERROR: Access Denied (access_denied)")
                self.versions.remove(version)
                return "{}"
            case ["ls", "--json", "--recursive", "--versions", url]:
                need("listFiles")
                assert url.removeprefix("b2://").rstrip("/") in self.buckets
                listed = json.dumps(sorted(self.versions, key=lambda version: (version["fileName"], -version["uploadTimestamp"])), indent=4)
                return self.wrong["ls"](listed) if "ls" in self.wrong else listed
        raise AssertionError(f"the contract names no such call of b2: {arguments}")


class Mac:
    """The Mac's home folder, its programs and the user at its Terminal."""

    def __init__(self, root: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.home, self.temp = root / "home", root / "temp"
        self.public_key_file = root / "repo" / "records_public_key.txt"
        self.capsys = capsys
        for folder in (self.home, self.temp, self.public_key_file.parent):
            folder.mkdir()
        self.compressed_archives = self.home / "NN_records_from_ned-box"
        self.settings = self.home / ".config/nedsnodes"
        self.storage_key_file = self.settings / "records_cloud_copy_storage_key.json"
        self.new_public_key_file = self.settings / "records_cloud_copy_public_key.txt"
        self.list_file = self.home / ".local/state/nn-agents/records_cloud_copy_uploaded.jsonl"
        self.cloud = Backblaze()
        self.platform = "darwin"
        self.at_a_terminal = True
        self.clock = CLOCK
        self.answers: list[str | BaseException] = []  # what the user types at each question
        self.asked: list[str] = []
        self.shown: list[str] = []
        self.terminal_calls: list[str] = []
        self.waits: list[float] = []
        self.clipboard = ""
        self.messages: list[str] = []
        self.ned_box_is_off = False
        self.age_version = "v1.3.0"
        self.age_fails_for = b""  # age fails halfway through data that has this
        self.programs: list[str] = []
        self.missing_programs: set[str] = set()
        self.decrypted_to_disk = False
        self.violations: list[str] = []  # wrong calls: the command may catch the AssertionError and only exit 2

    # The files

    def compressed_archive(self, name: str, content: str) -> bytes:
        data = ZSTD_MAGIC + content.encode()
        path = self.compressed_archives / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return data

    def set_up(self) -> None:
        """What the user's two commands leave behind, made by storage_set_up itself, so that its file has the form that upload reads."""
        self.answers = [MASTER_ID, MASTER_KEY]
        assert self.run("storage_set_up")[0] == 0
        self.public_key_file.write_text(PUBLIC_KEYS[SECRET] + "\n")
        self.cloud.calls.clear()

    def uploaded_lines(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.list_file.read_text().splitlines()] if self.list_file.exists() else []

    def files(self) -> dict[str, bytes]:
        return {str(path.relative_to(self.home)): path.read_bytes() for path in self.home.rglob("*") if path.is_file()}

    # TERMINAL

    def _ask(self, prompt: str) -> str:
        self.asked.append(prompt)
        self.terminal_calls.append("ask")
        if not self.answers:
            self.violations.append(f"one question too many: {prompt}")
            raise EOFError
        answer = self.answers.pop(0)
        self.clipboard = "a key"
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def ask(self, prompt: str) -> str:
        return self._ask(prompt)

    def ask_hidden(self, prompt: str) -> str:
        self.terminal_calls.append("hidden")
        return self._ask(prompt)

    def show(self, text: str) -> None:
        self.shown.append(text)
        self.terminal_calls.append("show key" if SECRET in text else "show")

    def wait(self, seconds: float) -> None:
        self.waits.append(seconds)

    def is_terminal(self) -> bool:
        return self.at_a_terminal

    def clear(self) -> None:
        self.terminal_calls.append("clear")

    # RUN

    def _run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[Any]:
        try:
            return self._run_checked(command, options)
        except AssertionError as error:
            self.violations.append(str(error) or "a wrong call")
            raise

    def _run_checked(self, command: list[str], options: dict[str, Any]) -> subprocess.CompletedProcess[Any]:
        self.programs.append(command[0])
        storage_keys = [key for key, _, _ in self.cloud.keys.values()]
        for part in command:
            assert not any(key in part for key in (MASTER_KEY, *storage_keys)) and SECRET.lower()[:30] not in part.lower(), "a key is in a program's arguments"
        self._check_that_no_file_has_a_key()
        code, out, err = 0, b"", b""
        if command[0] in self.missing_programs:
            raise FileNotFoundError(command[0])
        try:
            match command[0]:
                case "age":
                    out, failed = self._age(command[1:], self._input(options), options)
                    code, err = (1, b"age: error: " + self._input(options)) if failed else (0, b"")
                case "age-keygen":
                    out, err = self._age_keygen(command[1:], self._input(options)), b"Public key: " + PUBLIC_KEYS[SECRET].encode()
                case "pbcopy":
                    assert self._input(options) == b"", "pbcopy with something in it"
                    self.clipboard = ""
                case "uvx":
                    environment = options["env"]
                    key_id, key = environment["B2_APPLICATION_KEY_ID"], environment["B2_APPLICATION_KEY"]
                    arguments = command[command.index("b2") + 1 :]
                    if arguments[:2] == ["file", "upload"]:
                        assert options["timeout"] <= 6 * 60 * 60
                        assert len(self.encrypted_files()) == (0 if "set_up_test/" in arguments[-1] else 1), "an encrypted file stays only while it is uploaded"
                    out = self.cloud.answer(arguments, key_id, key).encode()
                case "ssh":
                    assert "ned-box" in command and "--to maintenance_manager" in " ".join(command), "a message to somebody else"
                    if self.ned_box_is_off:
                        code, err = 255, b"ssh: connect to host ned-box: Operation timed out"
                    else:
                        self.messages.append(" ".join(command) + self._input(options).decode())
                case "zstd":
                    self._zstd(command[1:], self._input(options))
                case _:
                    raise AssertionError(f"the contract names no such program: {command}")
        except Refused as refusal:
            code, err = 1, str(refusal).encode()
        return self._finished(command, options, code, out, err)

    @staticmethod
    def _input(options: dict[str, Any]) -> bytes:
        given = options.get("input")
        if given is not None:
            return given.encode() if isinstance(given, str) else bytes(given)
        source = options.get("stdin")
        return source.read() if isinstance(source, io.IOBase) else b""

    @staticmethod
    def _finished(command: list[str], options: dict[str, Any], code: int, out: bytes, err: bytes) -> subprocess.CompletedProcess[Any]:
        target = options.get("stdout")
        if target not in (None, subprocess.PIPE, subprocess.DEVNULL):
            os.write(target if isinstance(target, int) else target.fileno(), out)
            out = b""
        is_text = any(options.get(name) for name in ("text", "encoding", "universal_newlines"))
        finished = subprocess.CompletedProcess(command, code, out.decode(errors="replace") if is_text else out, err.decode() if is_text else err)
        if options.get("check"):
            finished.check_returncode()
        return finished

    def _age(self, arguments: list[str], given: bytes, options: dict[str, Any]) -> tuple[bytes, bool]:
        """Return what age prints, and whether it fails."""
        if arguments == ["--version"]:
            return f"{self.age_version}\n".encode(), False
        values: dict[str, str] = {}
        flags, inputs = set(), []
        rest = [part for argument in arguments for part in (argument.split("=", 1) if argument.startswith("--") else [argument])]
        names = {"--recipient": "-r", "--recipients-file": "-R", "--identity": "-i", "--output": "-o", "--decrypt": "-d", "--encrypt": "-e"}
        while rest:
            argument = rest.pop(0)
            option = names.get(argument, argument)
            if option in ("-r", "-R", "-i", "-o"):
                values[option] = rest.pop(0)
            elif option.startswith("-") and option not in ("-", "--"):
                flags.add(option)
            elif option != "--":
                inputs.append(option)
        source = Path(inputs[0]).read_bytes() if inputs and inputs[0] != "-" else given
        if "-d" in flags:
            assert values["-i"] in ("-", "/dev/stdin"), "age gets a secret key on stdin"
            keys = [line.strip() for line in given.decode().splitlines() if line.strip() and not line.startswith("#")]
            result = unseal(source, keys[0]) if keys else None
            sink = options.get("stdout")
            number = sink if isinstance(sink, int) else sink.fileno() if sink is not None else -1
            self.decrypted_to_disk |= values.get("-o", "-") != "-" or (number >= 0 and stat.S_ISREG(os.fstat(number).st_mode))
        else:
            public_key = values.get("-r") or Path(values["-R"]).read_text().strip()
            assert public_key in PUBLIC_KEYS.values()
            result = seal(source, public_key)
        failed = result is None
        if result is not None and self.age_fails_for and self.age_fails_for in (result if "-d" in flags else source):
            result, failed = result[: len(result) // 2], True
        if values.get("-o", "-") != "-":
            Path(values["-o"]).write_bytes(result or b"")
            return b"", failed
        return result or b"", failed

    @staticmethod
    def _zstd(arguments: list[str], given: bytes) -> None:
        if arguments == ["--version"]:
            return
        assert any(argument in ("-t", "-tq", "-qt", "--test") for argument in arguments), f"the contract names no such call of zstd: {arguments}"
        paths = [argument for argument in arguments if not argument.startswith("-")]
        data = Path(paths[0]).read_bytes() if paths else given
        if not (data.startswith(ZSTD_MAGIC) and data.endswith(ZSTD_END)):
            raise Refused("zstd: premature end")

    def _age_keygen(self, arguments: list[str], given: bytes) -> bytes:
        if arguments == ["--version"]:
            return f"{self.age_version}\n".encode()
        if "-y" in arguments:
            secret = given.decode().strip()
            if secret not in PUBLIC_KEYS:
                raise Refused(f"age-keygen: error: malformed secret key: {secret}")
            return PUBLIC_KEYS[secret].encode() + b"\n"
        assert arguments == ["-pq"], "a post-quantum key, which goes to no file"
        return f"# created: 2026-12-29T05:00:00Z\n# public key: {PUBLIC_KEYS[SECRET]}\n{SECRET}\n".encode()

    # One run

    def encrypted_files(self) -> list[Path]:
        paths = [path for top in (self.home, self.temp) for path in top.rglob("*") if path.is_file() and "Downloads" not in path.parts]
        return [path for path in paths if path.read_bytes().startswith(AGE_MAGIC)]

    def _check_that_no_file_has_a_key(self) -> None:
        storage_keys = [key for key, _, _ in self.cloud.keys.values()]
        for top in (self.home, self.temp):
            for path in top.rglob("*"):
                if not path.is_file():
                    continue
                content = path.read_bytes().lower()
                assert MASTER_KEY.lower().encode() not in content and SECRET.lower().encode() not in content, f"a key is in {path}"
                assert path == self.storage_key_file or not any(key.lower().encode() in content for key in storage_keys), f"the storage key is in {path}"

    def run(self, *argv: str) -> tuple[int, dict[str, Any]]:
        for record in (self.asked, self.shown, self.terminal_calls, self.waits, self.programs, self.messages):
            record.clear()
        compressed_archives = {name: content for name, content in self.files().items() if name.startswith(self.compressed_archives.name)}
        keys = [MASTER_KEY, SECRET, OTHER_SECRET]
        code = run_records_cloud_copy_cli(
            list(argv),
            home=self.home,
            run=self._run,
            now=lambda: self.clock,
            platform=lambda: self.platform,
            terminal=self,
            public_key_file=self.public_key_file,
        )
        out, err = self.capsys.readouterr()
        output = read_command_output("records_cloud_copy", code, out, err)
        printed = (out + err + "".join(self.asked)).lower()
        on_terminal = "".join(self.shown).lower()
        keys += [key for key, _, _ in self.cloud.keys.values()]
        assert not any(key.lower() in printed for key in keys), "a key was printed"
        assert not any(key.lower() in on_terminal for key in keys if key != SECRET or argv[0] != "encryption_key_make"), "a key was shown"
        self._check_what_is_left(compressed_archives)
        words = LAST_WORDS.get(output["output_state"])
        if words:
            assert self.shown[-1].strip().rstrip(".").endswith(words)
        assert [text for text in LAST_WORDS.values() if text in "".join(self.shown[-1:])] == ([words] if words else [])
        if code == 2:
            assert output["output_state"] == "error" and output["reasons"]
        assert datetime.fromisoformat(output["time"]) == self.clock
        if argv == ("upload",):
            assert out.count("\n") == 1
        return code, output

    def upload_beside_another(self) -> tuple[int, dict[str, Any], list[list[str]]]:
        """Run upload while another one runs. Return also the programs that it started, none of which gets an answer."""
        started: list[list[str]] = []

        def run(command: list[str], **_: Any) -> subprocess.CompletedProcess[Any]:
            started.append(command)
            raise FileNotFoundError(command[0])

        code = run_records_cloud_copy_cli(
            ["upload"],
            home=self.home,
            run=run,
            now=lambda: self.clock,
            platform=lambda: self.platform,
            terminal=self,
            public_key_file=self.public_key_file,
        )
        return code, read_command_output("records_cloud_copy", code, *self.capsys.readouterr()), started

    def _check_what_is_left(self, compressed_archives: dict[str, bytes]) -> None:
        assert not self.violations, self.violations
        self._check_that_no_file_has_a_key()
        assert not self.encrypted_files(), "an encrypted file was left"
        assert compressed_archives.items() <= self.files().items(), "a compressed archive was changed or deleted"
        for path in (self.storage_key_file, self.new_public_key_file, self.list_file):
            assert not path.exists() or stat.S_IMODE(path.stat().st_mode) & 0o077 == 0, f"others can read {path}"

    def stop_with_ctrl_c(self, *argv: str) -> None:
        """Run a command that the user stops. Whether it raises or returns isn't promised."""
        compressed_archives = {name: content for name, content in self.files().items() if name.startswith(self.compressed_archives.name)}
        self.programs.clear()
        self.shown.clear()
        with suppress(KeyboardInterrupt):
            run_records_cloud_copy_cli(
                list(argv),
                home=self.home,
                run=self._run,
                now=lambda: self.clock,
                platform=lambda: self.platform,
                terminal=self,
                public_key_file=self.public_key_file,
            )
        self.capsys.readouterr()
        self._check_what_is_left(compressed_archives)
        assert not any(words in "".join(self.shown[-1:]) for words in LAST_WORDS.values())
