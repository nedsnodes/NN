"""Tests github_token_mint through what the contract names (section 2), with fakes for GitHub, openssl, the clock and COMMAND."""

from __future__ import annotations

import base64
import http.client
import io
import json
import os
import subprocess
import sys
import urllib.error
from pathlib import Path

import pytest

from nn.identity_and_security.github_token_mint.github_token_mint import (
    GITHUB_APP_FOLDER,
    GitHubToken,
    GitHubTokenMintError,
    GitHubUnavailableError,
    build_github_token_environment,
    mint_cached_github_token,
    mint_github_token,
    run_github_token_mint_cli,
)
from nn.identity_and_security.github_tokens__common import GITHUB_CREDENTIAL_VARIABLES

ROLE = "nn-tools"
TOKEN = "ghs_SECRETtokenVALUE0123456789"
KEY = "SECRETkeyCONTENT"
SIGNATURE = b"\x01\x02signature-bytes"
NOW = 1_800_000_000.0  # 2027-01-15T08:00:00Z
EXPIRES_AT = "2027-01-15T09:00:00Z"
GET_INSTALLATION = ("GET", "https://api.github.com/orgs/nedsnodes/installation")
POST_TOKEN = ("POST", "https://api.github.com/app/installations/42/access_tokens")
BOTH_CALLS = [GET_INSTALLATION, POST_TOKEN]
GRANTED = {"token": TOKEN, "expires_at": EXPIRES_AT, "permissions": {"contents": "write"}, "repository_selection": "selected"}


def write_app(folder: Path, role: str = ROLE, metadata: str = '{"id": 7}') -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{role}.json").write_text(metadata, encoding="utf-8")
    (folder / f"{role}.pem").write_text(KEY, encoding="utf-8")


class FakeGitHub:
    """Answers each call with its body, raises its exception, or, for an int, raises an HTTP error with that status."""

    def __init__(self, answers: dict | None = None, error_body: bytes = b'{"message": "nope"}'):
        self.answers = {GET_INSTALLATION: {"id": 42}, POST_TOKEN: GRANTED, **(answers or {})}
        self.error_body = error_body
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        answer = self.answers[(request.get_method(), request.full_url)]
        if isinstance(answer, int):
            raise urllib.error.HTTPError(request.full_url, answer, "error", {}, io.BytesIO(self.error_body))
        if isinstance(answer, Exception):
            raise answer
        return 200, answer if isinstance(answer, bytes) else json.dumps(answer).encode()


class FakeOpenssl:
    def __init__(self, returncode: int = 0, stdout: bytes = SIGNATURE, stderr: bytes = b"", error: Exception | None = None):
        self.answer = (returncode, stdout, stderr)
        self.error = error
        self.calls = []

    def __call__(self, arguments, **options):
        self.calls.append((arguments, options))
        if self.error:
            raise self.error
        returncode, stdout, stderr = self.answer
        return subprocess.CompletedProcess(arguments, returncode, stdout=stdout, stderr=stderr)


class Mint:
    """One machine: its folder of App files, GitHub, openssl, the clock, a cache file and the commands that were started."""

    def __init__(self, tmp_path: Path):
        self.apps = tmp_path / "apps"
        self.cache = tmp_path / "token.json"
        self.github = FakeGitHub()
        self.openssl = FakeOpenssl()
        self.now = NOW
        self.started = []
        write_app(self.apps)

    def fakes(self) -> dict:
        return {"app_folder": self.apps, "open_url": self.github, "run": self.openssl, "clock": lambda: self.now}

    def uncached(self, role: str = ROLE, **narrowing) -> GitHubToken:
        return mint_github_token(role, **narrowing, **self.fakes())

    def cached(self, role: str = ROLE, **narrowing) -> GitHubToken:
        return mint_cached_github_token(role, self.cache, **narrowing, **self.fakes())

    def start(self, arguments, environment):
        self.started.append((arguments, environment))
        raise SystemExit(0)  # a started COMMAND never returns

    def cli(self, *arguments: str, exec_command=None, base_environment=None) -> int:
        """The exit code; 0 when COMMAND was started."""
        try:
            return run_github_token_mint_cli(list(arguments), exec_command=exec_command or self.start, base_environment=base_environment, **self.fakes())
        except SystemExit as exited:
            return exited.code


