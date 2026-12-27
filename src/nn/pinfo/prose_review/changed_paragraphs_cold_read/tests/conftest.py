import pytest

from nn.pinfo.prose_review.changed_paragraphs_cold_read.tests.changed_paragraphs_cold_read_fakes__common import Tool
from nn.pinfo.prose_review.tests.repo_copy__common import repo_copy

__all__ = ["repo_copy"]


@pytest.fixture
def tool(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "elsewhere"))  # so that a mistake can't reach the real one
    return Tool(tmp_path, capsys)
