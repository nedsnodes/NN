"""Tests github_account_token_store through its command (contract section 3), with fakes for the token folder, /proc, the prompt, GitHub and gh."""

from __future__ import annotations

import io
import json
import os
import re
import stat
import subprocess
import sys
from email.message import Message
from pathlib import Path

import pytest

from nn.identity_and_security.github_account_token_store.github_account_token_store import run_github_account_token_store_cli

ACCOUNT = "nn-claude"
GATE_ACCOUNTS = ["nn-codex", "nn-agy"]  # only the merge gate may hold their tokens
# Every token is made up, and none is part of another.
NEW = "github_pat_NEWmadeupmadeupmadeupmadeup1"
OLD = "github_pat_OLDmadeupmadeupmadeupmadeup2"
GH_SAVED = "github_pat_GHSAVEDmadeupmadeupmadeupmadeup3"
CODEX = "github_pat_CODEXmadeupmadeupmadeupmadeup4"
STRAY = "github_pat_STRAYmadeupmadeupmadeupmadeup5"
CALLER = "github_pat_CALLERmadeupmadeupmadeupmadeup6"
PERSON_SAVED = "gho_PERSONmadeupmadeupmadeupmadeup7"
CLASSIC = "ghp_CLASSICmadeupmadeupmadeupmadeup8"
SECRETS = [NEW, OLD, GH_SAVED, CODEX, STRAY, CALLER, PERSON_SAVED, CLASSIC]
PERSON = "a-person"
OTHER_MACHINE = "someone@other-machine"
CREDENTIAL_VARIABLES = ["GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"]
EXPIRY = "2027-03-25 08:00:00 UTC"

API = "https://api.github.com"
GET_USER = ("GET", f"{API}/user")
POSTS = [("POST", f"{API}/repos/nedsnodes/NN/{what}") for what in ("git/refs", "pulls")]
POST_CONTENTS = POSTS[0]
ALL_CALLS = [GET_USER, *POSTS]


def call_name(call: tuple[str, str]) -> str:
    return call[1].removeprefix(f"{API}/").replace("/", "-")


class FakeGitHub:
    """Knows the token NEW. An answer is a status, a (status, body) pair, or an exception to raise. Error bodies repeat the request's login."""

    def __init__(self, on_call):
        self.answers = {GET_USER: (200, {"login": ACCOUNT}), **dict.fromkeys(POSTS, 422)}
        self.more_headers = {}  # call: headers
        self.expiry = EXPIRY
        self.on_call = on_call
        self.calls = []
        self.time_limits = set()

    def __call__(self, request, timeout):
        self.on_call()
        self.time_limits.add(timeout)
        call = (request.get_method(), request.full_url)
        self.calls.append(call)
        login = request.get_header("Authorization") or ""
        answer = self.answers[call] if login.split()[-1:] == [NEW] else 401
        if isinstance(answer, Exception):
            raise answer
        status, body = answer if isinstance(answer, tuple) else (answer, {"message": f"you sent {login}"})
        headers = Message()  # finds a header in any letter case, as a real answer does
        if self.expiry:
            headers["GitHub-Authentication-Token-Expiration"] = self.expiry
        for name, value in self.more_headers.get(call, {}).items():
            headers[name] = value
        return status, headers, body if isinstance(body, bytes) else json.dumps(body).encode()


class FakeGh:
    """gh for github.com. As in the real one, a login makes its account active, and keeps the token in the keyring unless told to use hosts.yml."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.saved = {}  # account: (token, whether hosts.yml holds it)
        self.active = None
        self.failures = {}  # subcommand: a (exit code, stderr) pair, or an exception
        self.calls = []
        self.not_understood = []

    def sign_in(self, account: str, token: str, *, in_file: bool = True, active: bool = True) -> None:
        self.saved[account] = (token, in_file)
        if active:
            self.active = account
        self.write_hosts()

    def write_hosts(self) -> None:
        lines = ["github.com:", "    git_protocol: https", "    users:"]
        for account, (token, in_file) in self.saved.items():
            lines += [f"        {account}:"] + ([f"            oauth_token: {token}"] if in_file else [])
        lines.append(f"    user: {self.active}")
        token, in_file = self.saved[self.active]
        lines += [f"    oauth_token: {token}"] if in_file else []
        self.folder.mkdir(exist_ok=True)
        (self.folder / "hosts.yml").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def state(self) -> tuple:
        return dict(self.saved), self.active

    def __call__(self, arguments, *, input=None, env=None, **options):
        arguments = [str(argument) for argument in arguments]
        self.calls.append((arguments, env))
        words = " ".join(arguments[1:]).replace("=", " ").split()
        subcommand = words[1] if words[:1] == ["auth"] and len(words) > 1 else None
        if env is None or env.get("GH_CONFIG_DIR") != str(self.folder) or subcommand not in ("token", "login", "switch"):
            self.not_understood.append(arguments)
            return subprocess.CompletedProcess(arguments, 1, stdout="", stderr="unknown command")
        failure = self.failures.get(subcommand)
        if isinstance(failure, Exception):
            raise failure
        if failure:
            return subprocess.CompletedProcess(arguments, failure[0], stdout="", stderr=failure[1])
        user = next((words[index + 1] for index, word in enumerate(words[:-1]) if word in ("--user", "-u")), None)
        stdout = getattr(self, f"auth_{subcommand}")(words, user, input)
        if stdout is None:
            return subprocess.CompletedProcess(arguments, 1, stdout="", stderr=f"no oauth token found for github.com account {user}\n")
        return subprocess.CompletedProcess(arguments, 0, stdout=stdout, stderr="")

    def auth_token(self, words, user, given) -> str | None:
        user = user or self.active
        return f"{self.saved[user][0]}\n" if user in self.saved else None

    def auth_login(self, words, user, given) -> str | None:
        if "--with-token" not in words or (given or "").strip() != NEW:
            self.not_understood.append(words)
            return None
        self.sign_in(ACCOUNT, NEW, in_file="--insecure-storage" in words)
        return ""

    def auth_switch(self, words, user, given) -> str | None:
        if user not in self.saved:
            self.not_understood.append(words)
            return None
        self.active = user
        self.write_hosts()
        return ""


class FakeSsh:
    """The way to the second machine. Its answer is (exit code, stdout, stderr), or an exception to raise. A stdout that isn't text is sent as JSON."""

    def __init__(self, on_call):
        self.on_call = on_call
        self.answer = (0, self.result("stored", expires_at=EXPIRY, changed=True), "")
        self.calls = []  # arguments and options

    @staticmethod
    def result(state: str, *reasons: str, **more) -> dict:
        return {"output_state": state, "account": ACCOUNT, "reasons": list(reasons), "warnings": [], **more}

    def __call__(self, arguments, **options):
        self.calls.append((arguments, options))
        self.on_call()
        if isinstance(self.answer, Exception):
            raise self.answer
        code, stdout, stderr = self.answer
        return subprocess.CompletedProcess(arguments, code, stdout=stdout if isinstance(stdout, str) else json.dumps(stdout), stderr=stderr)


