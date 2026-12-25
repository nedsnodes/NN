"""Tests for the open request, on both ends. None may run the real OPEN_PROGRAM: ned-box has a /usr/bin/open too."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from nn.identity_and_security.mac_requests import mac_agent_wake, mac_doc_open
from nn.identity_and_security.mac_requests import mac_request_from_ned_box_forced_command as forced_command

DOC = "https://docs.google.com/document/d/" + "aB3_-" * 8
GOOD_URLS = [DOC, f"{DOC}/edit", f"{DOC}/edit?tab=t.0", f"{DOC}/edit#heading=h.abc123", f"{DOC}/edit?tab=t.x1#heading=h.abc123"]
BAD_URLS = [
    "",
    f"{DOC}\n",
    f"{DOC} {DOC}",
    f" {DOC}",
    f"-a Terminal {DOC}",
    "-a",
    DOC.replace("https", "http"),
    DOC.replace("google.com", "google.com.evil.example"),
    DOC.replace("docs.", "x@docs."),
    DOC.replace("document", "spreadsheets"),
    f"{DOC}/export?format=docx",
    f"{DOC}/edit?usp=sharing",
    f"{DOC}/../../../x",
    f"{DOC};true",
    "https://docs.google.com/document/d/short",
    "file:///etc/passwd",
]


@pytest.fixture
def program(tmp_path: Path) -> Path:
    """The forced command with a stand-in for OPEN_PROGRAM, which records its arguments and runs open-body."""
    opener = tmp_path / "opener"
    opener.write_text(f"""#!/bin/sh
for a; do printf '%s\\n' "$a"; done > "{tmp_path}/opened"
[ ! -f "{tmp_path}/open-fails" ] || {{ echo 'no application' >&2; exit 1; }}
""")
    opener.chmod(0o755)
    source = Path(forced_command.__file__).read_text(encoding="utf-8")
    line = 'OPEN_PROGRAM = "/usr/bin/open"\n'
    assert source.count(line) == 1
    copy = tmp_path / "forced_command_copy.py"
    copy.write_text(source.replace(line, f"OPEN_PROGRAM = {str(opener)!r}\n"), encoding="utf-8")
    return copy


def _run_forced_command(program: Path, request: str, python: str = sys.executable) -> tuple[subprocess.CompletedProcess, str, list[str]]:
    """Run it as sshd would; return (result, request log, the opener's arguments)."""
    home = program.parent
    environment = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home), "SSH_ORIGINAL_COMMAND": request}
    result = subprocess.run([python, "-I", str(program)], check=False, capture_output=True, text=True, env=environment)
    log = home / ".claude" / "mac-window-opened-for-ned-box.log"
    opened = home / "opened"
    return result, log.read_text() if log.is_file() else "", opened.read_text().splitlines() if opened.exists() else []


