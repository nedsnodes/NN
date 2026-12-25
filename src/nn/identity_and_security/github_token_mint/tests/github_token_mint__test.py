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

from nn.identity_and_security.github_token_mint import github_token_mint as mint
from nn.identity_and_security.github_token_mint.github_token_mint import (
    GitHubApp,
    GitHubToken,
    GitHubTokenMintError,
    GitHubUnavailableError,
    build_github_token_environment,
    call_github_api,
    mint_cached_github_token,
    mint_github_token,
    read_github_app,
    run_github_token_mint_cli,
    sign_github_app_jwt,
)

TOKEN = "ghs_SECRETtokenVALUE0123456789"
SIGNATURE = b"\x01\x02signature-bytes"
NOW = 1_800_000_000.0  # 2027-01-15T08:00:00Z
EXPIRES_AT = "2027-01-15T09:00:00Z"
INSTALLATION_PATH = "/orgs/nedsnodes/installation"
ACCESS_TOKENS_PATH = "/app/installations/42/access_tokens"


def write_app(folder: Path, slug: str = "nn-tools", metadata: object = None, key: bool = True) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{slug}.json").write_text(json.dumps({"id": 7, "slug": slug} if metadata is None else metadata), encoding="utf-8")
    if key:
        (folder / f"{slug}.pem").write_text("not a real key\n", encoding="utf-8")


def fake_openssl(*args, **kwargs):
    return subprocess.CompletedProcess(args[0], 0, stdout=SIGNATURE, stderr=b"")


class FakeGitHub:
    """Answers GitHub calls by (method, path); a value that is an int is an HTTP error status."""

    def __init__(self, answers: dict | None = None):
        self.answers = {
            ("GET", INSTALLATION_PATH): {"id": 42},
            ("POST", ACCESS_TOKENS_PATH): {
                "token": TOKEN,
                "expires_at": EXPIRES_AT,
                "permissions": {"contents": "write", "metadata": "read"},
                "repository_selection": "selected",
            },
            **(answers or {}),
        }
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        path = request.full_url.removeprefix(mint.GITHUB_API_URL)
        answer = self.answers[(request.get_method(), path)]
        if isinstance(answer, tuple):
            status, body = answer
            raise urllib.error.HTTPError(request.full_url, status, "error", {}, io.BytesIO(body))
        if isinstance(answer, Exception):
            raise answer
        return 200, answer if isinstance(answer, bytes) else json.dumps(answer).encode()


def http_error(status: int, message: str = "nope") -> tuple[int, bytes]:
    return status, json.dumps({"message": message}).encode()


def mint_with(tmp_path: Path, github: FakeGitHub | None = None, **kwargs) -> GitHubToken:
    write_app(tmp_path)
    return mint_github_token("nn-tools", app_folder=tmp_path, open_url=github or FakeGitHub(), run=fake_openssl, clock=lambda: NOW, **kwargs)


def run_cli(tmp_path: Path, argv: list[str], github: FakeGitHub | None = None, **kwargs):
    write_app(tmp_path)
    calls = []

    def exec_command(command, environment):
        calls.append((command, environment))
        raise SystemExit(0)  # a real exec never returns

    options = {"app_folder": tmp_path, "open_url": github or FakeGitHub(), "run": fake_openssl, "clock": lambda: NOW, "exec_command": exec_command}
    options.update(kwargs)
    return run_github_token_mint_cli(argv, **options), calls


# read_github_app


def test_read_github_app_reads_id_and_key(tmp_path):
    write_app(tmp_path)
    assert read_github_app("nn-tools", tmp_path) == GitHubApp(slug="nn-tools", app_id=7, key_path=tmp_path / "nn-tools.pem")


@pytest.mark.parametrize("role", ["tools", "nn-", "nn-Tools", "../nn-tools", "nn-tools/../x", "nn--x"])
def test_read_github_app_refuses_non_slug(tmp_path, role):
    with pytest.raises(GitHubTokenMintError, match="isn't an NN App slug"):
        mint.read_github_app(role, tmp_path)


def test_read_github_app_missing_json_lists_known_roles(tmp_path):
    write_app(tmp_path, "nn-merge")
    with pytest.raises(GitHubTokenMintError, match="Known roles here: nn-merge.*nn-leader copies"):
        read_github_app("nn-tools", tmp_path)