class Machine:
    """One machine. run() checks what holds for every run, and that nothing was written before the last question to GitHub."""

    def __init__(self, root: Path, capsys: pytest.CaptureFixture):
        self.root = root / "machine"
        self.tokens = self.root / "nedsnodes"
        self.processes = self.root / "proc"
        (self.processes / "self").mkdir(parents=True)
        self.capsys = capsys
        self.gh = FakeGh(self.root / "gh")
        self.github = FakeGitHub(self.assert_nothing_written)
        self.at_ssh = []  # what this machine held at each call of ssh
        self.ssh = FakeSsh(lambda: self.at_ssh.append(self.snapshot()))
        self.time_limits = set()  # (program, seconds)
        self.typed = NEW
        self.prompts = 0
        self.before = None

    def token_file(self, account: str = ACCOUNT) -> Path:
        return self.tokens / f"{account}.token"

    def write_token(self, token: str = OLD, name: str = f"{ACCOUNT}.token", mode: int = 0o600) -> Path:
        self.tokens.mkdir(exist_ok=True)
        path = self.tokens / name
        path.write_text(token, encoding="utf-8")
        path.chmod(mode)
        return path

    def add_process(self, number: int, environment: dict[str, str], program: str = "python3", cwd: Path | None = None) -> Path:
        folder = self.processes / str(number)
        folder.mkdir()
        (folder / "environ").write_bytes(b"".join(f"{name}={value}\0".encode() for name, value in environment.items()))
        (folder / "comm").write_text(f"{program}\n", encoding="utf-8")
        (folder / "cwd").symlink_to(cwd or self.root)
        return folder

    def snapshot(self) -> tuple:
        """Everything on the machine: each path's mode, inode, time of change, and content or link target; and gh's logins."""
        paths = {}
        for path in [self.root, *sorted(self.root.rglob("*"))]:
            status = path.lstat()
            if path.is_symlink():
                content = os.readlink(path)
            elif path.is_file() and os.access(path, os.R_OK):
                content = path.read_bytes()
            else:
                content = None
            paths[str(path)] = (status.st_mode, status.st_ino, status.st_mtime_ns, content)
        return paths, self.gh.state()

    def assert_nothing_written(self) -> None:
        assert self.snapshot() == self.before

    def read_token(self, prompt: str) -> str:
        self.prompts += 1
        self.assert_nothing_written()
        if isinstance(self.typed, BaseException):
            raise self.typed
        return self.typed

    def run_program(self, arguments, **options):
        program = "ssh" if arguments[0] == "ssh" else "gh"
        self.time_limits.add((program, options.get("timeout")))
        return getattr(self, program)(arguments, **options)

    def run_raw(self, *arguments: str, **replaced_fakes) -> tuple[int, str, str]:
        """REPLACED_FAKES None leaves a fake out."""
        self.before = self.snapshot()
        self.capsys.readouterr()
        fakes = {
            "token_folder": self.tokens,
            "process_folder": self.processes,
            "read_token": self.read_token,
            "open_url": self.github,
            "run": self.run_program,
            "environment": {"GH_CONFIG_DIR": str(self.gh.folder), "HOME": str(self.root), "PATH": "/nowhere", **dict.fromkeys(CREDENTIAL_VARIABLES, CALLER)},
            **replaced_fakes,
        }
        try:
            code = run_github_account_token_store_cli(list(arguments), **{name: fake for name, fake in fakes.items() if fake is not None})
        except SystemExit as exited:
            code = exited.code
        out, err = self.capsys.readouterr()
        assert self.gh.not_understood == [], "the fake gh doesn't know this call, so the test shows nothing about the tool"
        shown = out + err + "".join(" ".join(called) for called, _ in [*self.gh.calls, *self.ssh.calls])
        assert [secret for secret in SECRETS if secret in shown] == []
        for _, environment in self.gh.calls:
            assert not set(CREDENTIAL_VARIABLES) & set(environment)
        assert set(self.github.calls) <= set(ALL_CALLS)  # so no other repository is asked about
        assert self.github.time_limits <= {30} and self.time_limits <= {("gh", 60), ("ssh", 300)}
        if "--also_on" not in arguments:
            assert self.ssh.calls == []
        return code, out, err

    def run(self, *arguments: str, **replaced_fakes) -> dict:
        """The JSON, once its state, exit code, account, reasons and stderr are found to agree."""
        ssh_calls = len(self.ssh.calls)
        code, out, err = self.run_raw(*arguments, **replaced_fakes)
        result = json.loads(out)
        assert isinstance(result, dict)
        state = result["output_state"]
        assert code == {"stored": 0, "unused": 0, "refused": 1, "still_used": 1, "error": 2}[state]
        assert result["account"] == arguments[-1]
        for name in ("reasons", "warnings"):
            assert isinstance(result[name], list)
            assert all(isinstance(text, str) for text in result[name])
        assert (result["reasons"] == []) == (state in ("stored", "unused"))
        if code:
            assert re.search(r"^github_account_token_store: ", err, re.MULTILINE)
        if state == "stored":
            assert isinstance(result["changed"], bool)
            assert result["expires_at"] == (self.github.expiry or "never")
        if state == "refused":
            assert result["changed"] is False
        if state == "error" and len(self.ssh.calls) > ssh_calls:  # only the other machine failed
            assert result["expires_at"] == (self.github.expiry or "never")
            assert isinstance(result["changed"], bool) and "also_on" not in result
        elif state == "error":
            assert "expires_at" not in result and ("changed" not in result or "--dry-run" in arguments)
        return result

    def assert_stored(self, account: str = ACCOUNT) -> None:
        path = self.token_file(account)
        assert path.read_text(encoding="utf-8").rstrip("\n") == NEW
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.fixture
def machine(tmp_path: Path, capsys: pytest.CaptureFixture) -> Machine:
    return Machine(tmp_path, capsys)


@pytest.fixture
def used_machine(machine: Machine) -> Machine:
    """The usual case: an old token in the file and in gh, where a person's account is the active one."""
    machine.write_token()
    machine.gh.sign_in(ACCOUNT, OLD)
    machine.gh.sign_in(PERSON, PERSON_SAVED)
    return machine


# Storing: the file


def test_stores_the_token_and_leaves_the_other_accounts_alone(machine: Machine):
    others = [machine.write_token(CODEX, f"{account}.token") for account in GATE_ACCOUNTS]
    result = machine.run(ACCOUNT)
    assert (result["output_state"], result["changed"]) == ("stored", True)
    machine.assert_stored()
    assert [path.read_text() for path in others] == [CODEX, CODEX]
    assert machine.prompts == 1
    assert set(machine.github.calls) == set(ALL_CALLS)


