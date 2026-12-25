"""outside_dependency_test: every GitHub token ned-box uses still answers as its account and isn't about to expire, and the merge
gate's Apps can still mint the tokens they need (read-only)."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from nn.identity_and_security.github_token_mint.github_token_mint import mint_github_token
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import (
    OUTSIDE_DEPENDENCY_GITHUB_APP_PERMISSIONS,
    outside_dependency_github_accounts,
    validate_github_app_mint,
    validate_github_token,
    validate_merge_gate_app_mint,
)

TOKEN_FOLDER = Path.home() / ".config" / "nedsnodes"
AGENTS_CONFIG = Path.home() / ".config" / "nn-agents" / "nn-agents.json"
# Once merge_gate_install --remove-original-keys has run, only the Unix user nn-merge-gate can read the gate Apps'
# keys, so the outside_dependency_test asks its launcher; until then it mints with this user's own copy.
APP_KEY_FOLDER = Path.home() / ".config" / "nedsnodes" / "github-apps"


@pytest.mark.parametrize("account", outside_dependency_github_accounts(AGENTS_CONFIG))
def test_github_token(account: str) -> None:
    validate_github_token(account, TOKEN_FOLDER / f"{account}.token", subprocess.run, datetime.now(UTC))


@pytest.mark.parametrize("role", sorted(OUTSIDE_DEPENDENCY_GITHUB_APP_PERMISSIONS))
def test_github_app_mints(role: str) -> None:
    if (APP_KEY_FOLDER / f"{role}.pem").exists():
        validate_github_app_mint(role, mint_github_token)
    else:
        validate_merge_gate_app_mint(role, subprocess.run)