def _send(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, url: str, ssh_body: str) -> tuple[int, dict, bool]:
    """Run the ned-box CLI with an ssh stand-in; return (exit code, JSON, whether ssh ran)."""
    stub = tmp_path / "ssh-stub"
    stub.write_text(f'#!/bin/sh\ntouch "{tmp_path}/ssh-ran"\nfor last; do :; done\n{ssh_body}\n', encoding="utf-8")
    stub.chmod(0o755)
    (tmp_path / "config.json").write_text('{"mac_ssh_destination": "login@mac.example"}')
    (tmp_path / "key").write_text("a private key\n")
    monkeypatch.setattr(mac_agent_wake, "AGENTS_CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(mac_agent_wake, "MAC_SIDE_ACTION_KEY", tmp_path / "key")
    monkeypatch.setenv("NN_MAC_SSH_PROGRAM", str(stub))
    out = io.StringIO()
    code = mac_doc_open.main([url], out=out, err=io.StringIO())
    return code, json.loads(out.getvalue()), (tmp_path / "ssh-ran").exists()


@pytest.mark.parametrize("url", GOOD_URLS)
def test_a_doc_link_is_logged_then_opened_as_one_argument(program: Path, url: str) -> None:
    result, log, opened = _run_forced_command(program, f"open {url}")
    assert (result.returncode, opened) == (0, [url]), result.stderr
    assert result.stdout.splitlines() == [f"{forced_command.OPEN_ACK} {url}"]
    assert log.index(" accepted ") < log.index(" opened ")


@pytest.mark.parametrize("url", BAD_URLS)
def test_any_other_link_is_refused_on_both_ends(program: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    result, log, opened = _run_forced_command(program, f"open {url}")
    assert (result.returncode, opened) == (forced_command.EXIT_REFUSED, [])
    assert " refused " in log and "nothing was done, because" in result.stderr
    code, sent, ssh_ran = _send(monkeypatch, tmp_path, url, "exit 0")
    assert (code, sent["output_state"], ssh_ran) == (1, "refused", False)


@pytest.mark.parametrize("request_text", ["open", f"OPEN {DOC}", f"open\t{DOC}", f"opens {DOC}"])
def test_a_malformed_open_is_refused(program: Path, request_text: str) -> None:
    result, _, opened = _run_forced_command(program, request_text)
    assert (result.returncode, opened) == (forced_command.EXIT_REFUSED, [])


def test_an_open_that_cannot_be_logged_opens_nothing(program: Path, tmp_path: Path) -> None:
    (tmp_path / ".claude" / "mac-window-opened-for-ned-box.log").mkdir(parents=True)
    result, _, opened = _run_forced_command(program, f"open {DOC}")
    assert (result.returncode, opened) == (forced_command.EXIT_LOG_UNWRITABLE, [])


def test_a_link_travels_to_the_forced_command_and_back(program: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    play_sshd = f'SSH_ORIGINAL_COMMAND="$last" HOME="{tmp_path}" exec "{sys.executable}" -I "{program}"'
    code, result, _ = _send(monkeypatch, tmp_path, GOOD_URLS[-1], play_sshd)
    assert (code, result["output_state"]) == (0, "opened"), result
    assert (tmp_path / "opened").read_text().splitlines() == [GOOD_URLS[-1]]
    (tmp_path / "open-fails").touch()
    code, result, _ = _send(monkeypatch, tmp_path, DOC, play_sshd)
    assert (code, result["output_state"]) == (2, "not_opened")
    assert any("no application" in reason for reason in result["reasons"])


@pytest.mark.parametrize(
    ("body", "code", "state", "needle"),
    [
        ("echo 'No route to host' >&2; exit 255", 2, "not_opened", "the doc was not opened"),
        # What a Mac whose ~/NN predates this request answers.
        ("echo 'nothing was done, because' >&2; exit 2", 1, "refused", "nothing was done"),
        ("exit 0", 2, "not_opened", "the doc may not have opened"),
    ],
)
def test_each_failure_has_its_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str, code: int, state: str, needle: str) -> None:
    got, result, _ = _send(monkeypatch, tmp_path, DOC, body)
    assert (got, result["output_state"]) == (code, state)
    assert any(needle in reason for reason in result["reasons"])


def test_an_unexpected_exception_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_url: str) -> dict:
        raise RuntimeError("boom")

    monkeypatch.setattr(mac_doc_open, "open_doc_on_mac", boom)
    code, result, _ = _send(monkeypatch, tmp_path, DOC, "exit 0")
    assert (code, result["output_state"]) == (2, "error")


def test_bad_usage_exits_2_with_nothing_on_stdout() -> None:
    out, err = io.StringIO(), io.StringIO()
    assert (mac_doc_open.main([], out=out, err=err), out.getvalue()) == (2, "")
    assert err.getvalue().startswith("mac_doc_open: usage:")


def test_open_runs_under_the_macs_python_3_9(program: Path) -> None:
    python39 = subprocess.run(["uv", "python", "find", "3.9"], check=False, capture_output=True, text=True).stdout.strip()
    if not python39:
        pytest.skip("no Python 3.9 installed (uv python install 3.9)")
    result, _, opened = _run_forced_command(program, f"open {DOC}", python=python39)
    assert (result.returncode, opened) == (0, [DOC]), result.stderr
