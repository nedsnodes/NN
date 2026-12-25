from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from nn.identity_and_security.mac_requests import mac_agent_wake
from nn.identity_and_security.mac_requests import mac_request_from_ned_box_forced_command as forced_command

FORCED_COMMAND_PATH = Path(forced_command.__file__)
DESTINATION = "login@mac.example"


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


def _run(arguments: list[str], monkeypatch: pytest.MonkeyPatch, stub: Path, config: object = None, key_present: bool = True) -> tuple[int, dict | None, str]:
    """Return (exit code, the JSON result or None when stdout is empty, stderr). CONFIG None writes a good one."""
    config_path = stub.parent / "nn-agents.json"
    if config is None:
        config = {"scratchpad_id": "x", "mac_ssh_destination": DESTINATION}
    if isinstance(config, str):
        config_path.write_text(config, encoding="utf-8")
    elif config is not False:
        config_path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(mac_agent_wake, "AGENTS_CONFIG_PATH", config_path)
    key = stub.parent / "id_ed25519_mac_side_action"
    if not key.exists() and key_present:
        key.write_text("a private key\n")
    monkeypatch.setattr(mac_agent_wake, "MAC_SIDE_ACTION_KEY", key)
    monkeypatch.setenv("NN_MAC_SSH_PROGRAM", str(stub))
    out, err = io.StringIO(), io.StringIO()
    code = mac_agent_wake.main(arguments, out=out, err=err)
    return code, json.loads(out.getvalue()) if out.getvalue() else None, err.getvalue()


@pytest.mark.parametrize("agent", ["agy", "nn-leader"])
def test_a_wake_travels_as_one_argument_and_the_mac_writes_that_agents_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, agent: str) -> None:
    stub, record = _stub_ssh(tmp_path, play_sshd=True)
    code, result, err = _run([agent], monkeypatch, stub)
    assert (code, result["output_state"], result["agent"]) == (0, "woken", agent), err
    sent = json.loads(record.read_text(encoding="utf-8"))
    assert sent[-3:] == ["--", DESTINATION, f"wake {agent}"]
    assert sent[3].endswith("/id_ed25519_mac_side_action") and "BatchMode=yes" in sent and "IdentitiesOnly=yes" in sent and sent[0:2] == ["-F", "none"]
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
        ("echo 'login@mac: Permission denied (publickey).' >&2; exit 255", 2, "not_woken", "refused the key"),
        ("echo 'Host key verification failed.' >&2; exit 255", 2, "not_woken", "host key"),
        ("echo 'could not be written' >&2; exit 6", 2, "not_woken", "could not be written"),
        ("echo 'no agent was woken, because' >&2; exit 2", 1, "refused", "no agent was woken"),
        ("echo 'hello'; exit 0", 2, "not_woken", "did not answer with 'nn-wake-ack agy'"),
        ("echo 'nn-wake-ack nn-leader'; exit 0", 2, "not_woken", "did not answer with 'nn-wake-ack agy'"),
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


@pytest.mark.parametrize(
    "config",
    [
        False,
        "{not json",
        [],
        {},
        {"mac_ssh_destination": ""},
        {"mac_ssh_destination": "mac.example"},
        {"mac_ssh_destination": "-oProxyCommand=x@y"},
        {"mac_ssh_destination": "a@b c"},
        {"mac_ssh_destination": 7},
    ],
)
def test_a_missing_or_bad_destination_sends_nothing_and_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, config: object) -> None:
    stub, record = _stub_ssh(tmp_path)
    code, result, err = _run(["agy"], monkeypatch, stub, config)
    assert (code, result["output_state"], record.exists()) == (2, "error", False)
    assert "No request was sent" in result["reasons"][0] and "nn-agents.json" in result["reasons"][0]
    assert err.startswith("mac_agent_wake: error: ")


def test_a_refused_name_is_refused_before_the_config_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stub, record = _stub_ssh(tmp_path)
    code, result, _ = _run(["codex"], monkeypatch, stub, False)
    assert (code, result["output_state"], record.exists()) == (1, "refused", False)


def test_a_missing_wake_key_sends_nothing_since_ssh_would_fall_back_to_default_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stub, record = _stub_ssh(tmp_path)
    code, result, _ = _run(["agy"], monkeypatch, stub, key_present=False)
    assert (code, result["output_state"], record.exists()) == (2, "error", False)
    assert "is missing" in result["reasons"][0]


def test_an_unknown_host_key_says_to_check_its_fingerprint_on_the_mac_not_to_accept_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stub, _ = _stub_ssh(tmp_path, "echo 'Host key verification failed.' >&2; exit 255")
    _, result, _ = _run(["agy"], monkeypatch, stub)
    text = " ".join(result["reasons"])
    assert "fingerprint" in text and "accept-new" not in text


def test_the_old_module_path_still_runs() -> None:
    # A named_agent_resume_daemon started before the move names it until it restarts.
    done = subprocess.run([sys.executable, "-P", "-m", "nn.mac_requests.mac_agent_wake", "codex"], capture_output=True, text=True, check=False, timeout=60)
    assert (done.returncode, json.loads(done.stdout)["output_state"]) == (mac_agent_wake.EXIT_REFUSED, "refused"), done.stderr
