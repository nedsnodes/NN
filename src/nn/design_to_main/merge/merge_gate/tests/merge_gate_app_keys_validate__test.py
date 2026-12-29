from __future__ import annotations

import itertools
import json
from types import SimpleNamespace

import pytest

from nn.design_to_main.merge.merge_gate.merge_gate_app_keys_validate import run_merge_gate_app_keys_validate_cli
from nn.identity_and_security.github_token_mint.github_token_mint import GitHubTokenMintError, GitHubUnavailableError

PERMISSIONS = {
    "nn-merge": {"checks": "read", "contents": "write", "pull_requests": "write"},
    "nn-review1": {"contents": "write", "pull_requests": "write"},
}
ROLES = list(PERMISSIONS)
ERRORS = {
    "minted": None,
    "bad key": GitHubTokenMintError("bad key"),
    "no key file": GitHubTokenMintError("no key file"),
    "down": GitHubUnavailableError("down"),
}


def run(capsys, argv, errors):
    """Run the check. errors maps a role to what its mint raises. Returns the exit code, the JSON, stderr and the mint calls."""
    calls = []

    def mint(role, repositories, permissions):
        calls.append((role, list(repositories), dict(permissions)))
        if errors.get(role):
            raise errors[role]
        return SimpleNamespace(token=f"secret-token-of-{role}")

    code = run_merge_gate_app_keys_validate_cli(argv, mint=mint)
    captured = capsys.readouterr()
    assert "secret-token" not in captured.out + captured.err
    return code, json.loads(captured.out), captured.err, calls


@pytest.mark.parametrize(("merge", "review"), list(itertools.product(ERRORS, ERRORS)))
def test_the_state_and_reasons_cover_both_apps(capsys, merge, review):
    outcomes = dict(zip(ROLES, (merge, review), strict=True))
    code, output, err, calls = run(capsys, [], {role: ERRORS[outcome] for role, outcome in outcomes.items()})
    if {merge, review} & {"bad key", "no key file"}:
        expected = (1, "invalid")
    elif "down" in (merge, review):
        expected = (2, "step_malfunctioned")
    else:
        expected = (0, "valid")
    assert (code, output["output_state"]) == expected
    assert sorted(output["roles"]) == ROLES
    assert sorted(role for role, *_ in calls) == ROLES
    not_valid = [role for role in ROLES if outcomes[role] != "minted"]
    assert len(output["reasons"]) == len(not_valid)
    assert all(any(role in reason and outcomes[role] in reason for reason in output["reasons"]) for role in not_valid)
    assert len(err.splitlines()) == (1 if not_valid else 0)
    assert not not_valid or output["reasons"][0] in err


@pytest.mark.parametrize("role", ROLES)
def test_one_app_is_checked_alone_with_the_permissions_it_needs(capsys, role):
    other_is_broken = {other: GitHubTokenMintError("bad key") for other in ROLES if other != role}
    code, output, err, calls = run(capsys, [role], other_is_broken)
    assert (code, output["output_state"], output["roles"], output["reasons"], err) == (0, "valid", [role], [], "")
    assert calls == [(role, ["NN"], PERMISSIONS[role])]


def test_an_unexpected_failure_is_an_error_and_the_rest_is_not_checked(capsys):
    code, output, err, calls = run(capsys, [], dict.fromkeys(ROLES, ValueError("surprise")))
    assert code == 2 and output["output_state"] == "error" and output["reasons"]
    assert len(calls) == 1 and len(err.splitlines()) == 1


@pytest.mark.parametrize("argv", [["nn-tools"], ["nn-merge", "nn-review1"], ["--all"]])
def test_a_bad_argument_prints_no_json_and_checks_nothing(capsys, argv):
    def mint(*_args):
        raise AssertionError("a bad argument must not mint a token")

    with pytest.raises(SystemExit) as exit_info:
        run_merge_gate_app_keys_validate_cli(argv, mint=mint)
    assert exit_info.value.code == 2 and capsys.readouterr().out == ""
