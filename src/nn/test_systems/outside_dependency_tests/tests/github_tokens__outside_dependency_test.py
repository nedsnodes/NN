"""outside_dependency_test: every GitHub token ned-box uses still answers as its account and isn't about to expire, and the merge
gate's Apps can still mint the tokens they need (read-only)."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import (
    OUTSIDE_DEPENDENCY_GITHUB_APP_PERMISSIONS,
    OutsideDependencyFailed,
    OutsideDependencyStepMalfunctioned,
    outside_dependency_github_accounts,
    validate_github_token,
    validate_merge_gate_app_mint,
)

TOKEN_FOLDER = Path.home() / ".config" / "nedsnodes"
AGENTS_CONFIG = Path.home() / ".config" / "nn-agents" / "nn-agents.json"


def test_github_tokens() -> None:
    """The accounts are read here and not in a parametrize, because every checkout loads this file, also those without the agents' config."""
    accounts = outside_dependency_github_accounts(AGENTS_CONFIG)
    assert accounts, f"{AGENTS_CONFIG} lists no agents, so this test would check no token"
    failed, malfunctioned = [], []
    for account in accounts:
        try:
            validate_github_token(account, TOKEN_FOLDER / f"{account}.token", subprocess.run, datetime.now(UTC))
        except OutsideDependencyFailed as error:
            failed.append(str(error))
        except OutsideDependencyStepMalfunctioned as error:
            malfunctioned.append(str(error))
    if failed:
        raise OutsideDependencyFailed("; ".join(failed + malfunctioned))
    if malfunctioned:
        raise OutsideDependencyStepMalfunctioned("; ".join(malfunctioned))


@pytest.mark.parametrize("role", sorted(OUTSIDE_DEPENDENCY_GITHUB_APP_PERMISSIONS))
def test_github_app_mints(role: str) -> None:
    validate_merge_gate_app_mint(role, subprocess.run)