def test_creates_a_missing_folder_and_file(machine: Machine):
    assert not machine.tokens.exists()
    usual = os.umask(0)
    try:
        assert machine.run(ACCOUNT)["output_state"] == "stored"
    finally:
        os.umask(usual)
    machine.assert_stored()
    assert stat.S_IMODE(machine.tokens.stat().st_mode) == 0o700


@pytest.mark.parametrize("mode", [0o644, 0o400, 0o600])
def test_replaces_an_old_file_and_makes_it_private(machine: Machine, mode: int):
    machine.write_token(mode=mode)
    result = machine.run(ACCOUNT)
    assert (result["output_state"], result["changed"]) == ("stored", True)
    machine.assert_stored()


def test_replaces_the_file_whole(machine: Machine):
    """A reader that opened the old file still reads all of the old token."""
    machine.write_token()
    with machine.token_file().open(encoding="utf-8") as reader:
        machine.run(ACCOUNT)
        assert reader.read() == OLD


@pytest.mark.parametrize("typed", [f"  {NEW}  ", f"{NEW}\n", f"\r\n{NEW}\r\n"])
def test_drops_spaces_and_line_breaks_around_the_token(machine: Machine, typed: str):
    machine.typed = typed
    assert machine.run(ACCOUNT)["output_state"] == "stored"
    machine.assert_stored()


@pytest.mark.parametrize(
    ("given", "stored"),
    [(f"{NEW}\n", True), (f"  {NEW} \r\n{STRAY}\n", True), (NEW, True), (f"\n{NEW}\n", False), ("", False)],
    ids=["a line", "the first of two lines", "no line break", "an empty first line", "nothing"],
)
def test_reads_one_line_of_standard_input_that_is_no_terminal(used_machine: Machine, monkeypatch: pytest.MonkeyPatch, given: str, stored: bool):
    monkeypatch.setattr(sys, "stdin", io.StringIO(given))
    result = used_machine.run(ACCOUNT, read_token=None)
    if stored:
        assert result["output_state"] == "stored"
        used_machine.assert_stored()
    else:
        assert result["output_state"] in ("refused", "error")
        used_machine.assert_nothing_written()


@pytest.mark.parametrize("kind", ["absolute", "relative", "chain", "missing target"])
def test_a_link_stays_and_its_target_is_replaced(machine: Machine, kind: str):
    elsewhere = machine.root / "elsewhere"
    elsewhere.mkdir()
    machine.tokens.mkdir()
    target = elsewhere / "secret"
    if kind != "missing target":
        target.write_text(OLD)
        target.chmod(0o644)
    links = {machine.token_file(): "../elsewhere/secret" if kind == "relative" else str(target)}
    if kind == "chain":
        links = {machine.token_file(): str(elsewhere / "middle"), elsewhere / "middle": "secret"}
    for link, text in links.items():
        link.symlink_to(text)
    assert machine.run(ACCOUNT)["output_state"] == "stored"
    assert {link: os.readlink(link) for link in links} == links
    assert not target.is_symlink()
    machine.assert_stored()


def test_expiry_is_never_when_github_names_none(machine: Machine):
    machine.github.expiry = None
    assert machine.run(ACCOUNT)["expires_at"] == "never"


# Storing: everything that stops it before anything is written


def assert_stopped(machine: Machine, state: str) -> None:
    result = machine.run(ACCOUNT)
    machine.assert_nothing_written()
    assert result["output_state"] == state


@pytest.mark.parametrize(
    "typed",
    ["", "  \n", CLASSIC, f"{NEW} {STRAY}", f"{NEW}\n{STRAY}", f"{NEW} x", f"x{NEW}", f'"{NEW}"', f"GH_TOKEN={NEW}", NEW.upper()],
)
def test_refuses_what_is_not_one_github_pat_word(used_machine: Machine, typed: str):
    used_machine.typed = typed
    assert_stopped(used_machine, "refused")
    assert used_machine.prompts == 1


@pytest.mark.parametrize(("typed", "asks_github"), [("github_pat_", False), ("github_pat_a-b", False), ("github_pat_a", True), ("github_pat__1", True)])
def test_the_form_of_a_token_has_no_shortest_length(used_machine: Machine, typed: str, asks_github: bool):
    """GitHub knows none of these, so each is refused. The question is by whom."""
    used_machine.typed = typed
    assert_stopped(used_machine, "refused")
    assert bool(used_machine.github.calls) == asks_github


@pytest.mark.parametrize("call", ALL_CALLS, ids=call_name)
def test_refuses_a_token_that_github_answers_with_401(used_machine: Machine, call: tuple[str, str]):
    used_machine.github.answers[call] = 401
    assert_stopped(used_machine, "refused")


@pytest.mark.parametrize("login", [PERSON, "nn-codex", f"{ACCOUNT}-2"])
def test_refuses_a_token_of_another_account(used_machine: Machine, login: str):
    used_machine.github.answers[GET_USER] = (200, {"login": login})
    assert_stopped(used_machine, "refused")


@pytest.mark.parametrize("status", [403, 404])
@pytest.mark.parametrize("call", POSTS, ids=call_name)
def test_refuses_a_token_that_may_not_write(used_machine: Machine, call: tuple[str, str], status: int):
    used_machine.github.answers[call] = status
    assert_stopped(used_machine, "refused")


@pytest.mark.parametrize(
    ("headers", "state"),
    [({"X-RateLimit-Remaining": "0"}, "error"), ({"Retry-After": "60"}, "error"), ({"X-RateLimit-Remaining": "4999"}, "refused")],
    ids=["none remaining", "retry-after", "many remaining"],
)
@pytest.mark.parametrize("call", POSTS, ids=call_name)
def test_a_403_for_a_rate_limit_is_an_error_and_not_a_refusal(used_machine: Machine, call: tuple[str, str], headers: dict[str, str], state: str):
    used_machine.github.answers[call] = 403
    used_machine.github.more_headers[call] = headers
    assert_stopped(used_machine, state)


@pytest.mark.parametrize("answer", [429, 500, 503, 302, OSError("no answer"), TimeoutError("too slow")], ids=repr)
@pytest.mark.parametrize("call", ALL_CALLS, ids=call_name)
def test_any_other_answer_or_none_is_an_error(used_machine: Machine, call: tuple[str, str], answer):
    used_machine.github.answers[call] = answer
    assert_stopped(used_machine, "error")


@pytest.mark.parametrize("status", [403, 404])
def test_a_question_about_the_user_that_fails_is_an_error(used_machine: Machine, status: int):
    used_machine.github.answers[GET_USER] = status
    assert_stopped(used_machine, "error")


