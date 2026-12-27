import shutil
from pathlib import Path

import pytest

REPO = next(parent for parent in Path(__file__).resolve().parents if (parent / "pyproject.toml").exists())


@pytest.fixture(scope="session")
def repo_copy(tmp_path_factory):
    """A copy of the repo's files, whose prompts, setup, context files and writing guides a test may change."""
    root = tmp_path_factory.mktemp("copy") / "NN"
    shutil.copytree(REPO / "src", root / "src", symlinks=True, ignore=shutil.ignore_patterns("__pycache__", ".venv"))
    for path in REPO.iterdir():
        if path.is_file():
            shutil.copy(path, root / path.name)
    return root
