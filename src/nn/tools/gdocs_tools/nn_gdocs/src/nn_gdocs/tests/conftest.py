"""Keep every test away from the machine's real cold-read records, agents config, record of created docs, archive of trashed docs and agent name."""

from __future__ import annotations

from pathlib import Path

import pytest

from nn_gdocs import cold_read_check, google_docs_client, nn_agents_config


@pytest.fixture(autouse=True)
def cold_read_records(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the records folder at one that doesn't exist; a test that wants records creates it."""
    folder = tmp_path / "cold_reads"
    monkeypatch.setattr(cold_read_check, "RECORDS_FOLDER", folder)
    monkeypatch.delenv("NN_AGENT_NAME", raising=False)  # an agent that runs the tests has it, and it changes headers
    monkeypatch.setattr(nn_agents_config, "AGENTS_CONFIG", tmp_path / "nn-agents.json")
    monkeypatch.setattr(google_docs_client, "CREATED_DOCS_LOG", tmp_path / "created_docs.jsonl")
    monkeypatch.setattr(google_docs_client, "TRASHED_DOCS_DIR", tmp_path / "trashed_docs")
    return folder