@pytest.mark.parametrize("status", [200, 201])
@pytest.mark.parametrize("call", POSTS, ids=call_name)
def test_a_write_that_github_accepts_is_an_error(used_machine: Machine, call: tuple[str, str], status: int):
    used_machine.github.answers[call] = (status, {})
    assert_stopped(used_machine, "error")


@pytest.mark.parametrize("body", [b"", b"<html>", b"\xff", [], {}, {"login": None}, None], ids=repr)
def test_an_unexpected_answer_about_the_user_is_an_error(used_machine: Machine, body):
    used_machine.github.answers[GET_USER] = (200, body)
    assert_stopped(used_machine, "error")


def test_an_error_leaves_a_missing_folder_missing(machine: Machine):
    machine.github.answers[POSTS[-1]] = 503
    assert_stopped(machine, "error")
    assert not machine.tokens.exists()


def test_an_old_file_that_cannot_be_read_is_an_error(used_machine: Machine):
    used_machine.token_file().chmod(0o000)
    assert_stopped(used_machine, "error")


def test_a_prompt_without_an_answer_is_an_error(used_machine: Machine):
    used_machine.typed = EOFError()
    assert_stopped(used_machine, "error")


def test_a_folder_that_cannot_be_written_is_an_error(used_machine: Machine):
    used_machine.tokens.chmod(0o500)
    try:
        assert_stopped(used_machine, "error")
    finally:
        used_machine.tokens.chmod(0o700)


def named_in(warnings: list[str], name: str) -> bool:
    return any(name in warning for warning in warnings)


OTHER_FILES = {"holds.token.bak": 0o600, "unreadable.token.bak": 0o000}


def write_other_files(machine: Machine) -> None:
    """Two files that a run which replaces OLD must warn of."""
    for name, mode in OTHER_FILES.items():
        machine.write_token(OLD, name, mode=mode)


def other_files_named_in(warnings: list[str]) -> list[str]:
    return [name for name in OTHER_FILES if named_in(warnings, name)]


# Storing: gh


@pytest.mark.parametrize("in_file", [True, False])
@pytest.mark.parametrize("active", [ACCOUNT, PERSON])
def test_gh_gets_the_token_where_it_kept_the_old_one(machine: Machine, active: str, in_file: bool):
    """The other login is kept the other way, so that only ACCOUNT's own place gives the right answer."""
    machine.write_token()
    machine.gh.sign_in(ACCOUNT, OLD, in_file=in_file)
    machine.gh.sign_in(PERSON, PERSON_SAVED, in_file=not in_file, active=active == PERSON)
    result = machine.run(ACCOUNT)
    assert (result["output_state"], result["changed"]) == ("stored", True)
    assert machine.gh.state() == ({ACCOUNT: (NEW, in_file), PERSON: (PERSON_SAVED, not in_file)}, active)
    machine.assert_stored()


def test_gh_gets_the_token_when_it_held_yet_another_one(machine: Machine):
    machine.write_token()
    machine.gh.sign_in(ACCOUNT, GH_SAVED)
    assert machine.run(ACCOUNT)["output_state"] == "stored"
    assert machine.gh.state() == ({ACCOUNT: (NEW, True)}, ACCOUNT)


@pytest.mark.parametrize("someone_signed_in", [True, False])
def test_gh_is_left_alone_when_the_account_is_not_signed_in(machine: Machine, someone_signed_in: bool):
    machine.write_token()
    if someone_signed_in:
        machine.gh.sign_in(PERSON, PERSON_SAVED)
    before = machine.snapshot()
    assert machine.run(ACCOUNT)["output_state"] == "stored"
    after = machine.snapshot()
    assert after[1] == before[1]
    assert {path: value for path, value in after[0].items() if "/gh" in path} == {path: value for path, value in before[0].items() if "/gh" in path}
    machine.assert_stored()


LOGIN_FAILURES = [(1, f"bad token {NEW}"), subprocess.TimeoutExpired(["gh"], 30, output=NEW), FileNotFoundError("gh")]


@pytest.mark.parametrize("failure", LOGIN_FAILURES, ids=["exit 1", "timeout", "not found"])
def test_after_a_failed_gh_step_the_file_is_stored_and_a_second_run_finishes(used_machine: Machine, failure):
    write_other_files(used_machine)
    used_machine.gh.failures["login"] = failure
    result = used_machine.run(ACCOUNT)
    assert result["output_state"] == "error"
    assert other_files_named_in(result["warnings"]) == list(OTHER_FILES)
    assert "stored" in " ".join(result["reasons"])
    used_machine.assert_stored()
    assert used_machine.gh.state() == ({ACCOUNT: (OLD, True), PERSON: (PERSON_SAVED, True)}, PERSON)

    used_machine.gh.failures.clear()
    result = used_machine.run(ACCOUNT)
    assert (result["output_state"], result["changed"]) == ("stored", True)
    assert used_machine.gh.state() == ({ACCOUNT: (NEW, True), PERSON: (PERSON_SAVED, True)}, PERSON)


def test_a_failed_switch_back_is_an_error_that_a_second_run_does_not_repair(used_machine: Machine):
    write_other_files(used_machine)
    used_machine.gh.failures["switch"] = (1, f"cannot switch {NEW}")
    result = used_machine.run(ACCOUNT)
    assert result["output_state"] == "error"
    assert other_files_named_in(result["warnings"]) == list(OTHER_FILES)
    reasons = " ".join(result["reasons"])
    assert "stored" in reasons
    assert "gh auth switch" in reasons and PERSON in reasons  # the command that switches back
    used_machine.assert_stored()

    used_machine.gh.failures.clear()
    result = used_machine.run(ACCOUNT)
    used_machine.assert_nothing_written()
    assert (result["output_state"], result["changed"]) == ("stored", False)
    assert used_machine.gh.active == ACCOUNT


DAMAGED_HOSTS_FILE = (1, "failed to create root command: failed to read configuration: invalid config file /somewhere/gh/hosts.yml: invalid yaml\n")


@pytest.mark.parametrize(
    "failure", [FileNotFoundError("gh"), subprocess.TimeoutExpired(["gh"], 60), DAMAGED_HOSTS_FILE], ids=["no gh", "timeout", "damaged hosts.yml"]
)
@pytest.mark.parametrize("option", [[], ["--dry-run"], ["--check"]], ids=["store", "dry run", "check"])
def test_when_gh_auth_token_fails_nothing_is_written(machine: Machine, option: list[str], failure: Exception | tuple[int, str]):
    """In the case without gh, nothing shows that anyone is signed in to it."""
    machine.write_token()
    write_other_files(machine)
    if not isinstance(failure, FileNotFoundError):
        machine.gh.sign_in(ACCOUNT, OLD)
    if failure == DAMAGED_HOSTS_FILE:
        (machine.gh.folder / "hosts.yml").write_text("github.com:\n    users:\n  damaged: [\n", encoding="utf-8")
    machine.gh.failures["token"] = failure
    result = machine.run(*option, ACCOUNT)
    machine.assert_nothing_written()
    assert result["output_state"] == "error"
    if option != ["--check"]:
        assert result["warnings"] == []


