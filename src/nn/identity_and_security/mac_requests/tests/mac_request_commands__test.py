"""Tests both ned-box commands as a caller runs them: each in its own process, with a temporary HOME and a fake ssh.

No test here may reach the user's Mac or run the real open program, so every run gets a fake ssh, even one that should send nothing.
"""

from __future__ import annotations

import io
import json
import shlex
import subprocess
import sys
import time
from importlib import import_module
from itertools import pairwise

import pytest

from nn.identity_and_security.mac_requests.tests.mac_request_fakes__common import (
    DESTINATION,
    DOC_ID,
    DOC_URL,
    OPEN,
    REFUSAL_START,
    WAKE,
    Command,
    Mac,
    NedBox,
    files_under,
    log_time,
)

both_commands = pytest.mark.parametrize("command", [WAKE, OPEN], ids=lambda command: command.name)


# Section 1.1: refused only when the forced command itself refused


@both_commands
@pytest.mark.parametrize(
    "script",
    [
        pytest.param("exit 2", id="nothing printed"),
        pytest.param("echo 'sh: 1: Syntax error' >&2; exit 2", id="another program's message"),
        pytest.param(f"echo '{REFUSAL_START}nothing was done'; exit 2", id="the line on stdout"),
        pytest.param(f"echo 'sh: {REFUSAL_START}not found' >&2; exit 2", id="the name later in a line"),
        pytest.param(f"echo '{REFUSAL_START.replace(': ', '.py: ')}not found' >&2; exit 2", id="a longer name"),
        pytest.param(f"echo '{REFUSAL_START.strip()}no space' >&2; exit 2", id="no space after the colon"),
    ],
)
def test_an_exit_2_without_the_forced_commands_own_line_is_not_confirmed(ned_box: NedBox, command: Command, script: str) -> None:
    ned_box.answer_with(script)
    code, result, stderr = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"]) == (2, command.not_confirmed)
    assert stderr.startswith(command.name)
    assert ned_box.requests_sent() == [command.request]


@both_commands
def test_a_missing_forced_command_file_is_not_confirmed(ned_box: NedBox, command: Command) -> None:
    ned_box.answer_with(f"exec {shlex.quote(sys.executable)} -I {shlex.quote(str(ned_box.folder / 'no-such-file.py'))}")
    code, result, _ = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"]) == (2, command.not_confirmed)


@both_commands
@pytest.mark.parametrize("exit_code", [3, 255])
def test_the_forced_commands_lines_with_another_exit_code_are_shown_and_not_confirmed(ned_box: NedBox, command: Command, exit_code: int) -> None:
    ned_box.answer_with(f"echo '{REFUSAL_START}it failed' >&2; echo 'second line' >&2; exit {exit_code}")
    code, result, _ = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"]) == (2, command.not_confirmed)
    reasons = "\n".join(result["reasons"])
    assert exit_code == 255 or ("it failed" in reasons and "second line" in reasons)  # 255 is ssh's own


@both_commands
@pytest.mark.parametrize("line_before", ["", "echo 'Warning: a line from ssh' >&2; "], ids=["alone", "after another line"])
def test_the_forced_commands_own_refusal_is_refused_with_every_line_it_printed(ned_box: NedBox, command: Command, line_before: str) -> None:
    ned_box.answer_with(f"{line_before}echo '{REFUSAL_START}first line' >&2; echo 'second line' >&2; exit 2")
    code, result, stderr = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"]) == (1, "refused")
    reasons = "\n".join(result["reasons"])
    assert "first line" in reasons and "second line" in reasons
    assert stderr.startswith(command.name)


