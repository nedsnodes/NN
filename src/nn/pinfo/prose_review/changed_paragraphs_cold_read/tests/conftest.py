import pytest

from nn.pinfo.prose_review.changed_paragraphs_cold_read.tests.changed_paragraphs_cold_read_fakes__common import KNOWN_NAMES, Tool, small_checkout


@pytest.fixture(scope="session")
def checkout_with_known_names(tmp_path_factory):
    """The command only reads it, so all tests share it."""
    return small_checkout(tmp_path_factory.mktemp("known_names") / "repo", {"names.md": KNOWN_NAMES})


@pytest.fixture
def tool(tmp_path, capsys, monkeypatch, checkout_with_known_names):
    monkeypatch.setenv("HOME", str(tmp_path / "elsewhere"))  # so that a mistake can't reach the real one
    return Tool(tmp_path, capsys, checkout_with_known_names)
