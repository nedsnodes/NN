from __future__ import annotations

import json

import pytest

from nn.design_to_main.merge.merge_gate.merge_gate_app_keys_validate import run_merge_gate_app_keys_validate_cli
from nn.identity_and_security.github_token_mint.github_token_mint import GitHubTokenMintError, GitHubUnavailableError


def build_mint(errors: dict[str, Exception]):
    minted: list[str] = []

    def mint(role, repos, permissions):
        minted.append(role)
        if role in errors:
            raise errors[role]
        return object()

    return mint, minted


@pytest.mark.parametrize(
    ("errors", "state", "code"),
    [
        ({}, "valid", 0),
        ({"nn-merge": GitHubTokenMintError("bad key")}, "invalid", 1),
        ({"nn-merge": GitHubUnavailableError("down")}, "no_answer", 2),
        ({"nn-merge": GitHubUnavailableError("down"), "nn-review1": GitHubTokenMintError("bad key")}, "invalid", 1),
    ],
)
def test_validates_both_apps(capsys, errors, state, code):
    mint, minted = build_mint(errors)
    assert run_merge_gate_app_keys_validate_cli([], mint=mint) == code
    out = json.loads(capsys.readouterr().out)
    assert out["output_state"] == state
    assert minted == ["nn-merge", "nn-review1"]
    assert len(out["reasons"]) == len(errors)


def test_validates_one_role(capsys):
    mint, minted = build_mint({})
    assert run_merge_gate_app_keys_validate_cli(["nn-review1"], mint=mint) == 0
    assert minted == ["nn-review1"]


def test_refuses_other_roles():
    with pytest.raises(SystemExit):
        run_merge_gate_app_keys_validate_cli(["nn-tools"], mint=build_mint({})[0])


def test_unexpected_error_is_error_exit_2(capsys):
    mint, _ = build_mint({"nn-merge": ValueError("surprise")})
    assert run_merge_gate_app_keys_validate_cli([], mint=mint) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["output_state"] == "error" and "unexpected ValueError" in out["reasons"][0]