@both_commands
@pytest.mark.parametrize(
    ("script", "expected"),
    [
        pytest.param(f"printf '\\377'; echo '{REFUSAL_START}no' >&2; exit 2", "refused", id="refusal, bad stdout"),
        pytest.param(f"printf '{REFUSAL_START}\\377\\n' >&2; exit 2", "refused", id="refusal, bad stderr"),
        pytest.param("printf '\\377\\n' >&2; exit 2", "not confirmed", id="another program's exit 2"),
        pytest.param("printf '\\377\\n' >&2; exit 255", "not confirmed", id="no connection"),
        pytest.param("printf '\\377\\n'", "not confirmed", id="no acknowledgement"),
    ],
)
def test_an_answer_that_is_not_readable_text_keeps_its_state(ned_box: NedBox, command: Command, script: str, expected: str) -> None:
    ned_box.answer_with(script)
    code, result, stderr = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"]) == ((1, "refused") if expected == "refused" else (2, command.not_confirmed))
    assert "Traceback" not in stderr


@both_commands
def test_an_acknowledgement_beside_unreadable_text_still_counts(ned_box: NedBox, command: Command) -> None:
    acknowledgement, done = ("nn-wake-ack agy", "woken") if command is WAKE else (f"nn-open-ack {DOC_ID}", "opened")
    ned_box.answer_with(f"printf '\\377\\n' >&2; echo '{acknowledgement}'")
    code, result, _ = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"]) == (0, done)


@both_commands
def test_an_acknowledgement_before_other_lines_counts(ned_box: NedBox, command: Command) -> None:
    ned_box.answer_with(f"echo first; echo '{command.acknowledgement}'; echo last")
    code, result, _ = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"]) == (0, command.done)


def test_the_real_forced_commands_hourly_limit_is_refused_with_its_advice(ned_box: NedBox, mac: Mac) -> None:
    mac.write_log(f"{log_time(minutes=10)} accepted 'open {DOC_ID}'\n" * 10)
    ned_box.answer_from(mac)
    code, result, _ = ned_box.run(OPEN, DOC_URL)
    assert (code, result["output_state"], mac.open_calls()) == (1, "refused", [])
    reasons = " ".join(result["reasons"])
    assert REFUSAL_START in reasons and "hour" in reasons and "give the user the link" in reasons


# Section 1.1: any argument gets a result, also one that isn't valid UTF-8


@pytest.mark.parametrize(
    ("command", "arguments"),
    [
        pytest.param(WAKE, [b"\xff\xfe"], id="wake: only bad bytes"),
        pytest.param(WAKE, [b"agy\xff"], id="wake: a good name and a bad byte"),
        pytest.param(OPEN, [b"\xff\xfe"], id="open: only bad bytes"),
        pytest.param(OPEN, [DOC_URL.encode() + b"\xff"], id="open: a bad byte in the ID"),
        pytest.param(OPEN, [b"\xff" + DOC_URL.encode()], id="open: a bad byte before the link"),
        pytest.param(OPEN, ["--dry-run", DOC_ID.encode() + b"\xff"], id="open: a dry run"),
    ],
)
def test_an_argument_that_is_not_utf_8_is_refused_with_json(ned_box: NedBox, command: Command, arguments: list[str | bytes]) -> None:
    code, result, stderr = ned_box.run(command, *arguments)
    assert (code, result["output_state"]) == (1, "refused")
    assert result["reasons"] and {"agent" if command is WAKE else "url", "request"} <= result.keys()
    assert stderr.startswith(command.name) and "Traceback" not in stderr
    assert ned_box.requests_sent() == []


def test_bytes_that_are_not_utf_8_after_the_id_are_dropped_with_the_rest_of_the_link(ned_box: NedBox) -> None:
    ned_box.answer_with(f"echo 'nn-open-ack {DOC_ID}'")
    code, result, _ = ned_box.run(OPEN, f"{DOC_URL}/edit#".encode() + b"\xff")
    assert (code, result["output_state"], result["request"]) == (0, "opened", OPEN.request)
    assert ned_box.requests_sent() == [OPEN.request]


# Both ends together


@both_commands
def test_a_request_reaches_the_forced_command_and_its_acknowledgement_comes_back(ned_box: NedBox, mac: Mac, command: Command) -> None:
    ned_box.answer_from(mac)
    code, result, _ = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"], result["request"]) == (0, command.done, command.request)
    assert mac.outcomes() == ["accepted", command.done]