def test_read_github_app_missing_folder(tmp_path):
    with pytest.raises(GitHubTokenMintError, match="Known roles here: none"):
        read_github_app("nn-tools", tmp_path / "absent")


def test_read_github_app_unreadable_json(tmp_path):
    write_app(tmp_path)
    (tmp_path / "nn-tools.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(GitHubTokenMintError, match="can't read App file"):
        read_github_app("nn-tools", tmp_path)


@pytest.mark.parametrize("metadata", [{"slug": "nn-tools"}, {"id": "7"}, {"id": True}, {"id": 0}, ["id", 7]])
def test_read_github_app_needs_numeric_id(tmp_path, metadata):
    write_app(tmp_path, metadata=metadata)
    with pytest.raises(GitHubTokenMintError, match='no numeric "id"'):
        read_github_app("nn-tools", tmp_path)


def test_read_github_app_missing_key(tmp_path):
    write_app(tmp_path, key=False)
    with pytest.raises(GitHubTokenMintError, match="no private key .*over SSH"):
        read_github_app("nn-tools", tmp_path)


# sign_github_app_jwt


def decode_segment(segment: str) -> dict:
    return json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))


def test_sign_github_app_jwt_claims_and_signature():
    calls = []

    def run(*args, **kwargs):
        calls.append((args, kwargs))
        return fake_openssl(*args, **kwargs)

    jwt = sign_github_app_jwt(GitHubApp("nn-tools", 7, Path("/keys/nn-tools.pem")), NOW, run)
    header, payload, signature = jwt.split(".")
    assert decode_segment(header) == {"alg": "RS256", "typ": "JWT"}
    assert decode_segment(payload) == {"iat": int(NOW) - 60, "exp": int(NOW) - 60 + 540, "iss": 7}
    assert base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)) == SIGNATURE
    (argv,), kwargs = calls[0]
    assert argv == ["openssl", "dgst", "-sha256", "-sign", "/keys/nn-tools.pem"] and kwargs["input"] == f"{header}.{payload}".encode()


def test_sign_github_app_jwt_with_real_openssl_verifies(tmp_path):
    key = tmp_path / "key.pem"
    subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", str(key)], check=True, capture_output=True)
    subprocess.run(["openssl", "pkey", "-in", str(key), "-pubout", "-out", str(tmp_path / "public.pem")], check=True, capture_output=True)
    jwt = sign_github_app_jwt(GitHubApp("nn-tools", 7, key), NOW)
    signing_input, _, signature = jwt.rpartition(".")
    (tmp_path / "signature").write_bytes(base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)))
    verified = subprocess.run(
        ["openssl", "dgst", "-sha256", "-verify", str(tmp_path / "public.pem"), "-signature", str(tmp_path / "signature")],
        check=False,
        input=signing_input.encode(),
        capture_output=True,
    )
    assert verified.returncode == 0, verified.stdout


@pytest.mark.parametrize(
    ("error", "message"),
    [(FileNotFoundError(), "openssl isn't on PATH"), (subprocess.TimeoutExpired("openssl", 30), "openssl failed to run \\(TimeoutExpired\\)")],
)
def test_sign_github_app_jwt_openssl_cannot_run(error, message):
    def run(*args, **kwargs):
        raise error

    with pytest.raises(GitHubTokenMintError, match=message):
        sign_github_app_jwt(GitHubApp("nn-tools", 7, Path("k.pem")), NOW, run)


@pytest.mark.parametrize(("returncode", "stdout"), [(1, b""), (0, b"")])
def test_sign_github_app_jwt_openssl_fails(returncode, stdout):
    def run(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], returncode, stdout=stdout, stderr=b"Could not read private key\nmore")

    with pytest.raises(GitHubTokenMintError, match=f"couldn't sign with k.pem \\(exit {returncode}\\)"):
        sign_github_app_jwt(GitHubApp("nn-tools", 7, Path("k.pem")), NOW, run)


# call_github_api


JWT = "header.payload.SECRETjwtSIGNATURE"


