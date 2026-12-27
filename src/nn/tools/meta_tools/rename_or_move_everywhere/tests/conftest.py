from __future__ import annotations

from pathlib import Path

import pytest

from nn.tools.meta_tools.rename_or_move_everywhere.tests.rename_trial__common import RenameTrial


@pytest.fixture
def trial(tmp_path: Path) -> RenameTrial:
    return RenameTrial(tmp_path)
