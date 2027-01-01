import pytest

from nn.pinfo.prose_review.cold_read.run_cold_read import run_cold_read
from nn.pinfo.prose_review.tests.glossaries_list__common import one_glossary, root_with_one_glossary, three_glossaries
from nn.pinfo.prose_review.tests.repo_copy__common import repo_copy

__all__ = ["one_glossary", "repo_copy", "root_with_one_glossary", "three_glossaries"]


@pytest.fixture(autouse=True)
def codex_need_not_be_spared(monkeypatch):
    """So that no test depends on the date. repo_copy_run__common does the same in its own process."""
    monkeypatch.setattr(run_cold_read, "CODEX_SPARED_UNTIL", None)