@pytest.mark.parametrize(
    ("path", "answer", "message"),
    [
        (INSTALLATION_PATH, http_error(401, "bad credentials"), "rejected nn-tools's JWT .*HTTP 401: bad credentials.*date -u.*tell nn-leader"),
        (INSTALLATION_PATH, http_error(404), "isn't installed on the nedsnodes organization.*Only the user installs Apps"),
        (ACCESS_TOKENS_PATH, http_error(404), "HTTP 404 on POST .*Tell tools_manager"),
        (
            ACCESS_TOKENS_PATH,
            http_error(422, "not granted"),
            "refused to narrow nn-tools's token .*HTTP 422: not granted.*To see its permissions, run it with only ROLE.*gh api installation/repositories",
        ),
        (INSTALLATION_PATH, http_error(403), "HTTP 403 .*rate-limited or refused"),
        (INSTALLATION_PATH, http_error(429), "HTTP 429 .*rate-limited or unavailable"),
        (INSTALLATION_PATH, http_error(502), "HTTP 502 .*rate-limited or unavailable"),
        (INSTALLATION_PATH, (418, b"<html>teapot</html>"), "HTTP 418 on GET .*\\(no message\\)"),
        (INSTALLATION_PATH, urllib.error.URLError("Name or service not known"), "didn't get a complete answer from GitHub .*Name or service not known"),
        (INSTALLATION_PATH, TimeoutError(), "didn't get a complete answer from GitHub .*TimeoutError"),
        (INSTALLATION_PATH, b"<html>", "wasn't a JSON object"),
        (INSTALLATION_PATH, b"[1, 2]", "wasn't a JSON object"),
    ],
)
def test_call_github_api_failures_name_the_cause_and_hide_the_jwt(path, answer, message):
    method = "GET" if path == INSTALLATION_PATH else "POST"
    github = FakeGitHub({(method, path): answer})
    with pytest.raises(GitHubTokenMintError, match=message) as caught:
        call_github_api(method, path, JWT, github, None, "nn-tools")
    assert "SECRETjwt" not in str(caught.value)
    # Only an outage, timeout, 429 or 5xx is "unavailable" (an outside_dependency_test then says it couldn't tell); 403 may be a real refusal.
    status = answer[0] if isinstance(answer, tuple) else None
    unavailable = isinstance(answer, (urllib.error.URLError, TimeoutError)) or status == 429 or (status or 0) >= 500
    assert isinstance(caught.value, GitHubUnavailableError) == unavailable


def test_call_github_api_sends_bearer_jwt_and_json_body():
    github = FakeGitHub()
    call_github_api("POST", ACCESS_TOKENS_PATH, JWT, github, {"repositories": ["NN"]}, "nn-tools")
    request = github.requests[0]
    assert request.get_header("Authorization") == f"Bearer {JWT}" and request.get_header("Content-type") == "application/json"
    assert json.loads(request.data) == {"repositories": ["NN"]}


# mint_github_token


def test_mint_github_token_returns_token_and_what_it_may_do(tmp_path):
    github = FakeGitHub()
    token = mint_with(tmp_path, github)
    assert token == GitHubToken("nn-tools", TOKEN, EXPIRES_AT, {"contents": "write", "metadata": "read"}, "selected", None)
    assert github.requests[1].data is None
    assert TOKEN not in repr(token) and TOKEN not in json.dumps(token.to_json())


def test_mint_github_token_narrows_repositories_and_permissions(tmp_path):
    answer = {
        "token": TOKEN,
        "expires_at": EXPIRES_AT,
        "permissions": {"contents": "read"},
        "repository_selection": "selected",
        "repositories": [{"name": "NN"}],
    }
    github = FakeGitHub({("POST", ACCESS_TOKENS_PATH): answer})
    token = mint_with(tmp_path, github, repositories=["NN"], permissions={"contents": "read"})
    assert json.loads(github.requests[1].data) == {"repositories": ["NN"], "permissions": {"contents": "read"}}
    assert token.repositories == ("NN",) and token.permissions == {"contents": "read"}


@pytest.mark.parametrize("installation", [{}, {"id": "42"}, {"id": True}])
def test_mint_github_token_installation_without_id(tmp_path, installation):
    with pytest.raises(GitHubTokenMintError, match="installation answer .* had no numeric id"):
        mint_with(tmp_path, FakeGitHub({("GET", INSTALLATION_PATH): installation}))


@pytest.mark.parametrize("answer", [{}, {"token": ""}, {"token": 5}])
def test_mint_github_token_answer_without_token(tmp_path, answer):
    with pytest.raises(GitHubTokenMintError, match="access-token answer .* had no token"):
        mint_with(tmp_path, FakeGitHub({("POST", ACCESS_TOKENS_PATH): answer}))