# Storing: a second run, and the warning


def test_a_second_run_with_the_same_token_writes_nothing(used_machine: Machine):
    assert used_machine.run(ACCOUNT)["changed"] is True
    result = used_machine.run(ACCOUNT)
    used_machine.assert_nothing_written()
    assert (result["output_state"], result["changed"]) == ("stored", False)


@pytest.mark.parametrize("mode", [0o644, 0o400])
def test_a_second_run_makes_the_file_private_again(used_machine: Machine, mode: int):
    used_machine.run(ACCOUNT)
    used_machine.token_file().chmod(mode)
    gh_before = used_machine.gh.state()
    result = used_machine.run(ACCOUNT)
    assert (result["output_state"], result["changed"]) == ("stored", True)
    used_machine.assert_stored()
    assert used_machine.gh.state() == gh_before


def test_a_second_run_makes_the_file_behind_a_link_private_again(machine: Machine):
    target = machine.write_token(NEW, "target", mode=0o644)
    machine.token_file().symlink_to("target")
    result = machine.run(ACCOUNT)
    assert (result["output_state"], result["changed"]) == ("stored", True)
    assert os.readlink(machine.token_file()) == "target"
    assert not target.is_symlink()
    machine.assert_stored()


@pytest.mark.parametrize("name", ["spare.token.bak", "nn-codex.token", "my.token"])
@pytest.mark.parametrize("content", [OLD, f"{OLD}\n", f"GH_TOKEN={OLD}\n"], ids=["alone", "line", "in a text"])
def test_warns_of_another_file_that_still_holds_the_old_token(machine: Machine, name: str, content: str):
    machine.write_token()
    other = machine.write_token(content, name)
    result = machine.run(ACCOUNT)
    assert result["output_state"] == "stored"
    assert named_in(result["warnings"], name)
    assert other.read_text() == content


def test_warns_of_each_other_file_that_cannot_be_read(machine: Machine):
    machine.write_token()
    unreadable = ["a.token.bak", "nn-codex.token"]
    for name in unreadable:
        machine.write_token(OLD, name, mode=0o000)
    machine.write_token(OLD, "z.token.bak")
    machine.write_token(OLD, "spare.txt", mode=0o000)
    result = machine.run(ACCOUNT)
    assert (result["output_state"], result["changed"]) == ("stored", True)
    assert [name for name in [*unreadable, "z.token.bak", "spare.txt"] if named_in(result["warnings"], name)] == [*unreadable, "z.token.bak"]
    machine.assert_stored()
    assert [stat.S_IMODE((machine.tokens / name).stat().st_mode) for name in unreadable] == [0, 0]


def test_warns_of_a_link_into_a_folder_that_cannot_be_opened(machine: Machine):
    machine.write_token()
    closed = machine.root / "closed"
    closed.mkdir()
    (closed / "file").write_text(STRAY)
    (machine.tokens / "spare.token.bak").symlink_to(closed / "file")
    closed.chmod(0o000)
    try:
        result = machine.run(ACCOUNT)
    finally:
        closed.chmod(0o700)
    assert result["output_state"] == "stored"
    assert named_in(result["warnings"], "spare.token.bak")


@pytest.mark.parametrize("when", ["first store", "second run", "only the mode", "dry run"])
def test_does_not_warn_when_no_token_was_replaced(machine: Machine, when: str):
    if when != "first store":
        machine.write_token(OLD if when == "dry run" else NEW, mode=0o644 if when == "only the mode" else 0o600)
    names = {"holds.token.bak": 0o600, "unreadable.token.bak": 0o000}
    for name, mode in names.items():
        machine.write_token(OLD if when == "dry run" else NEW, name, mode=mode)
    result = machine.run(*(["--dry-run"] if when == "dry run" else []), ACCOUNT)
    assert (result["output_state"], result["changed"]) == ("stored", when != "second run")
    assert [name for name in names if named_in(result["warnings"], name)] == []


def test_a_file_that_cannot_be_read_does_not_keep_the_token_from_the_other_machine(machine: Machine):
    machine.write_token()
    machine.write_token(STRAY, "spare.token.bak", mode=0o000)
    result = run_on_both(machine)
    assert result["output_state"] == "stored"
    assert named_in(result["warnings"], "spare.token.bak")
    assert_one_ssh_call(machine)


@pytest.mark.parametrize(("name", "content"), [("spare.token.bak", STRAY), ("spare.txt", OLD)])
def test_does_not_warn_of_other_files(machine: Machine, name: str, content: str):
    machine.write_token()
    machine.write_token(content, name)
    result = machine.run(ACCOUNT)
    assert result["output_state"] == "stored"
    assert not named_in(result["warnings"], name)


# --dry-run


def assert_dry_run(machine: Machine, state: str, *, changed: bool) -> None:
    result = machine.run("--dry-run", ACCOUNT)
    machine.assert_nothing_written()
    assert (result["output_state"], result["dry_run"], result["changed"]) == (state, True, changed)
    assert isinstance(result["planned_actions"], list)
    assert all(isinstance(action, str) for action in result["planned_actions"])
    assert machine.prompts == 1


def test_a_dry_run_checks_and_writes_nothing(used_machine: Machine):
    assert_dry_run(used_machine, "stored", changed=True)
    assert set(used_machine.github.calls) == set(ALL_CALLS)


def test_a_dry_run_does_not_create_the_folder(machine: Machine):
    assert_dry_run(machine, "stored", changed=True)
    assert not machine.tokens.exists()


def test_a_dry_run_says_that_only_gh_would_change(machine: Machine):
    machine.write_token(NEW)
    machine.gh.sign_in(ACCOUNT, OLD)
    assert_dry_run(machine, "stored", changed=True)


def test_a_dry_run_says_that_only_the_files_mode_would_change(machine: Machine):
    machine.write_token(NEW, mode=0o644)
    assert_dry_run(machine, "stored", changed=True)


def test_a_dry_run_says_that_nothing_would_change(machine: Machine):
    machine.write_token(NEW)
    machine.gh.sign_in(ACCOUNT, NEW)
    assert_dry_run(machine, "stored", changed=False)


def test_a_dry_run_refuses_a_bad_token(used_machine: Machine):
    used_machine.github.answers[POSTS[-1]] = 403
    assert_dry_run(used_machine, "refused", changed=False)


# --also_on


def run_on_both(machine: Machine, *options: str) -> dict:
    return machine.run(*options, "--also_on", OTHER_MACHINE, ACCOUNT)


