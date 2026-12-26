"""A made-up ned-box and a made-up Mac for the tests of the requests to the Mac.

No test may reach the user's Mac or run the real open program, which exists on Linux too. So every run of a ned-box command
gets a fake ssh, and every run of the forced command through Mac.program() gets a fake open and a fake launchctl, even where
nothing should be sent or opened. A test that runs the forced command's own file has the real programs in it, so it may send
only wake agy.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from nn.identity_and_security.mac_requests import mac_request_from_ned_box_forced_command as forced_command

FORCED_COMMAND_PATH = Path(forced_command.__file__)
DESTINATION = "login@mac.example"
DOC_ID = "aB3_-" * 8
DOC_URL = f"https://docs.google.com/document/d/{DOC_ID}"
REFUSAL_START = "mac-request-from-ned-box-forced-command: "


@dataclass(frozen=True)
class Command:
    name: str
    good_argument: str
    request: str
    acknowledgement: str
    done: str
    not_confirmed: str


WAKE = Command("mac_agent_wake", "agy", "wake agy", "nn-wake-ack agy", "woken", "not_woken")
OPEN = Command("open_doc_on_mac", DOC_URL, f"open {DOC_ID}", f"nn-open-ack {DOC_ID}", "opened", "not_opened")


def write_program(path: Path, script: str) -> None:
    path.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
    path.chmod(0o755)


def files_under(folder: Path) -> dict[str, bytes | None]:
    """Every path under FOLDER, with a file's content, to compare before and after a run."""
    return {str(path.relative_to(folder)): path.read_bytes() if path.is_file() else None for path in folder.rglob("*")}