# mint_cached_github_token


def mint_cached(tmp_path, github, cache, clock=NOW, **kwargs):
    write_app(tmp_path / "apps")
    return mint_cached_github_token("nn-tools", cache, app_folder=tmp_path / "apps", open_url=github, run=fake_openssl, clock=lambda: clock, **kwargs)


def test_mint_cached_github_token_writes_mode_600_then_reuses(tmp_path):
    cache = tmp_path / "state" / "nn-tools.token.json"
    github = FakeGitHub()
    first = mint_cached(tmp_path, github, cache)
    assert cache.stat().st_mode & 0o777 == 0o600 and len(github.requests) == 2
    second = mint_cached(tmp_path, github, cache)
    assert second == first and len(github.requests) == 2
    assert list(cache.parent.iterdir()) == [cache]


def test_mint_cached_github_token_mints_again_near_expiry(tmp_path):
    cache = tmp_path / "token.json"
    github = FakeGitHub()
    mint_cached(tmp_path, github, cache)
    mint_cached(tmp_path, github, cache, clock=NOW + 3600 - mint.TOKEN_CACHE_MIN_REMAINING_S + 1)
    assert len(github.requests) == 4


def test_mint_cached_github_token_mints_again_for_another_request(tmp_path):
    cache = tmp_path / "token.json"
    github = FakeGitHub()
    mint_cached(tmp_path, github, cache)
    mint_cached(tmp_path, github, cache, repositories=["NN"])
    assert len(github.requests) == 4 and json.loads(cache.read_text())["request"]["repositories"] == ["NN"]


@pytest.mark.parametrize(
    "content", ["{not json", "[]", '{"request": 1}', json.dumps({"request": {"role": "nn-tools", "repositories": None, "permissions": None}, "token": TOKEN})]
)
def test_mint_cached_github_token_unreadable_cache_is_a_miss(tmp_path, content):
    cache = tmp_path / "token.json"
    cache.write_text(content, encoding="utf-8")
    github = FakeGitHub()
    assert mint_cached(tmp_path, github, cache).token == TOKEN
    assert len(github.requests) == 2 and json.loads(cache.read_text())["expires_at"] == EXPIRES_AT


