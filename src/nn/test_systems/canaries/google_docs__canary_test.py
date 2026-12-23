"""Canary: nn-gdocs still logs in, reads, writes and posts entries, and its MCP server still answers.

Writes only to the one canary doc named by canary_doc_id in the test config; its body below the rule is
replaced on every run, so it doesn't grow.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from nn.test_systems.canaries.canary__shared import (
    read_canary_doc_settings,
    validate_mcp_whoami,
    validate_nn_gdocs_accounts,
    validate_nn_gdocs_doc_round_trip,
)

NN_GDOCS_BIN = Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin"
TEST_CONFIG = Path.home() / ".config" / "nn-agents" / "nn-agents__test.json"


def test_nn_gdocs_logins() -> None:
    validate_nn_gdocs_accounts(NN_GDOCS_BIN / "nn-gdocs", subprocess.run)


def test_nn_gdocs_doc_round_trip() -> None:
    doc_id, account = read_canary_doc_settings(TEST_CONFIG)
    validate_nn_gdocs_doc_round_trip(NN_GDOCS_BIN / "nn-gdocs", account, doc_id, time.strftime("%Y-%m-%dT%H:%M:%S%z"), subprocess.run)


def test_nn_gdocs_mcp_server_whoami() -> None:
    for account in validate_nn_gdocs_accounts(NN_GDOCS_BIN / "nn-gdocs", subprocess.run):
        validate_mcp_whoami([str(NN_GDOCS_BIN / "nn-gdocs-mcp")], account)
