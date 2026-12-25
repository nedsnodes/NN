from __future__ import annotations

from pathlib import Path

import pytest

from nn.identity_and_security.mac_requests.tests.mac_request_fakes__common import Mac, NedBox


@pytest.fixture
def ned_box(tmp_path: Path) -> NedBox:
    return NedBox(tmp_path)


@pytest.fixture
def mac(tmp_path: Path) -> Mac:
    return Mac(tmp_path)