@pytest.fixture
def mint(tmp_path: Path) -> Mint:
    return Mint(tmp_path)


both_mint_functions = pytest.mark.parametrize("function", ["uncached", "cached"])


def assert_no_secret(text: str) -> None:
    for secret in (TOKEN, KEY, base64.urlsafe_b64encode(SIGNATURE).decode().rstrip("=")):
        assert secret not in text


def output(capsys: pytest.CaptureFixture[str]) -> tuple[dict | None, str]:
    """The JSON on stdout, or None when it is empty, and stderr. Neither may hold a secret."""
    captured = capsys.readouterr()
    assert_no_secret(captured.out + captured.err)
    return json.loads(captured.out) if captured.out else None, captured.err


# What is asked of GitHub, and what comes back


@both_mint_functions
def test_a_mint_returns_what_github_granted(mint, function):
    mint.github = FakeGitHub({POST_TOKEN: {**GRANTED, "repositories": [{"name": "NN"}, {"name": "nn-gdocs"}]}})
    token = getattr(mint, function)()
    assert (token.role, token.token, token.expires_at) == (ROLE, TOKEN, EXPIRES_AT)
    assert (token.permissions, token.repository_selection, token.repositories) == ({"contents": "write"}, "selected", ("NN", "nn-gdocs"))
    shown = token.to_json()
    assert set(shown) == {"role", "expires_at", "permissions", "repository_selection", "repositories"}
    assert_no_secret(repr(token) + str(token) + json.dumps(shown))


@pytest.mark.parametrize("left_out", [{}, {"permissions": None, "repositories": None}], ids=["missing", "null"])
def test_what_github_leaves_out_is_empty_or_none(mint, left_out):
    mint.github = FakeGitHub({POST_TOKEN: {"token": TOKEN, **left_out}})
    token = mint.uncached()
    assert (token.expires_at, token.permissions, token.repository_selection, token.repositories) == ("", {}, "", None)


@pytest.mark.parametrize(
    "narrowing", [{}, {"repositories": ["NN"]}, {"permissions": {"contents": "read"}}, {"repositories": ["NN", "x"], "permissions": {"contents": "read"}}]
)
@both_mint_functions
def test_a_mint_makes_the_two_promised_calls(mint, function, narrowing):
    getattr(mint, function)(**narrowing)
    first, second = mint.github.requests
    assert [(request.get_method(), request.full_url) for request in (first, second)] == BOTH_CALLS
    assert first.data is None
    assert (None if second.data is None else json.loads(second.data)) == (narrowing or None)
    assert len(mint.openssl.calls) == 1


@both_mint_functions
def test_the_functions_send_names_and_levels_to_github_as_they_are(mint, function):
    narrowing = {"repositories": ["nedsnodes/N N", ""], "permissions": {"Contents ": "none"}}
    getattr(mint, function)(**narrowing)
    assert json.loads(mint.github.requests[1].data) == narrowing


def decode(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def test_each_call_carries_a_jwt_for_the_app(mint):
    mint.uncached()
    for request in mint.github.requests:
        scheme, jwt = request.get_header("Authorization").split(" ")
        header, claims, signature = jwt.split(".")
        claims = json.loads(decode(claims))
        assert (scheme, json.loads(decode(header))["alg"], decode(signature)) == ("Bearer", "RS256", SIGNATURE)
        assert (str(claims["iss"]), claims["iat"]) == ("7", int(NOW) - 60)
        assert claims["iat"] < claims["exp"] <= claims["iat"] + 600


def test_the_jwt_is_signed_with_the_apps_key_by_the_real_openssl(mint, tmp_path):
    key, public, signature_file = mint.apps / f"{ROLE}.pem", tmp_path / "public.pem", tmp_path / "signature"
    subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", str(key)], check=True, capture_output=True)
    subprocess.run(["openssl", "pkey", "-in", str(key), "-pubout", "-out", str(public)], check=True, capture_output=True)
    mint.openssl = subprocess.run
    mint.uncached()
    signed, _, signature = mint.github.requests[0].get_header("Authorization").removeprefix("Bearer ").rpartition(".")
    signature_file.write_bytes(decode(signature))
    subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(public), "-signature", str(signature_file)], check=True, input=signed.encode())


