"""Canary: every GitHub token ned-box uses still answers as its account and isn't about to expire (read-only)."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from nn.canaries.canary__shared import canary_github_accounts, validate_github_token

TOKEN_FOLDER = Path.home() / ".config" / "nedsnodes"
AGENTS_CONFIG = Path.home() / ".config" / "nn-agents" / "nn-agents.json"


@pytest.mark.parametrize("account", canary_github_accounts(AGENTS_CONFIG))
def test_github_token(account: str) -> None:
    validate_github_token(account, TOKEN_FOLDER / f"{account}.token", subprocess.run, datetime.now(UTC))