def log_time(**ago: float) -> str:
    return (datetime.now(UTC) - timedelta(**ago)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def assert_promises_no_retry(reasons: list[str]) -> None:
    """For the commands that nothing retries: open_doc_on_mac and open_nn_leader_on_mac."""
    text = " ".join(reasons)
    assert "mac_agent_wake" not in text
    assert "retries" not in re.sub("nothing retries", "", text, flags=re.IGNORECASE)


def who_is_to_be_told(text: str) -> list[str]:
    """Whom TEXT says to tell. "Can't tell whether" names no one."""
    verbs = r"\b(?:tell|ask|notify|inform|alert|message|report (?:it |this )?to)"
    return re.findall(rf"{verbs} (the user|nn-leader|\w+_manager)", text, flags=re.IGNORECASE)


class NedBox:
    """A made-up ned-box: its HOME, and a fake ssh that notes how it was called and then runs a shell script."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.home = folder / "ned-box-home"
        self.config = self.home / ".config" / "nn-agents" / "nn-agents.json"
        self.key = self.home / ".ssh" / "id_ed25519_mac_side_action"
        self.ssh = folder / "fake-ssh"
        self.requests_file = folder / "requests-sent"
        self.ssh_arguments_file = folder / "ssh-arguments"
        self.ssh_stdin_file = folder / "ssh-stdin"
        self.config.parent.mkdir(parents=True)
        self.config.write_text(json.dumps({"mac_ssh_destination": DESTINATION}), encoding="utf-8")
        self.key.parent.mkdir()
        self.key.write_text("a made-up key\n", encoding="utf-8")
        self.answer_with("exit 255")

    def answer_with(self, script: str) -> None:
        requests, arguments, stdin = (shlex.quote(str(path)) for path in (self.requests_file, self.ssh_arguments_file, self.ssh_stdin_file))
        note = f'printf "%s\\n" "$@" > {arguments}\ncat > {stdin}\nfor last; do :; done\nprintf "%s\\n" "$last" >> {requests}'
        write_program(self.ssh, f"{note}\n{script}")

    def answer_from(self, mac: Mac) -> None:
        self.answer_with(f'SSH_ORIGINAL_COMMAND="$last" HOME={shlex.quote(str(mac.home))} exec {shlex.join(mac.program())}')

    def requests_sent(self) -> list[str]:
        return self.requests_file.read_text(encoding="utf-8").splitlines() if self.requests_file.exists() else []

    def environment(self, **changes: str) -> dict[str, str]:
        return {"PATH": os.environ["PATH"], "HOME": str(self.home), "NN_MAC_SSH_PROGRAM": str(self.ssh), **changes}

    def run_raw(self, command: Command, *arguments: str | bytes, time_limit: float | None = None, **environment: str) -> subprocess.CompletedProcess[bytes]:
        start = ["-m", f"nn.identity_and_security.mac_requests.{command.name}"]
        if time_limit is not None:
            package = "nn.identity_and_security.mac_requests"
            start = [
                "-c",
                f"import sys\nfrom {package} import mac_agent_wake, {command.name}\nmac_agent_wake.SSH_TIMEOUT_SECONDS = {time_limit}\nsys.exit({command.name}.main())",
            ]
        return subprocess.run(
            [sys.executable, *start, *arguments],
            check=False,
            capture_output=True,
            timeout=60,
            env=self.environment(**environment),
            input=b"input that is not for ssh\n",
        )

    def run(self, command: Command, *arguments: str | bytes, time_limit: float | None = None, **environment: str) -> tuple[int, dict, str]:
        """Return (exit code, the JSON on stdout, stderr)."""
        result = self.run_raw(command, *arguments, time_limit=time_limit, **environment)
        stderr = result.stderr.decode(errors="replace")
        assert result.stdout, f"exit {result.returncode} and no JSON; stderr: {stderr}"
        given = json.loads(result.stdout)
        reasons = given["reasons"]
        assert reasons or (given.get("dry_run") and given["output_state"] == "opened")
        if given["output_state"] in ("not_woken", "not_opened"):
            assert "nn-leader" in who_is_to_be_told(" ".join(reasons))
        if given["output_state"] == "not_opened":
            assert "give the user the link" in " ".join(reasons)
        if command is OPEN:
            assert_promises_no_retry(reasons)
        return result.returncode, given, stderr


class Mac:
    """A made-up Mac: its HOME, and the forced command with a fake open that notes how it was called and then runs a shell script."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.home = folder / "mac-home"
        self.home.mkdir()
        self.log = self.home / ".claude" / "mac-window-opened-for-ned-box.log"
        self.wake_folder = self.home / ".local" / "state" / "nn-agents" / "wake"
        self.open_program = folder / "fake-open"
        self.open_calls_file = folder / "open-calls"
        self.open_timeout: float | None = None
        self.open_with("exit 0")
        self.launchctl_program = folder / "fake-launchctl"
        self.launchctl_calls_file = folder / "launchctl-calls"
        self.leader_answers = self.home / ".local" / "state" / "nn-agents" / "nn-leader-open.jsonl"
        self.leader_timeout = 5.0
        self.launchctl_with("exit 0")

    def launchctl_with(self, script: str) -> None:
        calls = shlex.quote(str(self.launchctl_calls_file))
        write_program(self.launchctl_program, f'printf "%s\\n" "$@" "end of call" >> {calls}\n{script}')

    def answer_leader(self, line: str, after: float = 0) -> None:
        """Let the job add LINE to its answers, AFTER seconds from when launchctl starts it."""
        file = shlex.quote(str(self.leader_answers))
        add = f"mkdir -p \"$(dirname {file})\"; printf '%s\\n' {shlex.quote(line)} >> {file}"
        self.launchctl_with(f"(sleep {after}; {add}) >/dev/null 2>&1 &" if after else add)

    def launchctl_calls(self) -> list[list[str]]:
        text = self.launchctl_calls_file.read_text(encoding="utf-8") if self.launchctl_calls_file.exists() else ""
        return [call.splitlines() for call in text.split("end of call\n")[:-1]]

    def open_with(self, script: str) -> None:
        calls = shlex.quote(str(self.open_calls_file))
        write_program(self.open_program, f'printf "%s\\n" "$@" "end of call" >> {calls}\n{script}')

    def open_calls(self) -> list[list[str]]:
        text = self.open_calls_file.read_text(encoding="utf-8") if self.open_calls_file.exists() else ""
        return [call.splitlines() for call in text.split("end of call\n")[:-1]]

    def program(self, python: str = sys.executable) -> list[str]:
        """The command line that runs the forced command with the fake open and the fake launchctl."""
        runner = self.folder / "run_forced_command.py"
        timeout = "" if self.open_timeout is None else f"module.OPEN_TIMEOUT_SECONDS = {self.open_timeout}\n"
        runner.write_text(
            "import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('forced_command', {str(FORCED_COMMAND_PATH)!r})\n"
            "module = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(module)\n"
            f"module.OPEN_PROGRAM = {str(self.open_program)!r}\n{timeout}"
            f"module.LAUNCHCTL_PROGRAM = {str(self.launchctl_program)!r}\n"
            f"module.OPEN_NN_LEADER_TIMEOUT_SECONDS = {self.leader_timeout}\n"
            "sys.exit(module.main())\n",
            encoding="utf-8",
        )
        return [python, "-I", "-B", str(runner)]

    def run(self, request: str | None, program: list[str] | None = None, before_start: Callable[[], None] | None = None) -> subprocess.CompletedProcess[str]:
        """Run the forced command as sshd would. REQUEST None leaves SSH_ORIGINAL_COMMAND unset."""
        environment = {"PATH": os.environ["PATH"], "HOME": str(self.home)}
        if request is not None:
            environment["SSH_ORIGINAL_COMMAND"] = request
        return subprocess.run(
            program or self.program(),
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
            env=environment,
            preexec_fn=before_start,
            stdin=subprocess.DEVNULL,
        )

    def log_lines(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.is_file() else []

    def outcomes(self) -> list[str]:
        return [line.split(" ")[1] for line in self.log_lines()]

    def write_log(self, text: str | bytes) -> None:
        self.log.parent.mkdir(exist_ok=True)
        self.log.write_bytes(text.encode() if isinstance(text, str) else text)

    def wake_files(self) -> dict[str, str]:
        return {path.name: path.read_text(encoding="utf-8") for path in self.wake_folder.iterdir()} if self.wake_folder.is_dir() else {}