def test_an_open_that_fails_on_the_mac_is_not_opened_with_every_line_it_printed(ned_box: NedBox, mac: Mac) -> None:
    mac.open_with("exit 1")
    printed = mac.run(OPEN.request).stderr.splitlines()
    ned_box.answer_from(mac)
    code, result, _ = ned_box.run(OPEN, DOC_URL)
    assert (code, result["output_state"]) == (2, "not_opened")
    reasons = "\n".join(result["reasons"])
    assert printed and all(line in reasons for line in printed) and "give the user the link" in reasons


# Which arguments are accepted


def test_agy_can_be_woken(ned_box: NedBox) -> None:
    ned_box.answer_with("echo 'nn-wake-ack agy'")
    code, result, _ = ned_box.run(WAKE, "agy")
    assert (code, result["output_state"], result["agent"], result["request"]) == (0, "woken", "agy", "wake agy")


@both_commands
def test_setup_is_not_read_for_an_argument_that_is_refused(ned_box: NedBox, command: Command) -> None:
    ned_box.config.unlink()
    ned_box.key.unlink()
    code, result, _ = ned_box.run(command, "no-such")
    assert (code, result["output_state"], ned_box.requests_sent()) == (1, "refused", [])


@pytest.mark.parametrize("name", ["", "nn-leader", "codex", "AGY", " agy", "agy ", "agy\n", "agy;true", "../agy", "-agy", "agy nn-leader"], ids=repr)
def test_any_other_name_is_refused_and_not_sent(ned_box: NedBox, name: str) -> None:
    code, result, stderr = ned_box.run(WAKE, name)
    assert (code, result["output_state"], result["agent"], result["request"]) == (1, "refused", name, f"wake {name}")
    assert result["reasons"] and stderr.startswith("mac_agent_wake")
    assert ned_box.requests_sent() == []


@pytest.mark.parametrize(("name", "names_it"), [("nn-leader", True), ("codex", False), ("nn-leader-2", False)])
def test_only_a_refused_nn_leader_is_pointed_to_the_command_that_opens_it(ned_box: NedBox, name: str, names_it: bool) -> None:
    code, result, _ = ned_box.run(WAKE, name)
    assert (code, result["output_state"], ned_box.requests_sent()) == (1, "refused", [])
    assert ("nn.identity_and_security.mac_requests.open_nn_leader_on_mac" in " ".join(result["reasons"])) == names_it


GOOD_LINKS = {
    **{form: DOC_ID for form in (DOC_ID, DOC_URL, f"{DOC_URL}/", f"{DOC_URL}/edit", f"{DOC_URL}?usp=sharing", f"{DOC_URL}#heading=h.a1")},
    f"{DOC_URL}/edit?tab=t.0#heading=h.abc123": DOC_ID,
    f"{DOC_URL}/export?format=pdf": DOC_ID,
    f"{DOC_URL}/edit?x=a b;c": DOC_ID,
    DOC_URL.replace("/d/", "/u/0/d/"): DOC_ID,
    DOC_URL.replace("/d/", "/u/12/d/") + "/edit": DOC_ID,
    **{doc_id: doc_id for doc_id in ("a" * 20, "Z" * 100, "-" + "a" * 25, "--" + "a" * 25, "0" * 20)},
}


@pytest.mark.parametrize(("url", "doc_id"), GOOD_LINKS.items())
def test_a_link_or_id_is_sent_as_its_id_alone(ned_box: NedBox, url: str, doc_id: str) -> None:
    ned_box.answer_with(f"echo 'nn-open-ack {doc_id}'")
    code, result, _ = ned_box.run(OPEN, url)
    assert (code, result["output_state"], result["url"], result["request"]) == (0, "opened", url, f"open {doc_id}")
    assert ned_box.requests_sent() == [f"open {doc_id}"]


