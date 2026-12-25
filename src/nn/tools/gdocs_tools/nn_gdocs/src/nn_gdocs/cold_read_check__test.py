"""The scratchpad needs no cold read. This moves to tests/ when tools__contract, section 9, says how a test names the scratchpad."""

from __future__ import annotations

from pathlib import Path

import pytest

from nn_gdocs import cold_read_check
from nn_gdocs.cold_read_check import check_cold_read


def test_the_scratchpad_is_exempt(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    config = tmp_path / "nn-agents.json"
    config.write_text('{"scratchpad_id": "PAD_ID"}', encoding="utf-8")
    monkeypatch.setattr(cold_read_check, "AGENTS_CONFIG", config)
    paragraph = {"startIndex": 1, "endIndex": 6, "paragraph": {"elements": [{"startIndex": 1, "endIndex": 6, "textRun": {"content": "Text\n"}}]}}
    for doc_id, state in (("PAD_ID", "exempt"), ("OTHER", "never")):
        raw = {"documentId": doc_id, "title": "NN scratchpad", "tabs": [{"tabProperties": {"tabId": "t.0"}, "documentTab": {"body": {"content": [paragraph]}}}]}
        assert check_cold_read(raw, in_nn_folder=lambda: True, records=tmp_path)["output_state"] == state
