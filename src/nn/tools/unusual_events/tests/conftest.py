from __future__ import annotations

from pathlib import Path

import pytest

from nn.tools.unusual_events.tests.unusual_events_trial__common import EventTrial


@pytest.fixture
def trial(tmp_path: Path) -> EventTrial:
    return EventTrial(tmp_path)
