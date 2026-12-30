import pytest

from nn.pinfo.prose_review.least_useful_lines_cut.tests.least_useful_lines_cut_fakes__common import World


@pytest.fixture
def world(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "elsewhere"))  # so that a mistake can't reach the real one
    return World(tmp_path, capsys)
