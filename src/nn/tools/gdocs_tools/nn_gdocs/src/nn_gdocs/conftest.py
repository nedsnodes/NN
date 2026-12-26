"""Keep every test away from the machine's real cold-read records and agents config."""

from __future__ import annotations

from pathlib import Path

import pytest

from nn_gdocs import cold_read_check, nn_agents_config


@pytest.fixture(autouse=True)
def cold_read_records(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the records folder at one that doesn't exist; a test that wants records creates it."""
    folder = tmp_path / "cold_reads"
    monkeypatch.setattr(cold_read_check, "RECORDS_FOLDER", folder)
    monkeypatch.setattr(nn_agents_config, "AGENTS_CONFIG", tmp_path / "nn-agents.json")
    return folder
