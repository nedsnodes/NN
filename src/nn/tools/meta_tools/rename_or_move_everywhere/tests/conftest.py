from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from nn.tools.meta_tools.rename_or_move_everywhere.tests.fake_nn_gdocs__common import NnGdocsAnswers
from nn.tools.meta_tools.rename_or_move_everywhere.tests.rename_trial__common import TOOL, RenameTrial
from nn.tools.meta_tools.rename_or_move_everywhere.tests.warm_module__common import WarmModule


@pytest.fixture(scope="session")
def tool() -> Iterator[WarmModule]:
    with closing(WarmModule(TOOL)) as module:
        yield module


@pytest.fixture(scope="session")
def nn_gdocs() -> Iterator[NnGdocsAnswers]:
    with closing(NnGdocsAnswers()) as answers:
        yield answers


@pytest.fixture
def trial(tmp_path: Path, tool: WarmModule, nn_gdocs: NnGdocsAnswers) -> RenameTrial:
    return RenameTrial(tmp_path, tool, nn_gdocs)