# Errors


@both_mint_functions
@pytest.mark.parametrize("narrowing", [{"repositories": []}, {"permissions": {}}, {"repositories": [], "permissions": {"contents": "read"}}])
def test_an_empty_list_or_dict_is_refused_also_when_a_token_is_cached(mint, function, narrowing):
    mint.cached()
    asked = len(mint.github.requests)
    with pytest.raises(GitHubTokenMintError):
        getattr(mint, function)(**narrowing)
    assert len(mint.github.requests) == asked


@pytest.mark.parametrize(
    ("call", "answer", "unavailable"),
    [
        (GET_INSTALLATION, urllib.error.URLError("no route"), True),
        (POST_TOKEN, TimeoutError(), True),
        *((GET_INSTALLATION, status, True) for status in (429, 500)),
        (POST_TOKEN, 503, True),
        *((GET_INSTALLATION, status, False) for status in (401, 403, 404)),
        (POST_TOKEN, 422, False),
        *((GET_INSTALLATION, body, False) for body in (b"", b"<html>", b"[1]", b"\xff")),
    ],
    ids=repr,
)
def test_a_failure_at_github_is_unavailable_only_when_nothing_is_wrong_here(mint, call, answer, unavailable):
    mint.github = FakeGitHub({call: answer})
    with pytest.raises(GitHubTokenMintError) as caught:
        mint.uncached()
    assert isinstance(caught.value, GitHubUnavailableError) == unavailable
    assert len(mint.github.requests) == BOTH_CALLS.index(call) + 1  # nothing is tried again


@pytest.mark.parametrize(("answer", "error"), [(500, GitHubUnavailableError), ({**GRANTED, "permissions": []}, GitHubTokenMintError)])
def test_a_failure_with_a_cache_file_raises_the_same_and_caches_nothing(mint, answer, error):
    mint.github = FakeGitHub({POST_TOKEN: answer})
    with pytest.raises(error):
        mint.cached()
    assert not mint.cache.exists()


@pytest.mark.parametrize(
    ("call", "answer"),
    [(GET_INSTALLATION, {}), (GET_INSTALLATION, {"id": "42"}), (POST_TOKEN, {}), (POST_TOKEN, {"token": ""}), (POST_TOKEN, {"token": 5})],
)
def test_an_answer_without_a_usable_id_or_token_is_an_error(mint, call, answer):
    mint.github = FakeGitHub({call: answer})
    with pytest.raises(GitHubTokenMintError) as caught:
        mint.uncached()
    assert not isinstance(caught.value, GitHubUnavailableError)


BROKEN_CONNECTIONS = [
    http.client.IncompleteRead(b'{"token": "' + TOKEN.encode(), 100),
    ConnectionResetError(104, "Connection reset by peer"),
]


@pytest.mark.parametrize("call", BOTH_CALLS)
@pytest.mark.parametrize("error", BROKEN_CONNECTIONS, ids=repr)
def test_a_connection_that_breaks_during_the_answer_means_github_is_unavailable(mint, call, error):
    mint.github = FakeGitHub({call: error})
    with pytest.raises(GitHubUnavailableError) as caught:
        mint.uncached()
    assert_no_secret(str(caught.value) + repr(caught.value))
    assert len(mint.github.requests) == BOTH_CALLS.index(call) + 1


class BrokenBody(io.BytesIO):
    def read(self, *args):
        raise http.client.IncompleteRead(b"", 100)


@pytest.mark.parametrize("status", [502, 404])
def test_an_error_answer_that_breaks_off_is_still_a_mint_error(mint, status):
    mint.github = FakeGitHub({GET_INSTALLATION: urllib.error.HTTPError("https://api.github.com", status, "error", {}, BrokenBody())})
    with pytest.raises(GitHubTokenMintError) as caught:
        mint.uncached()
    # For a 404 that breaks off, the contract doesn't say which of the two errors it is.
    assert status == 404 or isinstance(caught.value, GitHubUnavailableError)


