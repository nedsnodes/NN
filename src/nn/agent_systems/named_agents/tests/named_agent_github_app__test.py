import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from nn.agent_systems.named_agents import named_agent_git_credential, named_agent_github_app
from nn.agent_systems.named_agents.named_agent_git_credential import answer_git_credential, parse_git_credential_request
from nn.agent_systems.named_agents.named_agent_github_app import (
    NamedAgentGitHubAppError,
    build_named_agent_github_app_environment,
    find_real_gh,
    named_agent_github_app_role,
    prepare_named_agent_github_app,
    read_named_agent_github_app_identity,
    write_named_agent_gh_shim,
)
from nn.identity_and_security.github_token_mint.github_token_mint import GitHubToken, GitHubTokenMintError

ROLE = "nn-trial"
TOKEN = GitHubToken(role=ROLE, token="ghs_minted", expires_at="2026-12-10T23:00:00Z", permissions={}, repository_selection="selected", repositories=None)


def write_script(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + text)
    path.chmod(0o755)
    return path


@pytest.fixture
def folders(tmp_path):
    """A real-gh folder whose gh prints its token, a fake python that says it minted, and an empty state folder."""
    real_gh = write_script(tmp_path / "usr-bin" / "gh", 'echo "real gh token=${GH_TOKEN:-none} args=$*"\n')
    python = write_script(tmp_path / "venv" / "python", 'echo "mint $*"\n')
    return {"real_gh": real_gh, "python": python, "state": tmp_path / "state", "apps": tmp_path / "apps"}


