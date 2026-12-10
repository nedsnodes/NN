"""Canary: every GitHub token ned-box uses still answers as its account and isn't about to expire, and the merge
gate's Apps can still mint the tokens they need (read-only)."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from nn.canaries.canary__shared import CANARY_GITHUB_APP_PERMISSIONS, canary_github_accounts, validate_github_app_mint, validate_github_token
from nn.github_tokens.github_token_mint.github_token_mint import mint_github_token

TOKEN_FOLDER = Path.home() / ".config" / "nedsnodes"
AGENTS_CONFIG = Path.home() / ".config" / "nn-agents" / "nn-agents.json"


@pytest.mark.parametrize("account", canary_github_accounts(AGENTS_CONFIG))
def test_github_token(account: str) -> None:
    validate_github_token(account, TOKEN_FOLDER / f"{account}.token", subprocess.run, datetime.now(UTC))


@pytest.mark.parametrize("role", sorted(CANARY_GITHUB_APP_PERMISSIONS))
def test_github_app_mints(role: str) -> None:
    validate_github_app_mint(role, mint_github_token)
