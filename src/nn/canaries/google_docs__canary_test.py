"""Canary: nn-gdocs still logs in, reads, writes and posts entries, and its MCP server still answers.

Writes only to the one canary doc named by canary_doc_id in the test config; its body below the rule is
replaced on every run, so it doesn't grow.
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

from nn.canaries.canary__shared import (
    CanaryFailed,
    validate_mcp_whoami,
    validate_nn_gdocs_accounts,
    validate_nn_gdocs_doc_round_trip,
)

NN_GDOCS_BIN = Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin"
TEST_CONFIG = Path.home() / ".config" / "nn-agents" / "nn-agents__test.json"


def read_canary_doc_settings() -> tuple[str, str]:
    try:
        config = json.loads(TEST_CONFIG.read_text(encoding="utf-8"))
        return config["canary_doc_id"], config.get("nn_gdocs_account", "claude")
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise CanaryFailed(f"can't read canary_doc_id from {TEST_CONFIG}: {type(error).__name__}: {error}") from None


def test_nn_gdocs_logins() -> None:
    validate_nn_gdocs_accounts(NN_GDOCS_BIN / "nn-gdocs", subprocess.run)


def test_nn_gdocs_doc_round_trip() -> None:
    doc_id, account = read_canary_doc_settings()
    validate_nn_gdocs_doc_round_trip(NN_GDOCS_BIN / "nn-gdocs", account, doc_id, time.strftime("%Y-%m-%dT%H:%M:%S%z"), subprocess.run)


def test_nn_gdocs_mcp_server_whoami() -> None:
    for account in validate_nn_gdocs_accounts(NN_GDOCS_BIN / "nn-gdocs", subprocess.run):
        validate_mcp_whoami([str(NN_GDOCS_BIN / "nn-gdocs-mcp")], account)