def run_shim(folders, environment):
    shim = folders["state"] / "agent" / "bin" / "gh"
    done = subprocess.run([str(shim), "pr", "list"], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", **environment}, check=True)
    return done.stdout.strip()


def test_the_shim_mints_only_in_its_own_session_and_never_over_a_callers_token(folders):
    environment = {"PATH": f"{folders['real_gh'].parent}:/usr/bin:/bin"}
    assert write_named_agent_gh_shim("agent", ROLE, str(folders["python"]), environment, folders["state"]) is True
    assert write_named_agent_gh_shim("agent", ROLE, str(folders["python"]), environment, folders["state"]) is False
    cache = folders["state"] / "agent" / "token-cache.json"
    minted = f"mint -P -m nn.identity_and_security.github_token_mint {ROLE} --cache-file {cache} -- {folders['real_gh']} pr list"
    assert run_shim(folders, {"NN_GITHUB_APP": ROLE}) == minted
    # The merge and review tools set GH_TOKEN to their own App's token: the shim must not replace it.
    assert run_shim(folders, {"NN_GITHUB_APP": ROLE, "GH_TOKEN": "ghs_merge"}) == "real gh token=ghs_merge args=pr list"
    assert run_shim(folders, {"NN_GITHUB_APP": ROLE, "GITHUB_TOKEN": "ghs_other"}) == "real gh token=none args=pr list"
    # A fork drops NN_GITHUB_APP, and another App's session names another role: neither mints this one.
    assert run_shim(folders, {}) == "real gh token=none args=pr list"
    assert run_shim(folders, {"NN_GITHUB_APP": "nn-other"}) == "real gh token=none args=pr list"
    assert oct((folders["state"] / "agent").stat().st_mode & 0o777) == "0o700"


def test_find_real_gh_skips_every_agents_shim(folders):
    other_shim = write_script(folders["state"] / "other-agent" / "bin" / "gh", "exit 9\n")
    path = os.pathsep.join([str(other_shim.parent), str(folders["real_gh"].parent)])
    assert find_real_gh({"PATH": path}, folders["state"]) == str(folders["real_gh"])
    with pytest.raises(NamedAgentGitHubAppError, match="gh is not on PATH"):
        find_real_gh({"PATH": str(other_shim.parent)}, folders["state"])


def test_role_needs_the_switch_in_nn_agents_json_and_both_key_files(folders, tmp_path):
    config = tmp_path / "nn-agents.json"
    assert named_agent_github_app_role("agent", config, folders["apps"]) is None  # no config: not switched
    agents = {"agent": {"github_account": "a", "github_app": True}, "nn-agent": {"github_account": "a", "github_app": True}, "off": {"github_account": "a"}}
    config.write_text(json.dumps({"agents": agents}))
    assert named_agent_github_app_role("off", config, folders["apps"]) is None
    assert named_agent_github_app_role("unlisted", config, folders["apps"]) is None
    folders["apps"].mkdir()
    (folders["apps"] / "nn-agent.pem").write_text("key")
    with pytest.raises(NamedAgentGitHubAppError, match="lacks nn-agent.pem or nn-agent.json"):
        named_agent_github_app_role("agent", config, folders["apps"])
    (folders["apps"] / "nn-agent.json").write_text("{}")
    assert named_agent_github_app_role("agent", config, folders["apps"]) == "nn-agent"
    assert named_agent_github_app_role("nn-agent", config, folders["apps"]) == "nn-agent"


def test_role_has_hyphens_where_the_agents_name_has_underscores(folders, tmp_path):
    config = tmp_path / "underscore-agents.json"
    config.write_text(json.dumps({"agents": {"test_systems_manager": {"github_account": "a", "github_app": True}}}))
    folders["apps"].mkdir()
    for ending in ("pem", "json"):
        (folders["apps"] / f"nn-test-systems-manager.{ending}").write_text("x")
    assert named_agent_github_app_role("test_systems_manager", config, folders["apps"]) == "nn-test-systems-manager"


class BotUserRun:
    """Answers gh api users/ROLE%5Bbot%5D, recording the token it was given."""

    def __init__(self, stdout=None, returncode=0):
        self.stdout = json.dumps({"login": f"{ROLE}[bot]", "id": 367572872}) if stdout is None else stdout
        self.returncode = returncode
        self.calls = []

    def __call__(self, command, **options):
        self.calls.append((command, options.get("env", {}).get("GH_TOKEN")))
        return subprocess.CompletedProcess(command, self.returncode, self.stdout, "not found")


def test_prepare_writes_the_shim_and_records_the_bot_user_once(folders, monkeypatch):
    monkeypatch.setattr(named_agent_github_app, "mint_cached_github_token", lambda role, cache, **_: TOKEN)
    environment = {"PATH": str(folders["real_gh"].parent), "GH_TOKEN": "github_pat_family"}
    run = BotUserRun()
    assert prepare_named_agent_github_app("agent", ROLE, "py", folders["state"], folders["apps"], run=run, environment=environment) is True
    assert run.calls == [([str(folders["real_gh"]), "api", f"users/{ROLE}%5Bbot%5D"], "ghs_minted")]
    assert read_named_agent_github_app_identity("agent", ROLE, folders["state"]) == 367572872
    assert read_named_agent_github_app_identity("agent", "nn-other", folders["state"]) is None
    # Second start: nothing to write, no GitHub lookup.
    assert prepare_named_agent_github_app("agent", ROLE, "py", folders["state"], folders["apps"], run=run, environment=environment) is False
    assert len(run.calls) == 1


def test_prepare_dry_run_writes_nothing(folders, monkeypatch):
    monkeypatch.setattr(named_agent_github_app, "mint_cached_github_token", lambda *_, **__: pytest.fail("a dry run must not write the token cache"))
    monkeypatch.setattr(named_agent_github_app, "mint_github_token", lambda role, **_: TOKEN)
    environment = {"PATH": str(folders["real_gh"].parent)}
    assert prepare_named_agent_github_app("agent", ROLE, "py", folders["state"], folders["apps"], run=BotUserRun(), environment=environment, dry_run=True)
    assert not folders["state"].exists()


@pytest.mark.parametrize(
    ("run", "message"),
    [
        (BotUserRun(returncode=1), "Check that the App nn-trial exists"),
        (BotUserRun(stdout=json.dumps({"login": "someone-else", "id": 1})), "gave no nn-trial[bot] user"),
        (BotUserRun(stdout="not json"), "gave no nn-trial[bot] user"),
    ],
)
def test_prepare_refuses_a_bot_user_it_cant_confirm(folders, monkeypatch, run, message):
    monkeypatch.setattr(named_agent_github_app, "mint_cached_github_token", lambda role, cache, **_: TOKEN)
    with pytest.raises(NamedAgentGitHubAppError, match=re.escape(message)):
        prepare_named_agent_github_app("agent", ROLE, "py", folders["state"], folders["apps"], run=run, environment={"PATH": str(folders["real_gh"].parent)})
    assert read_named_agent_github_app_identity("agent", ROLE, folders["state"]) is None


def test_prepare_reports_a_failed_mint(folders, monkeypatch):
    def fail(role, cache, **_):
        raise GitHubTokenMintError("no key")

    monkeypatch.setattr(named_agent_github_app, "mint_cached_github_token", fail)
    with pytest.raises(NamedAgentGitHubAppError, match="couldn't mint a token for the GitHub App nn-trial: no key"):
        prepare_named_agent_github_app(
            "agent", ROLE, "py", folders["state"], folders["apps"], run=BotUserRun(), environment={"PATH": str(folders["real_gh"].parent)}
        )


def test_session_environment_acts_as_the_app_in_gh_and_git(tmp_path):
    state = tmp_path / "state"
    base = {
        "PATH": "/usr/bin",
        "GH_TOKEN": "github_pat_family",
        "GITHUB_TOKEN": "x",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "a.b",
        "GIT_CONFIG_VALUE_0": "c",
    }
    child = build_named_agent_github_app_environment("agent", ROLE, 7, "/nn/python", base, state)
    assert "GH_TOKEN" not in child and "GITHUB_TOKEN" not in child
    assert child["PATH"] == f"{state / 'agent' / 'bin'}{os.pathsep}/usr/bin" and child["NN_GITHUB_APP"] == ROLE
    helper = f"!/nn/python -P -m nn.agent_systems.named_agents.named_agent_git_credential {ROLE} {state / 'agent' / 'token-cache.json'}"
    assert child["GIT_CONFIG_COUNT"] == "3" and (child["GIT_CONFIG_KEY_0"], child["GIT_CONFIG_VALUE_0"]) == ("a.b", "c")
    assert [(child[f"GIT_CONFIG_KEY_{i}"], child[f"GIT_CONFIG_VALUE_{i}"]) for i in (1, 2)] == [
        ("credential.https://github.com.helper", ""),
        ("credential.https://github.com.helper", helper),
    ]
    assert child["GIT_TERMINAL_PROMPT"] == "0"
    assert child["GIT_AUTHOR_NAME"] == child["GIT_COMMITTER_NAME"] == f"{ROLE}[bot]"
    assert child["GIT_AUTHOR_EMAIL"] == child["GIT_COMMITTER_EMAIL"] == f"7+{ROLE}[bot]@users.noreply.github.com"


def test_git_uses_the_helper_from_the_session_environment(tmp_path):
    """Real git: the environment's empty value drops a global helper, and git asks only ours."""
    helper_log = tmp_path / "asked"
    helper = write_script(tmp_path / "helper", f'echo "$1" >> {helper_log}; [ "$1" = get ] && printf "username=x-access-token\\npassword=ghs_t\\n"\n')
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text('[credential "https://github.com"]\n\thelper = !echo global-helper-was-asked >&2; false\n')
    environment = {"PATH": os.environ["PATH"], "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1"}
    environment |= {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "credential.https://github.com.helper", "GIT_CONFIG_VALUE_0": ""}
    environment |= {"GIT_CONFIG_KEY_1": "credential.https://github.com.helper", "GIT_CONFIG_VALUE_1": f"!{helper}"}
    done = subprocess.run(
        ["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n", capture_output=True, text=True, env=environment, check=True
    )
    assert "password=ghs_t" in done.stdout and "global-helper-was-asked" not in done.stderr
    assert helper_log.read_text().split() == ["get"]


def test_credential_answers_only_a_get_for_https_github():
    request = parse_git_credential_request(io.StringIO("protocol=https\nhost=github.com\npath=nedsnodes/NN.git\n\nignored=1\n"))
    assert request == {"protocol": "https", "host": "github.com", "path": "nedsnodes/NN.git"}

    def mint(role, cache):
        return TOKEN

    assert answer_git_credential(ROLE, Path("c"), "get", request, mint) == "username=x-access-token\npassword=ghs_minted\n"
    assert answer_git_credential(ROLE, Path("c"), "store", request, mint) == ""
    assert answer_git_credential(ROLE, Path("c"), "erase", request, mint) == ""
    assert answer_git_credential(ROLE, Path("c"), "get", {"protocol": "https", "host": "gitlab.com"}, mint) == ""
    assert answer_git_credential(ROLE, Path("c"), "get", {"protocol": "http", "host": "github.com"}, mint) == ""


def test_credential_cli_exits_1_on_a_failed_mint_and_2_on_bad_arguments(monkeypatch):
    def fail(role, cache):
        raise GitHubTokenMintError("key unreadable")

    monkeypatch.setattr(named_agent_git_credential, "mint_cached_github_token", fail)
    stdout, stderr = io.StringIO(), io.StringIO()
    code = named_agent_git_credential.main([ROLE, "cache", "get"], io.StringIO("protocol=https\nhost=github.com\n\n"), stdout, stderr)
    assert code == 1 and stdout.getvalue() == ""
    assert stderr.getvalue().startswith("named_agent_git_credential: couldn't mint a token for nn-trial") and "key unreadable" in stderr.getvalue()
    stderr = io.StringIO()
    assert named_agent_git_credential.main([ROLE, "get"], io.StringIO(""), io.StringIO(), stderr) == 2
    assert stderr.getvalue().startswith("named_agent_git_credential: usage:")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("not json", "can't read whether agent acts as its GitHub App"),
        (json.dumps({"agents": {"agent": {"github_app": "yes"}}}), "agents.agent.github_app must be true or false, got 'yes'"),
        (json.dumps({"agents": ["agent"]}), "can't read whether agent acts as its GitHub App"),
    ],
)
def test_a_broken_switch_is_an_error_not_a_silent_family_identity(folders, tmp_path, text, message):
    config = tmp_path / "nn-agents.json"
    config.write_text(text)
    with pytest.raises(NamedAgentGitHubAppError, match=re.escape(message)):
        named_agent_github_app_role("agent", config, folders["apps"])


