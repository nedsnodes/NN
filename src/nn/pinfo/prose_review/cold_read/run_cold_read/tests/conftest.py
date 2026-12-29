import pytest

from nn.pinfo.prose_review.tests.repo_copy__common import repo_copy

__all__ = ["repo_copy"]


@pytest.fixture(autouse=True)
def outside_an_agents_session(monkeypatch):
    """So that a test gives the same result in an agent's session and elsewhere: only an agent's reads have rounds."""
    monkeypatch.delenv("NN_AGENT_NAME", raising=False)
