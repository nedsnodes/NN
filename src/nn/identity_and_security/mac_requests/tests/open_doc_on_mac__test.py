"""Tests for the open request, on both ends. None may run the real OPEN_PROGRAM: ned-box has a /usr/bin/open too."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from nn.identity_and_security.mac_requests import mac_agent_wake, open_doc_on_mac
from nn.identity_and_security.mac_requests import mac_request_from_ned_box_forced_command as forced_command

DOC_ID = "aB3_-" * 8
DOC = f"https://docs.google.com/document/d/{DOC_ID}"
LOG_UNDER_HOME = Path(".claude") / "mac-window-opened-for-ned-box.log"
GOOD_URLS = [DOC_ID, DOC, f"{DOC}/edit", f"{DOC}/edit?tab=t.0#heading=h.abc123", f"{DOC}?usp=sharing", DOC.replace("/d/", "/u/1/d/")]
BAD_IDS = [
    "",
    "short",
    "a" * 101,
    f"{DOC_ID}\n",
    f"{DOC_ID} {DOC_ID}",
    f" {DOC_ID}",
    f"-a {DOC_ID}",
    f"{DOC_ID}/export",
    f"{DOC_ID}?x=1",
    f"{DOC_ID}#x",
    f"{DOC_ID};true",
    f"../{DOC_ID}",
    "é" * 30,
]
BAD_URLS = [
    DOC.replace("https", "http"),
    DOC.replace("google.com", "google.com.evil.example"),
    DOC.replace("docs.", "x@docs."),
    DOC.replace("document", "spreadsheets"),
    "file:///etc/passwd",
    f"x{DOC}",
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
    log = home / LOG_UNDER_HOME
    opened = home / "opened"
    return result, log.read_text() if log.is_file() else "", opened.read_text().splitlines() if opened.exists() else []


def _send(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, url: str, ssh_body: str, *options: str) -> tuple[int, dict, bool]:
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
    code = open_doc_on_mac.main([*options, url], out=out, err=io.StringIO())
    return code, json.loads(out.getvalue()), (tmp_path / "ssh-ran").exists()


def test_an_id_is_logged_then_opened_as_a_link_the_mac_builds(program: Path) -> None:
    result, log, opened = _run_forced_command(program, f"open {DOC_ID}")
    assert (result.returncode, opened) == (0, ["-a", "Brave Browser", f"{DOC}/edit"]), result.stderr
    assert result.stdout.splitlines() == [f"{forced_command.OPEN_ACK} {DOC_ID}"]
    assert log.index(" accepted ") < log.index(" opened ")


@pytest.mark.parametrize("request_text", ["open", f"OPEN {DOC_ID}", f"open\t{DOC_ID}", *(f"open {bad}" for bad in [*BAD_IDS, *BAD_URLS, DOC])])
def test_anything_but_open_and_an_id_is_refused_and_logged(program: Path, request_text: str) -> None:
    result, log, opened = _run_forced_command(program, request_text)
    assert (result.returncode, opened) == (forced_command.EXIT_REFUSED, [])
    assert " refused " in log and "nothing was done, because" in result.stderr


@pytest.mark.parametrize("url", [*BAD_IDS, *BAD_URLS])
def test_ned_box_sends_nothing_for_a_bad_link(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    code, sent, ssh_ran = _send(monkeypatch, tmp_path, url, "exit 0")
    assert (code, sent["output_state"], ssh_ran) == (1, "refused", False)


@pytest.mark.parametrize(("minutes_ago", "outcome", "opens"), [(59, "accepted", False), (61, "accepted", True), (1, "refused", True)])
def test_only_opens_accepted_within_the_hour_count_toward_the_limit(program: Path, tmp_path: Path, minutes_ago: int, outcome: str, opens: bool) -> None:
    log_path = tmp_path / LOG_UNDER_HOME
    log_path.parent.mkdir()
    stamp = forced_command.utc_stamp(timedelta(minutes=minutes_ago))
    log_path.write_text(f"{stamp} {outcome} 'open {DOC_ID}'\n" * forced_command.MAXIMUM_OPENS_PER_HOUR)
    result, _, opened = _run_forced_command(program, f"open {DOC_ID}")
    assert (result.returncode, bool(opened)) == ((0, True) if opens else (forced_command.EXIT_REFUSED, False))
    assert opens or ("give the user the link" in result.stderr and "Send exactly" not in result.stderr)
    assert _run_forced_command(program, "wake agy")[0].returncode == 0


def test_the_limit_stops_a_looping_agent(program: Path) -> None:
    codes = [_run_forced_command(program, f"open {DOC_ID}")[0].returncode for _ in range(forced_command.MAXIMUM_OPENS_PER_HOUR + 2)]
    assert codes == [0] * forced_command.MAXIMUM_OPENS_PER_HOUR + [forced_command.EXIT_REFUSED] * 2


def test_an_open_that_cannot_be_logged_opens_nothing(program: Path, tmp_path: Path) -> None:
    (tmp_path / LOG_UNDER_HOME.parent).write_text("a file where the log's directory belongs")
    result, _, opened = _run_forced_command(program, f"open {DOC_ID}")
    assert (result.returncode != 0, opened) == (True, [])


@pytest.mark.parametrize("url", GOOD_URLS)
def test_a_link_travels_as_its_id_to_the_forced_command_and_back(program: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    play_sshd = f'SSH_ORIGINAL_COMMAND="$last" HOME="{tmp_path}" exec "{sys.executable}" -I "{program}"'
    code, result, _ = _send(monkeypatch, tmp_path, url, play_sshd)
    assert (code, result["output_state"], result["request"]) == (0, "opened", f"open {DOC_ID}"), result
    assert (tmp_path / "opened").read_text().splitlines() == ["-a", "Brave Browser", f"{DOC}/edit"]
    (tmp_path / "open-fails").touch()
    code, result, _ = _send(monkeypatch, tmp_path, url, play_sshd)
    assert (code, result["output_state"]) == (2, "not_opened")
    assert any("no application" in reason for reason in result["reasons"])


@pytest.mark.parametrize(
    ("body", "code", "state", "needle"),
    [
        ("echo 'No route to host' >&2; exit 255", 2, "not_opened", "the doc was not opened"),
        # What a Mac whose ~/NN predates this request answers.
        ("echo 'mac-request-from-ned-box-forced-command: nothing was done, because' >&2; exit 2", 1, "refused", "nothing was done"),
        ("exit 0", 2, "not_opened", "the doc may not have opened"),
    ],
)
def test_each_failure_has_its_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str, code: int, state: str, needle: str) -> None:
    got, result, _ = _send(monkeypatch, tmp_path, DOC, body)
    assert (got, result["output_state"]) == (code, state)
    assert any(needle in reason for reason in result["reasons"])
    assert state == "refused" or "give the user the link" in result["reasons"][-1]
    assert "if you ran this by hand" not in " ".join(result["reasons"])


def test_an_unexpected_exception_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_url: str, _dry_run: bool) -> dict:
        raise RuntimeError("boom")

    monkeypatch.setattr(open_doc_on_mac, "open_doc", boom)
    code, result, _ = _send(monkeypatch, tmp_path, DOC, "exit 0")
    assert (code, result["output_state"]) == (2, "error")


@pytest.mark.parametrize(
    ("url", "code", "state", "planned"),
    [(DOC, 0, "opened", [f"send 'open {DOC_ID}' to the Mac"]), ("file:///etc/passwd", 1, "refused", [])],
)
def test_a_dry_run_says_so_and_sends_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, url: str, code: int, state: str, planned: list[str]) -> None:
    got, result, ssh_ran = _send(monkeypatch, tmp_path, url, "exit 0", "--dry-run")
    assert (got, result["output_state"], ssh_ran) == (code, state, False)
    assert (result["dry_run"], result["changed"], result["planned_actions"]) == (True, bool(planned), planned)


def test_bad_usage_exits_2_with_nothing_on_stdout() -> None:
    out, err = io.StringIO(), io.StringIO()
    assert (open_doc_on_mac.main([], out=out, err=err), out.getvalue()) == (2, "")
    assert err.getvalue().startswith("open_doc_on_mac: usage:")


def test_open_runs_under_the_macs_python_3_9(program: Path) -> None:
    python39 = subprocess.run(["uv", "python", "find", "3.9"], check=False, capture_output=True, text=True).stdout.strip()
    if not python39:
        pytest.skip("no Python 3.9 installed (uv python install 3.9)")
    result, _, opened = _run_forced_command(program, f"open {DOC_ID}", python=python39)
    assert (result.returncode, opened) == (0, ["-a", "Brave Browser", f"{DOC}/edit"]), result.stderr