@pytest.mark.parametrize("failure", [OSError("gh vanished"), subprocess.TimeoutExpired(["gh"], 30)])
def test_a_bot_user_lookup_that_cant_run_writes_nothing(folders, monkeypatch, failure):
    monkeypatch.setattr(named_agent_github_app, "mint_cached_github_token", lambda role, cache, **_: TOKEN)

    def run(command, **options):
        raise failure

    with pytest.raises(NamedAgentGitHubAppError, match="failed to run .*run this again once"):
        prepare_named_agent_github_app("agent", ROLE, "py", folders["state"], folders["apps"], run=run, environment={"PATH": str(folders["real_gh"].parent)})
    assert not (folders["state"] / "agent" / "bin" / "gh").exists()  # every check comes before the first write


def test_the_helper_module_refuses_to_run_on_its_own():
    done = subprocess.run([sys.executable, "-m", "nn.agent_systems.named_agents.named_agent_github_app"], check=False, capture_output=True, text=True)
    assert done.returncode == 2 and done.stderr.startswith("named_agent_github_app: ") and "named_agent_start" in done.stderr


def test_credential_cli_turns_an_unexpected_error_into_one_line_and_exit_2(monkeypatch):
    def broken(role, cache):
        raise AttributeError("'NoneType' object has no attribute 'get'")

    monkeypatch.setattr(named_agent_git_credential, "mint_cached_github_token", broken)
    stdout, stderr = io.StringIO(), io.StringIO()
    code = named_agent_git_credential.main([ROLE, "cache", "get"], io.StringIO("protocol=https\nhost=github.com\n\n"), stdout, stderr)
    assert code == 2 and stdout.getvalue() == "" and stderr.getvalue().startswith("named_agent_git_credential: failed (AttributeError")