MALFORMED_FIELDS = [
    *({"permissions": value} for value in (["contents"], [], "", 5)),
    *({"repositories": value} for value in ({"name": "NN"}, "", [{"name": "NN"}, "nn-gdocs"])),
]


@pytest.mark.parametrize("fields", MALFORMED_FIELDS, ids=json.dumps)
def test_malformed_permissions_or_repositories_are_a_mint_error(mint, fields):
    mint.github = FakeGitHub({POST_TOKEN: {**GRANTED, **fields}})
    with pytest.raises(GitHubTokenMintError) as caught:
        mint.uncached()
    assert not isinstance(caught.value, GitHubUnavailableError)
    assert_no_secret(str(caught.value) + repr(caught.value))


# The App's files and openssl


@pytest.mark.parametrize("role", ["tools", "nn-", "nn-Tools", "nn--x", "../nn-tools", "nn-tools\n", ""], ids=repr)
def test_a_role_that_is_not_an_app_slug_is_an_error(mint, capsys, role):
    with pytest.raises(GitHubTokenMintError):
        mint.uncached(role)
    assert mint.cli(role) == 2
    assert output(capsys)[0]["output_state"] == "error"
    assert mint.github.requests == []


def test_a_role_that_ends_in_a_line_break_is_an_error_even_with_app_files_of_that_name(mint):
    write_app(mint.apps, f"{ROLE}\n")
    with pytest.raises(GitHubTokenMintError):
        mint.uncached(f"{ROLE}\n")
    assert mint.github.requests == []


@pytest.mark.parametrize("metadata", ["{not json", "[7]", "{}", '{"id": "7"}', '{"id": true}', '{"id": 0}'])
def test_a_bad_app_file_is_an_error(mint, metadata):
    write_app(mint.apps, metadata=metadata)
    with pytest.raises(GitHubTokenMintError):
        mint.uncached()
    assert mint.github.requests == []


def test_the_default_folder_of_the_apps_files():
    assert Path(GITHUB_APP_FOLDER) == Path.home() / ".config" / "nedsnodes" / "github-apps"


def test_a_missing_app_file_lists_the_roles_this_machine_has(mint):
    write_app(mint.apps, "nn-other")
    with pytest.raises(GitHubTokenMintError) as caught:
        mint.uncached("nn-absent")
    assert ROLE in str(caught.value) and "nn-other" in str(caught.value)


@pytest.mark.parametrize("missing", ["the key", "the folder"])
def test_a_missing_key_or_folder_is_an_error(mint, tmp_path, missing):
    if missing == "the key":
        (mint.apps / f"{ROLE}.pem").unlink()
    else:
        mint.apps = tmp_path / "absent"
    with pytest.raises(GitHubTokenMintError):
        mint.uncached()


@pytest.mark.parametrize("role", ["nn-merge", "nn-review1"])
@pytest.mark.parametrize("has_json", [True, False])
def test_the_merge_gates_roles_name_the_program_to_use_instead(mint, role, has_json):
    if has_json:
        (mint.apps / f"{role}.json").write_text('{"id": 5}', encoding="utf-8")
    with pytest.raises(GitHubTokenMintError, match="/usr/local/bin/nn-merge-gate") as caught:
        mint.uncached(role)
    assert "copy" in str(caught.value)


SIGNING_FAILURES = [
    FakeOpenssl(1, b""),
    FakeOpenssl(1),
    FakeOpenssl(0, b""),
    FakeOpenssl(error=FileNotFoundError("openssl")),
    FakeOpenssl(error=subprocess.TimeoutExpired("openssl", 30)),
]


@pytest.mark.parametrize("openssl", SIGNING_FAILURES, ids=["exit 1", "exit 1 with output", "no output", "missing", "timeout"])
def test_a_failure_to_sign_is_an_error(mint, openssl):
    mint.openssl = openssl
    with pytest.raises(GitHubTokenMintError) as caught:
        mint.uncached()
    assert not isinstance(caught.value, GitHubUnavailableError)
    assert mint.github.requests == []