def test_mint_cached_github_token_unwritable_cache(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    with pytest.raises(GitHubTokenMintError, match="minted nn-tools's token but couldn't write the cache"):
        mint_cached(tmp_path, FakeGitHub(), blocker / "token.json")


def test_mint_cached_github_token_failed_replace_leaves_no_token_file(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "occupant").write_text("", encoding="utf-8")  # a non-empty directory where the cache file should be: os.replace fails
    with pytest.raises(GitHubTokenMintError, match="couldn't write the cache"):
        mint_cached(tmp_path, FakeGitHub(), cache)
    assert sorted(path.name for path in tmp_path.iterdir()) == ["apps", "cache"]


# build_github_token_environment


def test_build_github_token_environment_replaces_every_github_credential():
    token = GitHubToken("nn-tools", TOKEN, EXPIRES_AT, {}, "all", None)
    base = {"PATH": "/bin", "GH_TOKEN": "old", "GITHUB_TOKEN": "old", "GH_ENTERPRISE_TOKEN": "old", "GITHUB_ENTERPRISE_TOKEN": "old"}
    assert build_github_token_environment(token, base) == {"PATH": "/bin", "GH_TOKEN": TOKEN}
    assert base["GH_TOKEN"] == "old"


# run_github_token_mint_cli


def assert_no_secret(capsys):
    captured = capsys.readouterr()
    assert TOKEN not in captured.out and TOKEN not in captured.err
    return captured


def test_cli_without_command_reports_minted(tmp_path, capsys):
    code, calls = run_cli(tmp_path, ["nn-tools"])
    captured = assert_no_secret(capsys)
    result = json.loads(captured.out)
    assert code == 0 and not calls
    assert result["output_state"] == "minted" and result["expires_at"] == EXPIRES_AT and result["permissions"]["contents"] == "write"


def test_cli_runs_command_with_token_in_its_environment_only(tmp_path, capsys):
    seen = []

    def exec_command(command, environment):
        seen.append((command, environment))
        raise SystemExit(0)  # a real exec never returns

    argv = ["nn-tools", "--repos", "NN", "--", "gh", "pr", "list", "--", "x"]
    with pytest.raises(SystemExit):
        run_cli(tmp_path, argv, exec_command=exec_command, base_environment={"GITHUB_TOKEN": "old", "HOME": "/h"})
    assert seen == [(["gh", "pr", "list", "--", "x"], {"HOME": "/h", "GH_TOKEN": TOKEN})]
    assert assert_no_secret(capsys).out == ""


def test_cli_passes_command_options_through(tmp_path):
    seen = []
    code, _ = run_cli(
        tmp_path, ["nn-tools", "--", "gh", "--repos", "x"], exec_command=lambda command, environment: seen.append((command, environment)), base_environment={}
    )
    assert seen == [(["gh", "--repos", "x"], {"GH_TOKEN": TOKEN})]
    assert code == 2  # exec_command returned, which a real exec never does


def test_cli_command_that_returns_is_an_error(tmp_path, capsys):
    code, _ = run_cli(tmp_path, ["nn-tools", "--", "gh"], exec_command=lambda command, environment: None, base_environment={})
    result = json.loads(assert_no_secret(capsys).out)
    assert code == 2 and result["output_state"] == "error" and "returned instead of replacing this process" in result["reasons"][0]


def test_cli_command_not_found(tmp_path, capsys):
    def exec_command(command, environment):
        raise FileNotFoundError(2, "No such file or directory")

    code, _ = run_cli(tmp_path, ["nn-tools", "--", "no-such-cmd"], exec_command=exec_command, base_environment={})
    captured = assert_no_secret(capsys)
    result = json.loads(captured.out)
    assert code == 2 and "couldn't start 'no-such-cmd' (No such file or directory); the token was minted but nothing ran" in result["reasons"][0]
    assert captured.err.startswith("github_token_mint: couldn't start")


def test_cli_mint_failure_runs_nothing(tmp_path, capsys):
    code, calls = run_cli(tmp_path, ["nn-tools", "--", "gh"], github=FakeGitHub({("GET", INSTALLATION_PATH): http_error(404)}))
    result = json.loads(capsys.readouterr().out)
    assert code == 2 and not calls and result["output_state"] == "error" and "isn't installed" in result["reasons"][0]


def test_cli_unexpected_exception_exits_2(tmp_path, capsys):
    def broken(request, timeout):
        raise RuntimeError(TOKEN)

    code, _ = run_cli(tmp_path, ["nn-tools"], open_url=broken)
    result = json.loads(assert_no_secret(capsys).out)
    assert code == 2 and result["reasons"] == ["unexpected RuntimeError while minting nn-tools's token. Tell tools_manager, with this message."]


def test_cli_cache_file(tmp_path, capsys):
    cache = tmp_path / "cache" / "token.json"
    github = FakeGitHub()
    assert run_cli(tmp_path, ["nn-tools", "--cache-file", str(cache)], github=github)[0] == 0
    assert run_cli(tmp_path, ["nn-tools", "--cache-file", str(cache)], github=github)[0] == 0
    assert len(github.requests) == 2 and json.loads(cache.read_text())["token"] == TOKEN
    assert_no_secret(capsys)


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["nn-tools", "--"], "nothing after --"),
        (["nn-tools", "gh"], "unrecognized arguments: gh"),
        (["nn-tools", "--repos", "nedsnodes/NN"], "--repos takes repository names without the owner"),
        (["nn-tools", "--repos", ","], "--repos takes repository names"),
        (["nn-tools", "--permissions", "contents"], "--permissions takes NAME=LEVEL pairs"),
        (["nn-tools", "--permissions", "contents=none"], "--permissions takes NAME=LEVEL pairs"),
        (["nn-tools", "--permissions", ","], "--permissions needs at least one"),
        ([], "the following arguments are required: ROLE"),
    ],
)
def test_cli_usage_errors_exit_2(tmp_path, capsys, argv, message):
    with pytest.raises(SystemExit) as exited:
        run_cli(tmp_path, argv)
    captured = capsys.readouterr()
    assert exited.value.code == 2 and captured.out == "" and message in captured.err


def test_cli_help_exits_0(tmp_path, capsys):
    with pytest.raises(SystemExit) as exited:
        run_cli(tmp_path, ["--help"])
    assert exited.value.code == 0 and "never printed" in capsys.readouterr().out


