import pytest

from nn.pinfo.prose_review.reader_report.tests.reader_report_trial__common import Trial


@pytest.fixture
def trial(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "elsewhere"))  # so that a mistake can't reach the real one
    return Trial(tmp_path, capsys)