# The cache file


@pytest.mark.parametrize(("seconds_left", "reused"), [(3600, True), (600, True), (599, False), (-5, False)])
def test_a_cached_token_is_reused_with_at_least_10_minutes_left(mint, seconds_left, reused):
    first = mint.cached()
    mint.now = NOW + 3600 - seconds_left
    second = mint.cached()
    assert (len(mint.github.requests), len(mint.openssl.calls)) == ((2, 1) if reused else (4, 2))
    assert second == first


def test_a_refresh_returns_and_caches_the_new_token(mint):
    mint.cached()
    mint.now += 3600
    mint.github = FakeGitHub({POST_TOKEN: {**GRANTED, "token": "ghs_second", "expires_at": "2027-01-15T10:00:00Z"}})
    assert [mint.cached().token for _ in range(2)] == ["ghs_second"] * 2
    assert len(mint.github.requests) == 2


def test_a_reused_token_needs_no_app_files(mint, tmp_path):
    first = mint.cached()
    mint.apps = tmp_path / "absent"
    assert mint.cached() == first


NARROW = {"repositories": ["NN", "x"], "permissions": {"contents": "read", "issues": "write"}}


def test_the_order_of_repositories_and_permissions_does_not_matter(mint):
    mint.cached(**NARROW)
    mint.cached(repositories=["x", "NN"], permissions={"issues": "write", "contents": "read"})
    assert len(mint.github.requests) == 2


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ({}, NARROW),
        (NARROW, {}),
        ({}, {"repositories": ["NN"]}),
        ({}, {"permissions": {"contents": "read"}}),
        ({"repositories": ["NN", "x"]}, {"repositories": ["NN"]}),
        ({"permissions": {"contents": "write"}}, {"permissions": {"contents": "read"}}),
        ({}, {"role": "nn-other"}),
    ],
)
def test_a_token_cached_for_another_request_is_not_reused(mint, first, second):
    write_app(mint.apps, "nn-other")
    mint.cached(**first)
    mint.cached(**second)
    assert len(mint.github.requests) == 4
    mint.cached(**second)
    assert len(mint.github.requests) == 4


@pytest.mark.parametrize("expires_at", [None, "soon"])
def test_a_token_with_no_valid_expiry_is_returned_but_never_reused(mint, expires_at):
    answer = {name: value for name, value in {**GRANTED, "expires_at": expires_at}.items() if value is not None}
    mint.github = FakeGitHub({POST_TOKEN: answer})
    assert mint.cached().token == TOKEN
    assert mint.cached().token == TOKEN
    assert len(mint.github.requests) == 4


