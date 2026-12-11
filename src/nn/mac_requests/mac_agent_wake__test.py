from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from nn.mac_requests import mac_agent_wake
from nn.mac_requests import mac_request_from_ned_box_forced_command as forced_command

FORCED_COMMAND_PATH = Path(forced_command.__file__)


def _stub_ssh(tmp_path: Path, body: str = "exit 0", play_sshd: bool = False) -> tuple[Path, Path]:
    """An ssh stand-in that records its arguments, then runs BODY, or plays sshd by running the real forced command."""
    record = tmp_path / "ssh-arguments.json"
    lines = ["#!/bin/sh", f"""python3 -c 'import json,sys; json.dump(sys.argv[1:], open("{record}","w"))' "$@" """]
    if play_sshd:
        lines.append("for last; do :; done")
        lines.append(f'SSH_ORIGINAL_COMMAND="$last" HOME="{tmp_path}" exec "{sys.executable}" -I "{FORCED_COMMAND_PATH}"')
    else:
        lines.append(body)
    stub = tmp_path / "ssh-stub"
    stub.write_text("\n".join(lines) + "\n", encoding="utf-8")
    stub.chmod(0o755)
    return stub, record


def _run(arguments: list[str], monkeypatch: pytest.MonkeyPatch, stub: Path) -> tuple[int, str, str]:
    monkeypatch.setenv("NN_MAC_SSH_PROGRAM", str(stub))
    monkeypatch.delenv("NN_MAC_SSH_DESTINATION", raising=False)
    out, err = io.StringIO(), io.StringIO()
    code = mac_agent_wake.main(arguments, out=out, err=err)
    return code, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("agent", ["agy", "nn-leader"])
def test_a_wake_travels_as_one_argument_and_the_mac_writes_that_agents_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, agent: str) -> None:
    stub, record = _stub_ssh(tmp_path, play_sshd=True)
    code, out, err = _run([agent], monkeypatch, stub)
    assert code == 0, err
    sent = json.loads(record.read_text(encoding="utf-8"))
    assert sent[-3:] == ["--", "el@edwards-macbook-air.local", f"wake {agent}"]
    assert sent[1].endswith("/.ssh/id_ed25519_mac_side_action") and "BatchMode=yes" in sent and "IdentitiesOnly=yes" in sent
    assert [path.name for path in (tmp_path / ".local/state/nn-agents/wake").iterdir()] == [agent]
    assert f"woke {agent}" in out


@pytest.mark.parametrize("arguments", [[], ["agy", "nn-leader"]])
def test_bad_usage_sends_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arguments: list[str]) -> None:
    stub, record = _stub_ssh(tmp_path)
    code, _, err = _run(arguments, monkeypatch, stub)
    assert (code, record.exists()) == (2, False)
    assert "usage:" in err


@pytest.mark.parametrize("name", ["codex", "../agy", "agy;true", "-agy", "a b", "AGY"])
def test_a_name_the_mac_would_refuse_is_refused_here_and_nothing_is_sent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    stub, record = _stub_ssh(tmp_path)
    code, _, err = _run([name], monkeypatch, stub)
    assert (code, record.exists()) == (2, False)
    assert "no request was sent, because" in err


@pytest.mark.parametrize(
    ("body", "code", "needle"),
    [
        ("echo 'ssh: connect to host: No route to host' >&2; exit 255", 1, "couldn't reach the Mac"),
        ("echo 'el@mac: Permission denied (publickey).' >&2; exit 255", 1, "refused the key"),
        ("echo 'Host key verification failed.' >&2; exit 255", 1, "host key"),
        ("echo 'could not be written' >&2; exit 6", 1, "could not be written"),
        ("echo 'no agent was woken, because' >&2; exit 2", 2, "no agent was woken"),
    ],
)
def test_each_failure_exits_as_documented_and_says_why(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str, code: int, needle: str) -> None:
    stub, _ = _stub_ssh(tmp_path, body)
    got, _, err = _run(["agy"], monkeypatch, stub)
    assert got == code
    assert needle in err


def test_a_mac_that_does_not_answer_in_time_is_not_woken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stub, _ = _stub_ssh(tmp_path, "sleep 5")
    monkeypatch.setattr(mac_agent_wake, "SSH_TIMEOUT_SECONDS", 0.3)
    code, _, err = _run(["agy"], monkeypatch, stub)
    assert code == 1
    assert "may not have been woken" in err


def test_an_ssh_that_cannot_run_is_not_woken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    code, _, err = _run(["agy"], monkeypatch, tmp_path / "no-such-ssh")
    assert code == 1
    assert "couldn't run" in err