BAD_LINKS = [
    "",
    "a" * 19,
    "a" * 101,
    "٣" * 30,
    f"{DOC_ID}\n",
    f" {DOC_ID}",
    f"{DOC_ID}/edit",
    f"../{DOC_ID}",
    DOC_URL.replace("https", "http"),
    DOC_URL.replace("google.com", "google.com.evil.example"),
    DOC_URL.replace("docs.", "x@docs."),
    DOC_URL.replace("docs.google.com", "docs.google.com@evil.example"),
    DOC_URL.replace("document", "spreadsheets"),
    DOC_URL.replace("/d/", "/d/e/"),
    DOC_URL.replace("/d/", "/u/x/d/"),
    f"x{DOC_URL}",
    f"{DOC_URL}\n",
    f"{DOC_URL} {DOC_URL}",
    f"{DOC_URL};true",
    "https://docs.google.com/document/d/short/edit",
    "file:///etc/passwd",
]


@pytest.mark.parametrize("url", BAD_LINKS, ids=repr)
def test_anything_else_is_refused_and_not_sent(ned_box: NedBox, url: str) -> None:
    code, result, stderr = ned_box.run(OPEN, url)
    assert (code, result["output_state"], result["url"]) == (1, "refused", url)
    assert result["request"].startswith("open ") and result["reasons"] and stderr.startswith("open_doc_on_mac")
    assert ned_box.requests_sent() == []


NOT_A_LINK = [
    f"{DOC_ID}/edit",
    "file:///etc/passwd",
    *(DOC_URL.replace(*change) for change in (("https", "http"), ("/d/", "/u/x/d/"), ("document", "spreadsheets"))),
]


@pytest.mark.parametrize(
    ("url", "shown"),
    [
        *((url, url) for url in NOT_A_LINK),
        ("https://docs.google.com/document/d/short/edit", "short"),
        ("https://docs.google.com/document/u/0/d/short?tab=t.0", "short"),
        ("https://docs.google.com/document/d/short#heading=h.a1", "short"),
        (DOC_URL.replace("/d/", "/d/e/"), "e"),
        (f"{DOC_URL};true", f"{DOC_ID};true"),
        (f"{DOC_URL}\n", f"{DOC_ID}\n"),
    ],
)
def test_the_request_of_a_refused_argument_is_what_would_have_been_sent(ned_box: NedBox, url: str, shown: str) -> None:
    code, result, _ = ned_box.run(OPEN, url)
    assert (code, result["request"], ned_box.requests_sent()) == (1, f"open {shown}", [])


# Results, usage and help


@both_commands
@pytest.mark.parametrize(
    "script",
    [
        pytest.param("exit 0", id="no acknowledgement"),
        pytest.param("echo 'nn-wake-ack nn-leader'", id="the other agent"),
        pytest.param(f"echo 'nn-open-ack {'x' * 40}'", id="another doc"),
        pytest.param("echo 'ACK'x", id="a longer one"),
        pytest.param("echo 'got ACK'", id="after other text on its line"),
        pytest.param("echo 'ACK'; exit 255", id="the connection failed"),
        pytest.param("echo 'No route to host' >&2; exit 255", id="unreachable"),
        pytest.param("echo 'Permission denied (publickey).' >&2; exit 255", id="the key is refused"),
    ],
)
def test_without_exit_0_and_the_right_acknowledgement_nothing_is_confirmed(ned_box: NedBox, command: Command, script: str) -> None:
    ned_box.answer_with(script.replace("ACK", command.acknowledgement))
    code, result, stderr = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"], result["request"]) == (2, command.not_confirmed, command.request)
    assert result["reasons"] and all(isinstance(reason, str) for reason in result["reasons"])
    assert stderr.startswith(command.name)
    assert ned_box.requests_sent() == [command.request]  # never tried again


WRONG_ARGUMENTS = [
    (WAKE, []),
    (WAKE, ["agy", "nn-leader"]),
    (WAKE, ["--dry-run", "agy"]),
    (WAKE, ["--help", "agy"]),
    (OPEN, []),
    (OPEN, ["--dry-run"]),
    (OPEN, [DOC_URL, DOC_URL]),
    (OPEN, [DOC_URL, "--dry-run"]),
    (OPEN, ["--dry-run", DOC_URL, DOC_URL]),
]


