import os

import pytest

from nn.pinfo.prose_review.tests.repo_copy__common import repo_copy
from nn.pinfo.prose_review.tool_message_cold_read.tests.tool_message_cold_read_fakes__common import World

__all__ = ["repo_copy"]

GIT_ENVIRONMENT = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0",
    **{f"GIT_{role}_{field}": value for role in ("AUTHOR", "COMMITTER") for field, value in (("NAME", "Test"), ("EMAIL", "test@example.com"))},
}


def _set_environment(patch: pytest.MonkeyPatch, home) -> None:
    for name in [name for name in os.environ if name.startswith("GIT_")]:  # a Git hook that runs the tests sets some
        patch.delenv(name)
    for name, value in GIT_ENVIRONMENT.items():
        patch.setenv(name, value)
    patch.setenv("HOME", str(home))  # so that a mistake can't reach the real one


@pytest.fixture(scope="session")
def world_template(tmp_path_factory):
    folder = tmp_path_factory.mktemp("world_template")
    with pytest.MonkeyPatch.context() as patch:
        _set_environment(patch, folder)
        World.build(folder)
    return folder


@pytest.fixture
def fresh(world_template, tmp_path, capsys, monkeypatch):
    """A repo without programs, in which the tool never ran: what comes to main before its first run is old."""
    _set_environment(monkeypatch, tmp_path / "elsewhere")
    return World.copy(world_template, tmp_path, capsys)


@pytest.fixture
def world(fresh):
    """The same after the first run: what comes to main now is new."""
    fresh.settle()
    return fresh