def assert_one_ssh_call(machine: Machine) -> str:
    """The text for the other machine, once the call is found to be as promised."""
    [(arguments, options)] = machine.ssh.calls
    assert arguments[:-1] == ["ssh", "--", OTHER_MACHINE]
    assert options.get("env") is None
    assert options["input"].strip() == NEW
    assert arguments[-1].split()[-1] == ACCOUNT
    assert "--also_on" not in arguments[-1]
    return arguments[-1]


def test_the_other_machine_gets_the_token_as_input_once_this_one_is_done(used_machine: Machine):
    result = run_on_both(used_machine)
    assert (result["output_state"], result["changed"]) == ("stored", True)
    assert result["also_on"] == {OTHER_MACHINE: used_machine.ssh.answer[1]}
    assert "--dry-run" not in assert_one_ssh_call(used_machine)
    used_machine.assert_stored()
    assert used_machine.at_ssh == [used_machine.snapshot()]
    assert used_machine.prompts == 1


@pytest.mark.parametrize("options", [[], ["--dry-run"]], ids=["real", "dry run"])
@pytest.mark.parametrize("here", [True, False])
@pytest.mark.parametrize("there", [True, False])
def test_changed_is_true_when_either_machine_changes(machine: Machine, here: bool, there: bool, options: list[str]):
    machine.write_token(OLD if here else NEW)
    machine.ssh.answer = (0, FakeSsh.result("stored", expires_at=EXPIRY, changed=there), "")
    result = run_on_both(machine, *options)
    assert (result["output_state"], result["changed"]) == ("stored", here or there)
    if options or not here:
        machine.assert_nothing_written()
    assert_one_ssh_call(machine)


def test_a_dry_run_is_a_dry_run_on_the_other_machine_too(used_machine: Machine):
    used_machine.ssh.answer = (0, FakeSsh.result("stored", expires_at=EXPIRY, changed=True, dry_run=True, planned_actions=["write"]), "")
    result = run_on_both(used_machine, "--dry-run")
    used_machine.assert_nothing_written()
    assert (result["output_state"], result["dry_run"]) == ("stored", True)
    assert result["also_on"] == {OTHER_MACHINE: used_machine.ssh.answer[1]}
    assert assert_one_ssh_call(used_machine).split()[-2:] == ["--dry-run", ACCOUNT]


@pytest.mark.parametrize("options", [[], ["--dry-run"]], ids=["real", "dry run"])
@pytest.mark.parametrize("what", ["not a token", "another account", "no permission", "GitHub is down", "unreadable old file"])
def test_ssh_does_not_run_when_the_checks_here_fail(used_machine: Machine, what: str, options: list[str]):
    if what == "not a token":
        used_machine.typed = CLASSIC
    elif what == "another account":
        used_machine.github.answers[GET_USER] = (200, {"login": PERSON})
    elif what == "no permission":
        used_machine.github.answers[POSTS[-1]] = 403
    elif what == "GitHub is down":
        used_machine.github.answers[POSTS[-1]] = OSError("no answer")
    else:
        used_machine.token_file().chmod(0o000)
    assert run_on_both(used_machine, *options)["output_state"] in ("refused", "error")
    assert used_machine.ssh.calls == []
    used_machine.assert_nothing_written()


@pytest.mark.parametrize("what", ["folder", "login", "switch"])
def test_ssh_does_not_run_when_a_write_here_fails(used_machine: Machine, what: str):
    if what == "folder":
        used_machine.tokens.chmod(0o500)
    else:
        used_machine.gh.failures[what] = (1, "failed")
    try:
        assert run_on_both(used_machine)["output_state"] == "error"
    finally:
        used_machine.tokens.chmod(0o700)
    assert used_machine.ssh.calls == []


OTHER_REASON = "a reason from over there"
OTHER_WARNINGS = ["a warning from over there", "another one"]
OTHER_FAILURES = {
    "refused": (1, FakeSsh.result("refused", OTHER_REASON, changed=False), ""),
    "error": (2, {**FakeSsh.result("error", OTHER_REASON), "warnings": OTHER_WARNINGS}, ""),
    "refused with exit 0": (0, FakeSsh.result("refused", OTHER_REASON, changed=False), ""),
    "stored with exit 2": (2, {**FakeSsh.result("stored", expires_at=EXPIRY, changed=True), "warnings": OTHER_WARNINGS}, ""),
    "no connection": (255, "", "ssh: connect failed"),
    "not JSON": (0, "Welcome!", ""),
    "timeout": subprocess.TimeoutExpired(["ssh"], 60, output=NEW),
    "no ssh": FileNotFoundError("ssh"),
}


def warnings_from_the_other_machine(result: dict) -> list[str]:
    return [warning for warning in result["warnings"] if warning.startswith(f"{OTHER_MACHINE}: ")]


def expected_from_the_other_machine(failure: str) -> list[str]:
    return [f"{OTHER_MACHINE}: {warning}" for warning in OTHER_WARNINGS] if failure in ("error", "stored with exit 2") else []


@pytest.mark.parametrize("failure", OTHER_FAILURES)
def test_any_other_answer_from_the_other_machine_is_an_error(used_machine: Machine, failure: str):
    write_other_files(used_machine)
    used_machine.ssh.answer = OTHER_FAILURES[failure]
    result = run_on_both(used_machine)
    assert (result["output_state"], result["changed"]) == ("error", True)
    assert other_files_named_in(result["warnings"]) == list(OTHER_FILES)
    assert warnings_from_the_other_machine(result) == expected_from_the_other_machine(failure)
    reasons = " ".join(result["reasons"])
    assert "again" in reasons
    assert "this machine" in reasons.lower()  # that this one is done
    if OTHER_REASON in str(used_machine.ssh.answer):
        assert OTHER_REASON in reasons
    assert len(used_machine.ssh.calls) == 1
    used_machine.assert_stored()
    assert used_machine.gh.state() == ({ACCOUNT: (NEW, True), PERSON: (PERSON_SAVED, True)}, PERSON)


@pytest.mark.parametrize("failure", OTHER_FAILURES)
def test_a_dry_run_that_fails_on_the_other_machine_says_that_nothing_was_stored(used_machine: Machine, failure: str):
    used_machine.ssh.answer = OTHER_FAILURES[failure]
    result = run_on_both(used_machine, "--dry-run")
    used_machine.assert_nothing_written()
    assert result["output_state"] == "error"
    assert warnings_from_the_other_machine(result) == expected_from_the_other_machine(failure)
    reasons = " ".join(result["reasons"])
    assert "nothing" in reasons.lower()
    if OTHER_REASON in str(used_machine.ssh.answer):
        assert OTHER_REASON in reasons


def test_an_error_there_says_that_nothing_changed_here(machine: Machine):
    machine.write_token(NEW)
    machine.ssh.answer = (255, "", "ssh: connect failed")
    result = run_on_both(machine)
    assert (result["output_state"], result["changed"]) == ("error", False)