def test_cli_parses_permissions_and_repositories(tmp_path):
    github = FakeGitHub()
    run_cli(tmp_path, ["nn-tools", "--repos", "NN, nn-gdocs", "--permissions", "contents=read,pull_requests=write"], github=github)
    assert json.loads(github.requests[1].data) == {"repositories": ["NN", "nn-gdocs"], "permissions": {"contents": "read", "pull_requests": "write"}}


def test_module_run_directly_points_at_the_package():
    completed = subprocess.run([sys.executable, mint.__file__], check=False, capture_output=True, text=True, env={**os.environ, "PYTHONSAFEPATH": "1"})
    assert (
        completed.returncode == 2 and "Run the package instead: uv run --project ~/NN python -m nn.identity_and_security.github_token_mint" in completed.stderr
    )


def test_parser_error_names_the_tool(capsys):
    with pytest.raises(SystemExit) as raised:
        mint.build_github_token_mint_parser().parse_args(["nn-tools", "--bogus"])
    assert raised.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1].startswith("github_token_mint: error: ")


@pytest.mark.parametrize("role", ["nn-merge", "nn-review1"])
def test_missing_gate_app_key_points_to_the_merge_gate_launcher(tmp_path, role):
    (tmp_path / f"{role}.json").write_text('{"id": 5}')
    with pytest.raises(mint.GitHubTokenMintError, match="sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review\\|merge") as info:
        mint.read_github_app(role, tmp_path)
    assert "Don't copy the key back" in str(info.value) and "nn-leader copies" not in str(info.value)


def test_missing_gate_app_key_inside_the_gate_says_how_to_restore_it(tmp_path, monkeypatch):
    monkeypatch.setattr(mint.Path, "home", classmethod(lambda cls: Path("/home/nn-merge-gate")))
    with pytest.raises(mint.GitHubTokenMintError, match="--copy-keys, or restore it") as info:
        mint.read_github_app("nn-merge", tmp_path)
    assert "nn-merge-gate review" not in str(info.value)


@pytest.mark.parametrize(
    ("filters", "needle"),
    [({"repositories": []}, "empty repositories list"), ({"permissions": {}}, "empty permissions mapping"), ({"repositories": ()}, "empty repositories")],
)
def test_an_empty_filter_is_refused_before_github_is_asked(tmp_path, filters, needle):
    github = FakeGitHub()
    with pytest.raises(mint.GitHubTokenMintError, match=needle):
        mint_with(tmp_path, github, **filters)
    assert github.requests == []


def test_an_empty_filter_never_reuses_a_cached_full_scope_token(tmp_path):
    cache = tmp_path / "state" / "nn-tools.token.json"
    github = FakeGitHub()
    mint_cached(tmp_path, github, cache)  # a full-scope token (no filters) is now cached
    with pytest.raises(mint.GitHubTokenMintError, match="empty repositories list"):
        mint_cached(tmp_path, github, cache, repositories=[])
    assert len(github.requests) == 2  # only the first mint's two calls


def test_none_filters_still_mean_no_filter(tmp_path):
    github = FakeGitHub()
    mint_with(tmp_path, github, repositories=None, permissions=None)
    assert github.requests[-1].data is None


# Failures of GitHub's answer, as each caller sees them (contract, section 2.3)

BROKEN_CONNECTIONS = [
    http.client.IncompleteRead(b'{"token": "' + TOKEN.encode(), 100),
    http.client.IncompleteRead(b""),
    ConnectionResetError(104, "Connection reset by peer"),
]
BOTH_CALLS = [("GET", INSTALLATION_PATH), ("POST", ACCESS_TOKENS_PATH)]
MALFORMED_FIELDS = [
    {"permissions": ["contents"]},
    {"permissions": []},
    {"permissions": "write"},
    {"permissions": ""},
    {"permissions": 5},
    {"repositories": {"name": "NN"}},
    {"repositories": {}},
    {"repositories": "NN"},
    {"repositories": 5},
    {"repositories": ["NN"]},
    {"repositories": [{"name": "NN"}, "nn-gdocs"]},
    {"repositories": [None]},
]


def mint_uncached(tmp_path, github):
    return mint_with(tmp_path, github)


