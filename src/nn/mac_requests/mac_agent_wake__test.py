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


def _run(arguments: list[str], monkeypatch: pytest.MonkeyPatch, stub: Path) -> tuple[int, dict | None, str]:
    """Return (exit code, the JSON result or None when stdout is empty, stderr)."""
    monkeypatch.setenv("NN_MAC_SSH_PROGRAM", str(stub))
    monkeypatch.delenv("NN_MAC_SSH_DESTINATION", raising=False)
    out, err = io.StringIO(), io.StringIO()
    code = mac_agent_wake.main(arguments, out=out, err=err)
    return code, json.loads(out.getvalue()) if out.getvalue() else None, err.getvalue()


@pytest.mark.parametrize("agent", ["agy", "nn-leader"])
def test_a_wake_travels_as_one_argument_and_the_mac_writes_that_agents_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, agent: str) -> None:
    stub, record = _stub_ssh(tmp_path, play_sshd=True)
    code, result, err = _run([agent], monkeypatch, stub)
    assert (code, result["output_state"], result["agent"]) == (0, "woken", agent), err
    sent = json.loads(record.read_text(encoding="utf-8"))
    assert sent[-3:] == ["--", "el@edwards-macbook-air.local", f"wake {agent}"]
    assert sent[1].endswith("/.ssh/id_ed25519_mac_side_action") and "BatchMode=yes" in sent and "IdentitiesOnly=yes" in sent
    assert [path.name for path in (tmp_path / ".local/state/nn-agents/wake").iterdir()] == [agent]
    assert any(f"woke {agent}" in reason for reason in result["reasons"])


@pytest.mark.parametrize("arguments", [[], ["agy", "nn-leader"]])
def test_bad_usage_sends_nothing_prints_nothing_on_stdout_and_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arguments: list[str]) -> None:
    stub, record = _stub_ssh(tmp_path)
    code, result, err = _run(arguments, monkeypatch, stub)
    assert (code, result, record.exists()) == (2, None, False)
    assert err.startswith("mac_agent_wake: usage:")


@pytest.mark.parametrize("name", ["codex", "../agy", "agy;true", "-agy", "a b", "AGY"])
def test_a_name_the_mac_would_refuse_is_refused_here_and_nothing_is_sent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    stub, record = _stub_ssh(tmp_path)
    code, result, _ = _run([name], monkeypatch, stub)
    assert (code, result["output_state"], record.exists()) == (1, "refused", False)
    assert "No request was sent, because" in result["reasons"][0]


@pytest.mark.parametrize(
    ("body", "code", "state", "needle"),
    [
        ("echo 'ssh: connect to host: No route to host' >&2; exit 255", 2, "not_woken", "Couldn't reach the Mac"),
        ("echo 'el@mac: Permission denied (publickey).' >&2; exit 255", 2, "not_woken", "refused the key"),
        ("echo 'Host key verification failed.' >&2; exit 255", 2, "not_woken", "host key"),
        ("echo 'could not be written' >&2; exit 6", 2, "not_woken", "could not be written"),
        ("echo 'no agent was woken, because' >&2; exit 2", 1, "refused", "no agent was woken"),
    ],
)
def test_each_failure_has_its_state_exit_code_and_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str, code: int, state: str, needle: str
) -> None:
    stub, _ = _stub_ssh(tmp_path, body)
    got, result, err = _run(["agy"], monkeypatch, stub)
    assert (got, result["output_state"]) == (code, state)
    assert any(needle in reason for reason in result["reasons"])
    assert err.startswith(f"mac_agent_wake: {state}: ")


def test_a_mac_that_does_not_answer_in_time_is_not_woken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stub, _ = _stub_ssh(tmp_path, "sleep 5")
    monkeypatch.setattr(mac_agent_wake, "SSH_TIMEOUT_SECONDS", 0.3)
    code, result, _ = _run(["agy"], monkeypatch, stub)
    assert (code, result["output_state"]) == (2, "not_woken")
    assert "may not have been woken" in result["reasons"][0]


def test_an_ssh_that_cannot_run_is_not_woken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    code, result, _ = _run(["agy"], monkeypatch, tmp_path / "no-such-ssh")
    assert (code, result["output_state"]) == (2, "not_woken")
    assert "Couldn't run" in result["reasons"][0]


def test_an_unexpected_exception_prints_an_error_result_and_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_agent: str) -> dict:
        raise RuntimeError("boom")

    monkeypatch.setattr(mac_agent_wake, "wake_mac_agent", boom)
    code, result, err = _run(["agy"], monkeypatch, tmp_path / "unused")
    assert (code, result["output_state"]) == (2, "error")
    assert "RuntimeError" in result["reasons"][0] and err.startswith("mac_agent_wake: error: ")
