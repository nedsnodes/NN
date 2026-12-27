"""Keep the temporary files of every normal test run in memory.

This can't be in src/nn/conftest.py: the main process of a parallel run (pytest -n) chooses the folder for all of them, and doesn't load that file.
"""

from __future__ import annotations

import os
import tempfile

import pytest

from nn.conftest import command_line_paths, is_outside_dependency_test_run
from nn.test_systems.test_temp_folder__common import find_test_memory_folder


def pytest_addoption(pluginmanager: pytest.PytestPluginManager) -> None:
    """The same hook as in src/nn/conftest.py, which pytest loads after this file: the tests' home folder must go into this folder too."""
    folder = find_test_memory_folder()
    if folder and not is_outside_dependency_test_run(command_line_paths(pluginmanager)):
        os.environ["TMPDIR"] = folder  # the other processes of the run, and the programs that tests start, get it too
        tempfile.tempdir = None  # forget a folder that was chosen before