def test_the_same_command_again_finishes_the_other_machine(used_machine: Machine):
    good = used_machine.ssh.answer
    used_machine.ssh.answer = (255, "", "ssh: connect failed")
    assert run_on_both(used_machine)["output_state"] == "error"
    used_machine.ssh.answer = good
    assert run_on_both(used_machine)["output_state"] == "stored"
    used_machine.assert_nothing_written()
    assert len(used_machine.ssh.calls) == 2


@pytest.mark.parametrize(
    "answer",
    [
        (0, FakeSsh.result("stored", expires_at=EXPIRY, changed=True, note=f"got {NEW}"), f"got {NEW}"),
        (2, {**FakeSsh.result("error", f"cannot store {NEW}"), "warnings": [f"a file holds {NEW}"]}, f"got {NEW}"),
        (1, f"bash: {NEW}: not found", f"bash: {NEW}: not found"),
    ],
    ids=["stored", "error", "not JSON"],
)
def test_the_token_never_shows_when_the_other_machine_repeats_it(used_machine: Machine, answer: tuple):
    """run() looks for the token in everything that was shown."""
    used_machine.ssh.answer = answer
    run_on_both(used_machine)
    assert len(used_machine.ssh.calls) == 1


# --token_file


class OwnFile:
    """A file of the caller's own, on a machine whose usual file and gh must be left alone. The usual file can't even be read."""

    def __init__(self, machine: Machine):
        self.machine = machine
        self.path = machine.root / "own" / "some-file"
        machine.token_file().chmod(0o000)
        machine.write_token(OLD, "spare.token.bak")

    def write(self, content: str = OLD, name: str = "some-file") -> Path:
        self.path.parent.mkdir(exist_ok=True)
        path = self.path.parent / name
        path.write_text(content, encoding="utf-8")
        path.chmod(0o644)
        return path

    def run(self, *options: str, account: str = ACCOUNT) -> dict:
        """The result of a run that changed nothing outside the folder of the caller's file."""
        result = self.machine.run(*options, "--token_file", str(self.path), account)
        assert self.machine.gh.calls == []
        before, after = self.machine.before[0], self.machine.snapshot()[0]
        own = str(self.path.parent)
        changed = {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}
        assert {path for path in changed if not path.startswith(own)} <= {str(self.machine.root)}  # the folder that holds a new folder
        return result

    def assert_stored(self) -> None:
        assert self.path.read_text(encoding="utf-8").rstrip("\n") == NEW
        assert stat.S_IMODE(self.path.stat().st_mode) == 0o600


@pytest.fixture
def own_file(used_machine: Machine) -> OwnFile:
    return OwnFile(used_machine)


def test_token_file_replaces_only_that_file(own_file: OwnFile):
    own_file.write()
    other = own_file.write(OLD, "other.token")
    result = own_file.run()
    assert (result["output_state"], result["changed"]) == ("stored", True)
    assert not named_in(result["warnings"], "other.token")
    assert not named_in(result["warnings"], "spare.token.bak")
    assert other.read_text() == OLD
    own_file.assert_stored()
    assert set(own_file.machine.github.calls) == set(ALL_CALLS)

    again = own_file.run()
    own_file.machine.assert_nothing_written()
    assert (again["output_state"], again["changed"]) == ("stored", False)


@pytest.mark.parametrize(("account", "contents", "calls"), [("nn-codex", 403, [GET_USER, POSTS[1]]), ("nn-agy", 422, ALL_CALLS)])
def test_token_file_stores_the_tokens_of_the_merge_gate(own_file: OwnFile, account: str, contents: int, calls: list[tuple[str, str]]):
    """nn-codex's token may lack write access to contents, so GitHub isn't asked about it."""
    own_file.write()
    own_file.machine.github.answers.update({GET_USER: (200, {"login": account}), POST_CONTENTS: contents})
    assert own_file.run(account=account)["output_state"] == "stored"
    own_file.assert_stored()
    assert set(own_file.machine.github.calls) == set(calls)


def test_token_file_that_holds_the_token_already_is_made_private(own_file: OwnFile):
    own_file.write(NEW)
    result = own_file.run()
    assert (result["output_state"], result["changed"]) == ("stored", True)
    own_file.assert_stored()


def test_token_file_in_a_missing_folder_is_open_to_its_owner_only(own_file: OwnFile):
    usual = os.umask(0)
    try:
        assert own_file.run()["output_state"] == "stored"
    finally:
        os.umask(usual)
    own_file.assert_stored()
    assert stat.S_IMODE(own_file.path.parent.stat().st_mode) == 0o700


def test_token_file_that_is_a_link_stays_one(own_file: OwnFile):
    target = own_file.write(OLD, "target")
    own_file.path.symlink_to("target")
    assert own_file.run()["output_state"] == "stored"
    assert os.readlink(own_file.path) == "target"
    assert not target.is_symlink()
    own_file.assert_stored()


@pytest.mark.parametrize(("answer", "state"), [(403, "refused"), (401, "refused"), (503, "error")])
def test_token_file_is_not_written_when_a_check_fails(own_file: OwnFile, answer: int, state: str):
    own_file.write()
    own_file.machine.github.answers[POSTS[-1]] = answer
    assert own_file.run()["output_state"] == state
    own_file.machine.assert_nothing_written()


def test_token_file_that_cannot_be_read_is_an_error(own_file: OwnFile):
    own_file.write().chmod(0o000)
    assert own_file.run()["output_state"] == "error"
    own_file.machine.assert_nothing_written()


@pytest.mark.parametrize("content", [None, OLD, NEW], ids=["missing", "old", "same"])
def test_token_file_with_dry_run_writes_nothing(own_file: OwnFile, content: str | None):
    if content:
        own_file.write(content).chmod(0o600)
    result = own_file.run("--dry-run")
    own_file.machine.assert_nothing_written()
    assert (result["output_state"], result["dry_run"], result["changed"]) == ("stored", True, content != NEW)


# --check


def check(machine: Machine, account: str = ACCOUNT) -> dict:
    result = machine.run("--check", account)
    machine.assert_nothing_written()
    assert (machine.prompts, machine.github.calls) == (0, [])
    return result


@pytest.fixture
def checked_machine(machine: Machine) -> Machine:
    """A machine that has NEW stored for ACCOUNT and CODEX for nn-codex, and no file for nn-agy."""
    machine.write_token(NEW)
    machine.write_token(CODEX, "nn-codex.token")
    return machine


@pytest.mark.parametrize("account", [ACCOUNT, *GATE_ACCOUNTS])
def test_check_finds_nothing(checked_machine: Machine, account: str):
    checked_machine.write_token(GH_SAVED, "nn-agy.token")
    checked_machine.add_process(101, {"GH_TOKEN": NEW, "GITHUB_TOKEN": CODEX})
    checked_machine.add_process(102, {"GH_TOKEN": CLASSIC, "GITHUB_TOKEN": "", "OTHER": STRAY, "MY_GH_TOKEN": STRAY})
    checked_machine.add_process(103, {})
    checked_machine.gh.sign_in(ACCOUNT, NEW)
    assert check(checked_machine, account)["output_state"] == "unused"