def mint_through_cache(tmp_path, github):
    return mint_cached(tmp_path, github, tmp_path / "token.json")


both_mint_functions = pytest.mark.parametrize("mint_function", [mint_uncached, mint_through_cache])


def malformed_github(fields: dict) -> FakeGitHub:
    return FakeGitHub({("POST", ACCESS_TOKENS_PATH): {"token": TOKEN, "expires_at": EXPIRES_AT, **fields}})


@both_mint_functions
@pytest.mark.parametrize("call", BOTH_CALLS)
@pytest.mark.parametrize("error", BROKEN_CONNECTIONS, ids=repr)
def test_a_connection_that_breaks_during_the_answer_means_github_is_unavailable(tmp_path, mint_function, call, error):
    github = FakeGitHub({call: error})
    with pytest.raises(GitHubUnavailableError) as caught:
        mint_function(tmp_path, github)
    assert TOKEN not in str(caught.value) and TOKEN not in repr(caught.value)
    assert len(github.requests) == BOTH_CALLS.index(call) + 1  # nothing is tried again


class BrokenBody(io.BytesIO):
    def read(self, *args):
        raise http.client.IncompleteRead(b"", 100)


@both_mint_functions
@pytest.mark.parametrize(("status", "unavailable"), [(502, True), (404, None)])
def test_an_error_answer_that_breaks_off_is_still_a_mint_error(tmp_path, mint_function, status, unavailable):
    error = urllib.error.HTTPError("https://api.github.com", status, "error", {}, BrokenBody())
    with pytest.raises(GitHubTokenMintError) as caught:
        mint_function(tmp_path, FakeGitHub({("GET", INSTALLATION_PATH): error}))
    # For a 404 that breaks off, the contract doesn't say which of the two errors it is.
    assert unavailable is None or isinstance(caught.value, GitHubUnavailableError) == unavailable


@both_mint_functions
@pytest.mark.parametrize("fields", MALFORMED_FIELDS, ids=json.dumps)
def test_an_answer_with_malformed_permissions_or_repositories_is_a_mint_error(tmp_path, mint_function, fields):
    with pytest.raises(GitHubTokenMintError) as caught:
        mint_function(tmp_path, malformed_github(fields))
    assert not isinstance(caught.value, GitHubUnavailableError)
    assert TOKEN not in str(caught.value) and TOKEN not in repr(caught.value)


@pytest.mark.parametrize(
    "github",
    [
        *(pytest.param(FakeGitHub({("POST", ACCESS_TOKENS_PATH): error}), id=repr(error)) for error in BROKEN_CONNECTIONS),
        *(pytest.param(malformed_github(fields), id=json.dumps(fields)) for fields in MALFORMED_FIELDS),
    ],
)
def test_cli_reports_a_broken_or_malformed_answer_as_an_error_and_runs_nothing(tmp_path, capsys, github):
    code, calls = run_cli(tmp_path, ["nn-tools", "--", "gh"], github=github)
    captured = assert_no_secret(capsys)
    result = json.loads(captured.out)
    assert (code, result["output_state"], len(result["reasons"]), calls) == (2, "error", 1, [])
    assert captured.err.startswith("github_token_mint: ")


# No secret in any message (contract, section 2.1)


def assert_no_part_shown(secret: str, text: str, length: int = 16) -> None:
    """A message that was cut short may still show part of a secret."""
    shown = [secret[start : start + length] for start in range(len(secret) - length + 1) if secret[start : start + length] in text]
    assert not shown


