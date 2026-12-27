"""Tests open_doc_on_mac as a caller runs it: in its own process, with a temporary HOME and a fake ssh.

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
    OPEN_ACKNOWLEDGEMENT,
    OPEN_NAME,
    OPEN_REQUEST,
    REFUSAL_START,
    Mac,
    NedBox,
    files_under,
)

# Section 1.1: refused only when the forced command itself refused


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
def test_an_exit_2_without_the_forced_commands_own_line_is_not_confirmed(ned_box: NedBox, script: str) -> None:
    ned_box.answer_with(script)
    code, result, stderr = ned_box.run(DOC_URL)
    assert (code, result["output_state"]) == (2, "not_opened")
    assert stderr.startswith(OPEN_NAME)
    assert ned_box.requests_sent() == [OPEN_REQUEST]


def test_a_missing_forced_command_file_is_not_confirmed(ned_box: NedBox) -> None:
    ned_box.answer_with(f"exec {shlex.quote(sys.executable)} -I {shlex.quote(str(ned_box.folder / 'no-such-file.py'))}")
    code, result, _ = ned_box.run(DOC_URL)
    assert (code, result["output_state"]) == (2, "not_opened")


@pytest.mark.parametrize("exit_code", [3, 255])
def test_the_forced_commands_lines_with_another_exit_code_are_shown_and_not_confirmed(ned_box: NedBox, exit_code: int) -> None:
    ned_box.answer_with(f"echo '{REFUSAL_START}it failed' >&2; echo 'second line' >&2; echo 'on stdout'; exit {exit_code}")
    code, result, _ = ned_box.run(DOC_URL)
    assert (code, result["output_state"]) == (2, "not_opened")
    reasons = "\n".join(result["reasons"])
    assert exit_code == 255 or all(line in reasons for line in ("it failed", "second line", "on stdout"))  # 255 is ssh's own


@pytest.mark.parametrize("line_before", ["", "echo 'Warning: a line from ssh' >&2; "], ids=["alone", "after another line"])
def test_the_forced_commands_own_refusal_is_refused_with_every_line_it_printed(ned_box: NedBox, line_before: str) -> None:
    ned_box.answer_with(f"{line_before}echo '{REFUSAL_START}first line' >&2; echo 'second line' >&2; echo 'on stdout'; exit 2")
    code, result, stderr = ned_box.run(DOC_URL)
    assert (code, result["output_state"]) == (1, "refused")
    reasons = "\n".join(result["reasons"])
    assert all(line in reasons for line in ("first line", "second line", "on stdout"))
    assert stderr.startswith(OPEN_NAME)


def test_an_acknowledgement_before_other_lines_counts(ned_box: NedBox) -> None:
    ned_box.answer_with(f"echo first; echo '{OPEN_ACKNOWLEDGEMENT}'; echo last")
    code, result, _ = ned_box.run(DOC_URL)
    assert (code, result["output_state"]) == (0, "opened")


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        pytest.param(f"echo '{OPEN_ACKNOWLEDGEMENT}'; printf '\\377\\n' >&2", (0, "opened"), id="an acknowledged open"),
        pytest.param(f"printf '{REFUSAL_START}\\377\\n' >&2; exit 2", (1, "refused"), id="a refusal"),
    ],
)
def test_a_byte_that_is_not_text_does_not_change_the_result(ned_box: NedBox, script: str, expected: tuple[int, str]) -> None:
    ned_box.answer_with(script)
    code, result, _ = ned_box.run(DOC_URL)
    assert (code, result["output_state"]) == expected


# Both ends together


def test_a_request_reaches_the_forced_command_and_its_acknowledgement_comes_back(ned_box: NedBox, mac: Mac) -> None:
    ned_box.answer_from(mac)
    code, result, _ = ned_box.run(DOC_URL)
    assert (code, result["output_state"], result["request"]) == (0, "opened", OPEN_REQUEST)
    assert mac.outcomes() == ["accepted", "opened"]


def test_an_open_that_fails_on_the_mac_is_not_opened_with_every_line_it_printed(ned_box: NedBox, mac: Mac) -> None:
    mac.open_with("exit 1")
    printed = mac.run(OPEN_REQUEST).stderr.splitlines()
    ned_box.answer_from(mac)
    code, result, _ = ned_box.run(DOC_URL)
    assert (code, result["output_state"]) == (2, "not_opened")
    reasons = "\n".join(result["reasons"])
    assert printed and all(line in reasons for line in printed) and "give the user the link" in reasons


# Which arguments are accepted


def test_setup_is_not_read_for_an_argument_that_is_refused(ned_box: NedBox) -> None:
    ned_box.config.unlink()
    ned_box.key.unlink()
    code, result, _ = ned_box.run("no-such")
    assert (code, result["output_state"], ned_box.requests_sent()) == (1, "refused", [])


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
    code, result, _ = ned_box.run(url)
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
    code, result, stderr = ned_box.run(url)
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
    code, result, _ = ned_box.run(url)
    assert (code, result["request"], ned_box.requests_sent()) == (1, f"open {shown}", [])


# Results, usage and help


@pytest.mark.parametrize(
    "script",
    [
        pytest.param("exit 0", id="no acknowledgement"),
        pytest.param(r"printf '\377\376\n'", id="not text"),
        pytest.param("echo 'nn-leader-open-ack'", id="the leader's"),
        pytest.param(f"echo 'nn-open-ack {'x' * 40}'", id="another doc"),
        pytest.param("echo 'ACK'x", id="a longer one"),
        pytest.param("echo 'got ACK'", id="after other text on its line"),
        *(pytest.param(f"echo 'ACK'; exit {code}", id=f"exit {code}") for code in (1, 2, 7, 127, 255)),
        pytest.param("echo 'ACK'; kill -9 $$", id="ssh is killed"),
        pytest.param("echo 'No route to host' >&2; exit 255", id="unreachable"),
        pytest.param("echo 'Permission denied (publickey).' >&2; exit 255", id="the key is refused"),
    ],
)
def test_without_exit_0_and_the_right_acknowledgement_nothing_is_confirmed(ned_box: NedBox, script: str) -> None:
    ned_box.answer_with(script.replace("ACK", OPEN_ACKNOWLEDGEMENT))
    code, result, stderr = ned_box.run(DOC_URL)
    assert (code, result["output_state"], result["request"]) == (2, "not_opened", OPEN_REQUEST)
    assert result["reasons"] and all(isinstance(reason, str) for reason in result["reasons"])
    assert stderr.startswith(OPEN_NAME)
    assert ned_box.requests_sent() == [OPEN_REQUEST]  # never tried again


WRONG_ARGUMENTS = [
    [],
    ["--dry-run"],
    [DOC_URL, DOC_URL],
    [DOC_URL, "--dry-run"],
    ["--help", DOC_URL],
    ["--dry-run", DOC_URL, DOC_URL],
]


def call_main(monkeypatch: pytest.MonkeyPatch, ned_box: NedBox, arguments: list[str]) -> tuple[int, str, str]:
    """Call main() in this process, for arguments with which it reads no setup: this process has the real HOME."""
    monkeypatch.setenv("NN_MAC_SSH_PROGRAM", str(ned_box.ssh))
    out, err = io.StringIO(), io.StringIO()
    module = import_module(f"nn.identity_and_security.mac_requests.{OPEN_NAME}")
    return module.main(arguments, out=out, err=err), out.getvalue(), err.getvalue()


@pytest.mark.parametrize("arguments", WRONG_ARGUMENTS, ids=repr)
def test_wrong_arguments_print_the_usage_on_stderr_only_and_send_nothing(ned_box: NedBox, arguments: list[str]) -> None:
    result = ned_box.run_raw(*arguments)
    assert (result.returncode, result.stdout) == (2, b"")
    assert result.stderr.decode().startswith(OPEN_NAME) and "usage" in result.stderr.decode().lower()
    assert ned_box.requests_sent() == []


@pytest.mark.parametrize("option", ["--help", "-h"])
def test_help_exits_0(ned_box: NedBox, option: str) -> None:
    result = ned_box.run_raw(option)
    assert result.returncode == 0 and OPEN_NAME in result.stdout.decode()
    assert ned_box.requests_sent() == []


@pytest.mark.parametrize(("arguments", "expected"), [(["--help"], 0), ([], 2), (["no-such"], 1)])
def test_main_returns_the_exit_code_and_writes_to_the_given_streams(
    ned_box: NedBox, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], arguments: list[str], expected: int
) -> None:
    code, out, err = call_main(monkeypatch, ned_box, arguments)
    assert (code, bool(out), bool(err)) == (expected, expected != 2, expected != 0)
    assert capfd.readouterr() == ("", "")


# Dry runs


def test_a_dry_run_checks_everything_but_ssh_and_sends_nothing(ned_box: NedBox) -> None:
    code, result, _ = ned_box.run("--dry-run", DOC_URL, NN_MAC_SSH_PROGRAM=str(ned_box.folder / "no-such-ssh"))
    assert (code, result["output_state"], result["dry_run"], result["changed"]) == (0, "opened", True, True)
    (planned,) = result["planned_actions"]
    assert OPEN_REQUEST in planned
    ned_box.run("--dry-run", DOC_URL)
    assert ned_box.requests_sent() == []


@pytest.mark.parametrize("missing", ["config", "key", "valid link"])
def test_a_dry_run_that_could_not_be_sent_plans_nothing(ned_box: NedBox, missing: str) -> None:
    if missing != "valid link":
        getattr(ned_box, missing).unlink()
    code, result, _ = ned_box.run("--dry-run", "short" if missing == "valid link" else DOC_URL)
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
    code, result, stderr = ned_box.run(DOC_URL)
    assert (code, result["output_state"], result["request"]) == (2, "error", OPEN_REQUEST)
    assert result["reasons"] and stderr.startswith(OPEN_NAME)
    assert ned_box.requests_sent() == []


def test_a_destination_that_no_program_can_be_given_is_an_error(ned_box: NedBox) -> None:
    ned_box.config.write_text(json.dumps({"mac_ssh_destination": "login@mac\0"}), encoding="utf-8")
    code, result, stderr = ned_box.run(DOC_URL)
    assert (code, result["output_state"], ned_box.requests_sent()) == (2, "error", [])
    assert result["reasons"] and stderr.startswith(OPEN_NAME)


def test_a_login_may_hold_an_at_sign(ned_box: NedBox) -> None:
    ned_box.config.write_text(json.dumps({"mac_ssh_destination": "user@realm@mac.example"}), encoding="utf-8")
    ned_box.answer_with(f"echo '{OPEN_ACKNOWLEDGEMENT}'")
    code, result, _ = ned_box.run(DOC_URL)
    assert (code, result["output_state"]) == (0, "opened")
    assert ned_box.ssh_arguments_file.read_text(encoding="utf-8").splitlines()[-3:] == ["--", "user@realm@mac.example", OPEN_REQUEST]


def test_a_missing_key_is_an_error_and_sends_nothing(ned_box: NedBox) -> None:
    ned_box.key.rename(ned_box.key.with_name("id_ed25519"))  # ssh would fall back to a key of this name
    code, result, _ = ned_box.run(DOC_URL)
    assert (code, result["output_state"], ned_box.requests_sent()) == (2, "error", [])


# How ssh is run (section 1.4)


def test_ssh_gets_the_promised_arguments_and_no_input(ned_box: NedBox) -> None:
    ned_box.run(DOC_URL)
    arguments = ned_box.ssh_arguments_file.read_text(encoding="utf-8").splitlines()
    assert arguments[-3:] == ["--", DESTINATION, OPEN_REQUEST]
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


def test_no_answer_within_the_time_limit_is_not_confirmed(ned_box: NedBox) -> None:
    ned_box.answer_with("exec sleep 30")
    started = time.monotonic()
    code, result, _ = ned_box.run(DOC_URL, time_limit=0.5)
    assert (code, result["output_state"]) == (2, "not_opened")
    assert time.monotonic() - started < 20


def test_a_missing_ssh_program_is_not_confirmed(ned_box: NedBox) -> None:
    code, result, _ = ned_box.run(DOC_URL, NN_MAC_SSH_PROGRAM=str(ned_box.folder / "no-such-ssh"))
    assert (code, result["output_state"]) == (2, "not_opened")


def test_an_unknown_host_key_says_to_compare_its_fingerprint(ned_box: NedBox) -> None:
    ned_box.answer_with("echo 'Host key verification failed.' >&2; exit 255")
    code, result, _ = ned_box.run(DOC_URL)
    assert (code, result["output_state"]) == (2, "not_opened")
    assert "fingerprint" in " ".join(result["reasons"])


def test_a_run_changes_nothing_in_ned_boxs_home(ned_box: NedBox) -> None:
    before = files_under(ned_box.home)
    for script in (f"echo '{OPEN_ACKNOWLEDGEMENT}'", "exit 255", f"echo '{REFUSAL_START}no' >&2; exit 2"):
        ned_box.answer_with(script)
        ned_box.run(DOC_URL)
    ned_box.run("no-such")
    assert files_under(ned_box.home) == before
