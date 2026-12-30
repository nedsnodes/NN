import pytest


@pytest.fixture(autouse=True)
def no_real_harness(tmp_path_factory, monkeypatch):
    """Keep claude and codex unreachable: a real run spends money."""
    monkeypatch.setenv("PATH", str(tmp_path_factory.mktemp("empty_path")))
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