def call_main(monkeypatch: pytest.MonkeyPatch, ned_box: NedBox, command: Command, arguments: list[str]) -> tuple[int, str, str]:
    """Call main() in this process, for arguments with which it reads no setup: this process has the real HOME."""
    monkeypatch.setenv("NN_MAC_SSH_PROGRAM", str(ned_box.ssh))
    out, err = io.StringIO(), io.StringIO()
    module = import_module(f"nn.identity_and_security.mac_requests.{command.name}")
    return module.main(arguments, out=out, err=err), out.getvalue(), err.getvalue()


@pytest.mark.parametrize(("command", "arguments"), WRONG_ARGUMENTS)
def test_wrong_arguments_print_the_usage_on_stderr_only_and_send_nothing(ned_box: NedBox, command: Command, arguments: list[str]) -> None:
    result = ned_box.run_raw(command, *arguments)
    assert (result.returncode, result.stdout) == (2, b"")
    assert result.stderr.decode().startswith(command.name) and "usage" in result.stderr.decode().lower()
    assert ned_box.requests_sent() == []


@both_commands
@pytest.mark.parametrize("option", ["--help", "-h"])
def test_help_exits_0(ned_box: NedBox, command: Command, option: str) -> None:
    result = ned_box.run_raw(command, option)
    assert result.returncode == 0 and command.name in result.stdout.decode()
    assert ned_box.requests_sent() == []


@both_commands
@pytest.mark.parametrize(("arguments", "expected"), [(["--help"], 0), ([], 2), (["no-such"], 1)])
def test_main_returns_the_exit_code_and_writes_to_the_given_streams(
    ned_box: NedBox, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], command: Command, arguments: list[str], expected: int
) -> None:
    code, out, err = call_main(monkeypatch, ned_box, command, arguments)
    assert (code, bool(out), bool(err)) == (expected, expected != 2, expected != 0)
    assert capfd.readouterr() == ("", "")


# Dry runs


def test_a_dry_run_checks_everything_but_ssh_and_sends_nothing(ned_box: NedBox) -> None:
    code, result, _ = ned_box.run(OPEN, "--dry-run", DOC_URL, NN_MAC_SSH_PROGRAM=str(ned_box.folder / "no-such-ssh"))
    assert (code, result["output_state"], result["dry_run"], result["changed"]) == (0, "opened", True, True)
    (planned,) = result["planned_actions"]
    assert OPEN.request in planned
    ned_box.run(OPEN, "--dry-run", DOC_URL)
    assert ned_box.requests_sent() == []


@pytest.mark.parametrize("missing", ["config", "key", "valid link"])
def test_a_dry_run_that_could_not_be_sent_plans_nothing(ned_box: NedBox, missing: str) -> None:
    if missing != "valid link":
        getattr(ned_box, missing).unlink()
    code, result, _ = ned_box.run(OPEN, "--dry-run", "short" if missing == "valid link" else DOC_URL)
    assert (code, result["output_state"]) == ((1, "refused") if missing == "valid link" else (2, "error"))
    assert (result["dry_run"], result["changed"], result["planned_actions"]) == (True, False, [])


# ned-box's setup (section 1.3)


@pytest.mark.parametrize(
    "config",
    [
        None,
        "{not json",
        "[]",
        "{}",
        *(json.dumps({"mac_ssh_destination": value}) for value in ("mac.example", "-oProxyCommand=x@y", "a@b c", "a@", "@b", "user@realm@", 7)),
    ],
)
def test_a_missing_or_bad_config_is_an_error_and_sends_nothing(ned_box: NedBox, config: str | None) -> None:
    if config is None:
        ned_box.config.unlink()
    else:
        ned_box.config.write_text(config, encoding="utf-8")
    code, result, stderr = ned_box.run(WAKE, "agy")
    assert (code, result["output_state"], result["request"]) == (2, "error", WAKE.request)
    assert result["reasons"] and stderr.startswith(WAKE.name)
    assert ned_box.requests_sent() == []