@pytest.mark.parametrize("call", BOTH_CALLS)
@pytest.mark.parametrize(
    "answer_with",
    [
        pytest.param(lambda jwt: http_error(401, f"bad login {jwt}"), id="401"),
        pytest.param(lambda jwt: http_error(403, f"Bearer {jwt}, {jwt}"), id="403, twice"),
        pytest.param(lambda jwt: http_error(422, f"line\n{jwt}\nline"), id="422, between newlines"),
        pytest.param(lambda jwt: http_error(502, jwt), id="502"),
        pytest.param(lambda jwt: (401, f"<html>{jwt}".encode()), id="not JSON"),
        *(
            pytest.param(lambda jwt, before=before: http_error(401, "x" * before + jwt), id=f"after {before} letters")
            for before in (50, 150, 250, 450, 950, 5000)
        ),
        pytest.param(lambda jwt: urllib.error.URLError(f"failed: {jwt}"), id="a connection reason"),
    ],
)
def test_an_answer_that_repeats_the_signed_login_does_not_show_it(tmp_path, capsys, call, answer_with):
    first = FakeGitHub()
    mint_with(tmp_path, first)
    jwt = first.requests[0].get_header("Authorization").removeprefix("Bearer ")  # the fake clock makes every mint's login the same
    code, _ = run_cli(tmp_path, ["nn-tools"], github=FakeGitHub({call: answer_with(jwt)}))
    captured = assert_no_secret(capsys)
    assert (code, json.loads(captured.out)["output_state"]) == (2, "error")
    assert_no_part_shown(jwt, captured.out + captured.err)
    with pytest.raises(GitHubTokenMintError) as caught:
        mint_with(tmp_path, FakeGitHub({call: answer_with(jwt)}))
    assert_no_part_shown(jwt, str(caught.value) + repr(caught.value))


@pytest.mark.parametrize("returncode", [0, 1])
@pytest.mark.parametrize("stderr", ["unable to load key: {key}", "{key}\nunable to load key", "first line\n{key}"])
def test_an_openssl_message_that_shows_the_key_does_not_reach_the_caller(tmp_path, capsys, returncode, stderr):
    key = "SECRETkeyCONTENTfromTHEpemFILE"

    def run(arguments, **options):
        return subprocess.CompletedProcess(arguments, returncode, stdout=b"", stderr=stderr.format(key=key).encode())

    code, _ = run_cli(tmp_path, ["nn-tools"], run=run)
    captured = capsys.readouterr()
    assert (code, json.loads(captured.out)["output_state"]) == (2, "error")
    assert_no_part_shown(key, captured.out + captured.err)


def split_signature(jwt: str, separator: str, every: int) -> str:
    login, _, signature = jwt.rpartition(".")
    return f"{login}.{separator.join(signature[start : start + every] for start in range(0, len(signature), every))}"


def keep_of_signature(jwt: str, length: int) -> str:
    login, _, signature = jwt.rpartition(".")
    return f"{login}.{signature[:length]}"


@pytest.mark.parametrize("call", BOTH_CALLS)
@pytest.mark.parametrize("arrives_as", ["GitHub's message", "not JSON", "a connection reason"])
@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda jwt: split_signature(jwt, "\n", 180), id="one line break"),
        pytest.param(lambda jwt: split_signature(jwt, "\r\n", 64), id="lines of 64"),
        pytest.param(lambda jwt: split_signature(jwt, " ", 20), id="spaces"),
        pytest.param(lambda jwt: jwt[:-1], id="last character missing"),
        pytest.param(lambda jwt: jwt[:-20], id="last 20 missing"),
        pytest.param(lambda jwt: keep_of_signature(jwt, 17), id="first 17 of the signature"),
        pytest.param(lambda jwt: keep_of_signature(jwt, 16), id="first 16 of the signature"),
        pytest.param(lambda jwt: split_signature(jwt[:-20], "\n", 64), id="last 20 missing, in lines"),
    ],
)
def test_a_signed_login_that_comes_back_split_or_cut_short_does_not_show_its_signature(tmp_path, capsys, call, arrives_as, change):
    def run(arguments, **options):
        return subprocess.CompletedProcess(arguments, 0, stdout=bytes(range(256)), stderr=b"")  # as long as a real signature

    first = FakeGitHub()
    assert run_cli(tmp_path, ["nn-tools"], github=first, run=run)[0] == 0
    capsys.readouterr()
    jwt = first.requests[0].get_header("Authorization").removeprefix("Bearer ")  # the fake clock makes every mint's login the same
    echo = f"bad login {change(jwt)}"
    answer = {"GitHub's message": http_error(401, echo), "not JSON": (401, echo.encode()), "a connection reason": urllib.error.URLError(echo)}[arrives_as]
    code, _ = run_cli(tmp_path, ["nn-tools"], github=FakeGitHub({call: answer}), run=run)
    captured = assert_no_secret(capsys)
    result = json.loads(captured.out)
    assert (code, result["output_state"]) == (2, "error")
    signature = jwt.rpartition(".")[2]
    for text in (*result["reasons"], captured.err):
        assert_no_part_shown(signature, "".join(text.split()))