@pytest.mark.parametrize("variable", CREDENTIAL_VARIABLES)
def test_check_lists_each_process_with_another_token(checked_machine: Machine, variable: str):
    folders = [checked_machine.root / "first-folder", checked_machine.root / "second-folder"]
    for folder in folders:
        folder.mkdir()
    fine = {name: NEW for name in CREDENTIAL_VARIABLES if name != variable}
    checked_machine.add_process(70101, {"HOME": "/x", **fine, variable: STRAY}, "claude", folders[0])
    checked_machine.add_process(70202, {**fine, variable: OLD}, "node", folders[1])
    checked_machine.add_process(70303, {**fine, variable: NEW}, "innocent")
    result = check(checked_machine)
    assert result["output_state"] == "still_used"
    for parts in (("70101", "claude", str(folders[0])), ("70202", "node", str(folders[1]))):
        assert any(all(part in reason for part in parts) for reason in result["reasons"])
    assert not any("70303" in reason for reason in result["reasons"])


def test_check_lists_a_process_with_the_token_of_an_account_whose_file_is_missing(checked_machine: Machine):
    checked_machine.token_file("nn-codex").unlink()
    checked_machine.add_process(70101, {"GH_TOKEN": CODEX})
    result = check(checked_machine)
    assert result["output_state"] == "still_used"
    assert any("70101" in reason for reason in result["reasons"])


def test_check_is_an_error_when_another_accounts_file_cannot_be_read(checked_machine: Machine):
    checked_machine.token_file("nn-codex").chmod(0o000)
    assert check(checked_machine)["output_state"] == "error"


def test_check_does_not_see_other_users_processes(checked_machine: Machine):
    (checked_machine.add_process(101, {"GH_TOKEN": STRAY}) / "environ").chmod(0o000)
    assert check(checked_machine)["output_state"] == "unused"


def test_check_goes_on_past_a_process_it_cannot_read(checked_machine: Machine):
    for number in (70101, 70202, 70303):
        checked_machine.add_process(number, {"GH_TOKEN": STRAY})
    (checked_machine.processes / "70202" / "environ").chmod(0o000)
    result = check(checked_machine)
    assert result["output_state"] == "still_used"
    assert [number for number in ("70101", "70202", "70303") if number in " ".join(result["reasons"])] == ["70101", "70303"]


@pytest.mark.parametrize("in_file", [True, False])
def test_check_lists_a_different_login_saved_by_gh(checked_machine: Machine, in_file: bool):
    checked_machine.gh.sign_in(ACCOUNT, GH_SAVED, in_file=in_file)
    checked_machine.gh.sign_in(PERSON, PERSON_SAVED)
    result = check(checked_machine)
    assert result["output_state"] == "still_used"
    assert any(re.search(r"\bgh\b", reason) for reason in result["reasons"])


def test_check_ignores_another_accounts_gh_login(checked_machine: Machine):
    checked_machine.gh.sign_in(PERSON, PERSON_SAVED)
    assert check(checked_machine)["output_state"] == "unused"


@pytest.mark.parametrize("content", [None, "", "\n"], ids=["missing", "empty", "blank"])
def test_check_without_a_stored_token_is_an_error(machine: Machine, content: str | None):
    machine.write_token(CODEX, "nn-codex.token")
    if content is not None:
        machine.write_token(content)
    assert check(machine)["output_state"] == "error"


def test_check_on_a_machine_without_proc_is_an_error(checked_machine: Machine):
    (checked_machine.processes / "self").rmdir()
    checked_machine.processes.rmdir()
    assert check(checked_machine)["output_state"] == "error"


# Arguments


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--check"],
        ["--dry-run"],
        [PERSON],
        ["nn-claud"],
        ["NN-CLAUDE"],
        ["nn-tools"],
        [""],
        ["--dry-run", "--check", ACCOUNT],
        [ACCOUNT, "nn-codex"],
        ["--check", "--also_on", OTHER_MACHINE, ACCOUNT],
        ["--also_on", OTHER_MACHINE],
        ["--token_file", "/nowhere/file"],
        ["--check", "--token_file", "/nowhere/file", ACCOUNT],
        ["--also_on", OTHER_MACHINE, "--token_file", "/nowhere/file", ACCOUNT],
    ],
    ids=" ".join,
)
def test_bad_arguments_show_the_usage(used_machine: Machine, arguments: list[str]):
    assert_bad_arguments(used_machine, *arguments)


def assert_bad_arguments(machine: Machine, *arguments: str) -> str:
    """What stderr says."""
    code, out, err = machine.run_raw(*arguments)
    assert (code, out) == (2, "")
    assert "usage" in err.lower()
    machine.assert_nothing_written()
    assert (machine.prompts, machine.github.calls, machine.gh.calls, machine.ssh.calls) == (0, [], [], [])
    return err


@pytest.mark.parametrize("option", [[], ["--dry-run"]], ids=["real", "dry run"])
@pytest.mark.parametrize(("account", "command"), [("nn-codex", "store_codex_token"), ("nn-agy", "store_agy_token")])
def test_the_merge_gates_tokens_are_not_stored_in_the_usual_place(used_machine: Machine, account: str, command: str, option: list[str]):
    assert command in assert_bad_arguments(used_machine, *option, account)


@pytest.mark.parametrize("option", [[], ["--dry-run"]], ids=["real", "dry run"])
@pytest.mark.parametrize("account", GATE_ACCOUNTS)
def test_the_other_accounts_tokens_never_go_to_another_machine(used_machine: Machine, account: str, option: list[str]):
    assert_bad_arguments(used_machine, *option, "--also_on", OTHER_MACHINE, account)


BAD_DESTINATIONS = ["", "@", "host", "a@", "@b", "a@b@c", "a@@b", "a b@c", "a@b c", "a@b\n", "\ta@b", "a\u00a0b@c", "-a@b", "-oProxyCommand=x@b"]


@pytest.mark.parametrize("destination", BAD_DESTINATIONS, ids=repr)
def test_a_malformed_destination_is_a_bad_argument(used_machine: Machine, destination: str):
    assert_bad_arguments(used_machine, f"--also_on={destination}", ACCOUNT)


def test_help(used_machine: Machine):
    code, out, _ = used_machine.run_raw("--help")
    assert code == 0
    assert "--check" in out
    assert "--dry-run" in out
    used_machine.assert_nothing_written()
    assert (used_machine.prompts, used_machine.github.calls, used_machine.gh.calls, used_machine.ssh.calls) == (0, [], [], [])