@both_commands
def test_a_destination_that_no_program_can_be_given_is_an_error(ned_box: NedBox, command: Command) -> None:
    ned_box.config.write_text(json.dumps({"mac_ssh_destination": "login@mac\0"}), encoding="utf-8")
    code, result, stderr = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"], ned_box.requests_sent()) == (2, "error", [])
    assert result["reasons"] and stderr.startswith(command.name)


@both_commands
def test_a_login_may_hold_an_at_sign(ned_box: NedBox, command: Command) -> None:
    ned_box.config.write_text(json.dumps({"mac_ssh_destination": "user@realm@mac.example"}), encoding="utf-8")
    ned_box.answer_with(f"echo '{command.acknowledgement}'")
    code, result, _ = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"]) == (0, command.done)
    assert ned_box.ssh_arguments_file.read_text(encoding="utf-8").splitlines()[-3:] == ["--", "user@realm@mac.example", command.request]


@both_commands
def test_a_missing_key_is_an_error_and_sends_nothing(ned_box: NedBox, command: Command) -> None:
    ned_box.key.rename(ned_box.key.with_name("id_ed25519"))  # ssh would fall back to a key of this name
    code, result, _ = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"], ned_box.requests_sent()) == (2, "error", [])


# How ssh is run (section 1.4)


@both_commands
def test_ssh_gets_the_promised_arguments_and_no_input(ned_box: NedBox, command: Command) -> None:
    ned_box.run(command, command.good_argument)
    arguments = ned_box.ssh_arguments_file.read_text(encoding="utf-8").splitlines()
    assert arguments[-3:] == ["--", DESTINATION, command.request]
    pairs = list(pairwise(arguments))
    for pair in [("-F", "none"), ("-i", str(ned_box.key)), ("-o", "IdentitiesOnly=yes"), ("-o", "BatchMode=yes")]:
        assert pair in pairs
    assert ned_box.ssh_stdin_file.read_bytes() == b""


def test_a_shell_loop_that_reads_links_sends_every_one(ned_box: NedBox) -> None:
    ids = ["a" * 20, "b" * 20, "c" * 20]
    command = f'while read -r id; do {shlex.quote(sys.executable)} -m nn.identity_and_security.mac_requests.open_doc_on_mac "$id"; done'
    subprocess.run(
        ["sh", "-c", command], check=False, capture_output=True, timeout=60, env=ned_box.environment(), input="".join(f"{i}\n" for i in ids).encode()
    )
    assert ned_box.requests_sent() == [f"open {doc_id}" for doc_id in ids]


@both_commands
def test_no_answer_within_the_time_limit_is_not_confirmed(ned_box: NedBox, command: Command) -> None:
    ned_box.answer_with("exec sleep 30")
    started = time.monotonic()
    code, result, _ = ned_box.run(command, command.good_argument, time_limit=0.5)
    assert (code, result["output_state"]) == (2, command.not_confirmed)
    assert time.monotonic() - started < 20


@both_commands
def test_a_missing_ssh_program_is_not_confirmed(ned_box: NedBox, command: Command) -> None:
    code, result, _ = ned_box.run(command, command.good_argument, NN_MAC_SSH_PROGRAM=str(ned_box.folder / "no-such-ssh"))
    assert (code, result["output_state"]) == (2, command.not_confirmed)


@both_commands
def test_an_unknown_host_key_says_to_compare_its_fingerprint(ned_box: NedBox, command: Command) -> None:
    ned_box.answer_with("echo 'Host key verification failed.' >&2; exit 255")
    code, result, _ = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"]) == (2, command.not_confirmed)
    assert "fingerprint" in " ".join(result["reasons"])


@both_commands
def test_a_run_changes_nothing_in_ned_boxs_home(ned_box: NedBox, command: Command) -> None:
    before = files_under(ned_box.home)
    for script in (f"echo '{command.acknowledgement}'", "exit 255", f"echo '{REFUSAL_START}no' >&2; exit 2"):
        ned_box.answer_with(script)
        ned_box.run(command, command.good_argument)
    ned_box.run(command, "no-such")
    assert files_under(ned_box.home) == before