@pytest.mark.parametrize("damage", ["", "[]", "{}", "half", b"\xff\xfe", "unreadable"], ids=repr)
def test_a_damaged_or_unreadable_cache_file_is_replaced(mint, damage):
    mint.cached()
    content = mint.cache.read_bytes()
    if damage == "unreadable":
        mint.cache.chmod(0)
    elif damage == "half":
        mint.cache.write_bytes(content[: len(content) // 2])
    else:
        mint.cache.write_bytes(damage if isinstance(damage, bytes) else damage.encode())
    assert mint.cached().token == TOKEN
    assert len(mint.github.requests) == 4
    mint.cached()
    assert len(mint.github.requests) == 4


def test_the_cache_file_is_its_owners_only_whatever_its_mode_was(mint):
    mint.cached()
    assert mint.cache.stat().st_mode & 0o777 == 0o600
    mint.cache.chmod(0o644)
    mint.now += 3600
    mint.cached()
    assert mint.cache.stat().st_mode & 0o777 == 0o600


def test_a_missing_cache_folder_is_created_open_to_its_owner_only(mint, tmp_path):
    mint.cache = tmp_path / "new" / "token.json"
    old_umask = os.umask(0)
    try:
        mint.cached()
    finally:
        os.umask(old_umask)
    assert mint.cache.parent.stat().st_mode & 0o777 == 0o700
    assert [path.name for path in mint.cache.parent.iterdir()] == ["token.json"]


def test_the_cache_file_is_replaced_whole_not_written_in_place(mint, tmp_path):
    mint.cached()
    old = mint.cache.read_bytes()
    opened_before = tmp_path / "what a reader that opened the old file sees"
    os.link(mint.cache, opened_before)
    mint.github = FakeGitHub({POST_TOKEN: {**GRANTED, "token": "ghs_another"}})
    mint.now += 3600
    mint.cached()
    assert opened_before.read_bytes() == old != mint.cache.read_bytes()


def test_a_cache_file_that_cannot_be_written_is_an_error_and_command_does_not_run(mint, tmp_path, capsys):
    (tmp_path / "file").write_text("", encoding="utf-8")
    mint.cache = tmp_path / "file" / "token.json"
    with pytest.raises(GitHubTokenMintError):
        mint.cached()
    assert mint.cli(ROLE, "--cache-file", str(mint.cache), "--", "gh") == 2
    assert output(capsys)[0]["output_state"] == "error" and mint.started == []


def test_a_run_writes_no_file_but_the_cache_file(mint, tmp_path):
    def files() -> set[Path]:
        return {path for path in tmp_path.rglob("*") if path.is_file()}

    before = files()
    mint.uncached()
    assert files() == before
    mint.cached()
    assert files() == {*before, mint.cache}


# The environment of COMMAND


def test_the_environment_has_only_the_new_token():
    assert set(GITHUB_CREDENTIAL_VARIABLES) == {"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"}
    token = GitHubToken(ROLE, TOKEN, EXPIRES_AT, {}, "all", None)
    base = {"PATH": "/bin", "GH_HOST": "x", **dict.fromkeys(GITHUB_CREDENTIAL_VARIABLES, "old")}
    before = dict(base)
    assert build_github_token_environment(token, base) == {"PATH": "/bin", "GH_HOST": "x", "GH_TOKEN": TOKEN}
    assert base == before


# The command


def test_without_a_command_it_reports_what_was_granted(mint, capsys):
    mint.github = FakeGitHub({POST_TOKEN: {**GRANTED, "repositories": [{"name": "NN"}]}})
    assert mint.cli(ROLE) == 0
    assert output(capsys) == (
        {
            "output_state": "minted",
            "role": ROLE,
            "command": [],
            "reasons": [],
            "warnings": [],
            "expires_at": EXPIRES_AT,
            "permissions": {"contents": "write"},
            "repository_selection": "selected",
            "repositories": ["NN"],
        },
        "",
    )


def test_a_cached_token_is_reported_as_minted_without_asking_github(mint, capsys):
    for _ in range(2):
        assert mint.cli(ROLE, "--cache-file", str(mint.cache)) == 0
        assert output(capsys)[0]["output_state"] == "minted"
    assert len(mint.github.requests) == 2


def test_command_gets_its_arguments_unchanged_and_the_token_only_in_its_environment(mint, capsys):
    before = dict(os.environ)
    command = ["gh", "--repos", "x", "--help", "--", "--permissions", ""]
    mint.cli(
        ROLE,
        "--repos",
        "NN,nn-gdocs.x_1",
        "--permissions",
        "contents=read,pull_requests=admin",
        "--",
        *command,
        base_environment={"A": "1", "GITHUB_TOKEN": "old"},
    )
    assert mint.started == [(command, {"A": "1", "GH_TOKEN": TOKEN})]
    assert json.loads(mint.github.requests[1].data) == {
        "repositories": ["NN", "nn-gdocs.x_1"],
        "permissions": {"contents": "read", "pull_requests": "admin"},
    }
    assert output(capsys) == (None, "")
    assert dict(os.environ) == before
    assert_no_secret(repr([arguments for arguments, _ in mint.openssl.calls]))


def test_command_replaces_the_process_and_keeps_its_output_exit_and_environment(mint, tmp_path):
    program = tmp_path / "mint_then_run.py"
    program.write_text(
        "import json, subprocess, sys\n"
        "from pathlib import Path\n"
        "from nn.identity_and_security.github_token_mint.github_token_mint import run_github_token_mint_cli\n"
        f"answers = {{'GET': {{'id': 42}}, 'POST': {GRANTED!r}}}\n"
        "run_github_token_mint_cli(\n"
        "    sys.argv[1:],\n"
        f"    app_folder=Path({str(mint.apps)!r}),\n"
        "    open_url=lambda request, timeout: (200, json.dumps(answers[request.get_method()]).encode()),\n"
        "    run=lambda arguments, **options: subprocess.CompletedProcess(arguments, 0, stdout=b'signature', stderr=b''),\n"
        f"    clock=lambda: {NOW},\n"
        ")\n",
        encoding="utf-8",
    )
    script = 'echo "$$ $GH_TOKEN ${GITHUB_TOKEN-unset} $KEPT"; echo problem >&2; exit 7'
    process = subprocess.Popen(
        [sys.executable, str(program), ROLE, "--", "sh", "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "GITHUB_TOKEN": "old", "KEPT": "kept"},
    )
    out, err = process.communicate(timeout=60)
    assert (process.returncode, out, err) == (7, f"{process.pid} {TOKEN} unset kept\n", "problem\n")


def returns(arguments, environment):
    return None


def not_found(arguments, environment):
    raise FileNotFoundError(2, "No such file or directory", arguments[0])


@pytest.mark.parametrize("failure", ["GitHub", "malformed", "openssl", "unexpected", returns, not_found])
def test_every_failure_is_one_reason_on_stdout_and_stderr(mint, capsys, failure):
    exec_command = failure if callable(failure) else None
    if failure == "GitHub":
        mint.github = FakeGitHub({GET_INSTALLATION: 404})
    elif failure == "malformed":
        mint.github = FakeGitHub({POST_TOKEN: {**GRANTED, "permissions": []}})
    elif failure == "openssl":
        mint.openssl = SIGNING_FAILURES[0]
    elif failure == "unexpected":
        mint.github = FakeGitHub({POST_TOKEN: RuntimeError(TOKEN)})
    assert mint.cli(ROLE, "--", "gh", "secret-argument", exec_command=exec_command, base_environment={}) == 2
    result, stderr = output(capsys)
    assert set(result) == {"output_state", "role", "command", "reasons", "warnings"}
    assert (result["output_state"], result["role"], result["command"], result["warnings"]) == ("error", ROLE, ["gh"], [])
    (reason,) = result["reasons"]
    assert stderr.startswith("github_token_mint") and reason in stderr
    assert mint.started == []


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--repos", "NN"],
        [ROLE, "--"],
        [ROLE, "gh"],
        [ROLE, "--bogus"],
        *([ROLE, "--repos", value] for value in ("", "nedsnodes/NN", "N\nN", "N N")),
        *([ROLE, "--permissions", value] for value in ("", "contents", "contents=none", "Contents=read", "contents\n=read", "contents= read")),
    ],
    ids=repr,
)
def test_bad_arguments_print_the_usage_and_ask_github_nothing(mint, capsys, arguments):
    with pytest.raises(SystemExit) as exited:
        run_github_token_mint_cli(arguments, exec_command=mint.start, **mint.fakes())
    result, stderr = output(capsys)
    assert (exited.value.code, result) == (2, None)
    assert "usage" in stderr.lower()
    assert mint.github.requests == []


@pytest.mark.parametrize(
    ("arguments", "named"),
    [
        (["--repos", "NN", "--repos", "nn-gdocs"], "--repos"),
        (["--repos=NN", "--repos", "NN"], "--repos"),
        (["--permissions", "contents=read", "--permissions", "issues=write"], "--permissions"),
        (["--cache-file", "first", "--cache-file", "second"], "--cache-file"),
        *((["--permissions", f"contents=read,{again}"], "contents") for again in ("contents=write", "contents=read", "issues=read, contents=admin")),
    ],
    ids=repr,
)
def test_what_is_given_twice_is_a_bad_argument_and_the_reason_names_it(mint, capsys, tmp_path, monkeypatch, arguments, named):
    monkeypatch.chdir(tmp_path)  # where a cache file would be written
    before = set(tmp_path.rglob("*"))
    assert mint.cli(ROLE, "--bogus") == 2
    usage = output(capsys)[1].splitlines()
    assert mint.cli(ROLE, *arguments) == 2
    result, stderr = output(capsys)
    assert result is None and "usage" in stderr.lower()
    assert named in "\n".join(line for line in stderr.splitlines() if line not in usage)
    assert mint.github.requests == [] and set(tmp_path.rglob("*")) == before


def test_spaces_and_line_breaks_around_a_whole_name_or_pair_are_ignored(mint):
    assert mint.cli(ROLE, "--repos", " NN , x\n", "--permissions", "\ncontents=read ,\n issues=write ") == 0
    assert json.loads(mint.github.requests[1].data) == {"repositories": ["NN", "x"], "permissions": {"contents": "read", "issues": "write"}}


def test_help_exits_0(mint, capsys):
    with pytest.raises(SystemExit) as exited:
        run_github_token_mint_cli(["--help"], **mint.fakes())
    assert exited.value.code == 0 and "github_token_mint" in capsys.readouterr().out


# No secret in any message


def http_error(status: int, body: bytes) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://api.github.com", status, "error", {}, io.BytesIO(body))


def github_says(status: int, message: str) -> urllib.error.HTTPError:
    return http_error(status, json.dumps({"message": message}).encode())


def assert_no_part_shown(secret: str, text: str) -> None:
    """No 16 characters in a row of SECRET are in TEXT, spaces and line breaks aside."""
    joined = "".join(text.split())
    assert not [start for start in range(len(secret) - 15) if secret[start : start + 16] in joined]


def in_lines(text: str, length: int, separator: str = "\n") -> str:
    return separator.join(text[start : start + length] for start in range(0, len(text), length))


@pytest.mark.parametrize(
    ("answer_with", "echo"),
    [
        pytest.param(lambda text: http_error(401, text.encode()), lambda signature: signature, id="whole, not JSON"),
        pytest.param(urllib.error.URLError, lambda signature: signature, id="whole, in a connection reason"),
        *(
            pytest.param(lambda text: github_says(401, text), echo, id=name)
            for name, echo in {
                "whole": lambda signature: signature,
                "one line break": lambda signature: in_lines(signature, 180),
                "a line break in the first 16": lambda signature: f"{signature[:8]}\n{signature[8:]}",
                "lines of 64": lambda signature: in_lines(signature, 64, "\r\n"),
                "spaces": lambda signature: in_lines(signature, 10, " "),
                "first character missing": lambda signature: signature[1:],
                "last character missing": lambda signature: signature[:-1],
                "last 20 missing": lambda signature: signature[:-20],
                "only the first 16": lambda signature: signature[:16],
                "only 16 from the middle": lambda signature: signature[100:116],
            }.items()
        ),
    ],
)
def test_an_answer_that_repeats_the_signed_login_does_not_show_its_signature(mint, capsys, answer_with, echo):
    mint.openssl = FakeOpenssl(stdout=bytes(range(256)))  # as long as a real signature
    mint.uncached()
    jwt = mint.github.requests[0].get_header("Authorization").removeprefix("Bearer ")  # the fake clock makes every mint's login the same
    login, _, signature = jwt.rpartition(".")
    mint.github = FakeGitHub({GET_INSTALLATION: answer_with(f"bad login {login}.{echo(signature)}")})
    assert mint.cli(ROLE) == 2
    result, stderr = output(capsys)
    assert result["output_state"] == "error"
    assert_no_part_shown(signature, result["reasons"][0])
    assert_no_part_shown(signature, stderr)


@pytest.mark.parametrize("stderr", ["unable to load key: {key}", "first line\n{key}"])
def test_an_openssl_message_that_shows_the_key_does_not_reach_the_caller(mint, capsys, stderr):
    key = f"{KEY}fromTHEpemFILE"
    mint.openssl = FakeOpenssl(1, b"", stderr.format(key=key).encode())
    assert mint.cli(ROLE) == 2
    result, shown = output(capsys)
    assert result["output_state"] == "error"
    assert_no_part_shown(key, result["reasons"][0] + shown)
