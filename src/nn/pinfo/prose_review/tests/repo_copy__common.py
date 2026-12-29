import shutil
from pathlib import Path

import pytest

from nn.pinfo.prose_review.tests.glossaries_list__common import NN_GLOSSARY_FILE, write_glossaries_list

REPO = next(parent for parent in Path(__file__).resolve().parents if (parent / "pyproject.toml").exists())


@pytest.fixture(scope="session")
def repo_copy(tmp_path_factory):
    """A copy of the repo's files, whose prompts, setup, context files and writing guides a test may change. Its list of glossaries has only NN_glossary."""
    root = tmp_path_factory.mktemp("copy") / "NN"
    shutil.copytree(REPO / "src", root / "src", symlinks=True, ignore=shutil.ignore_patterns("__pycache__", ".venv"))
    for path in REPO.iterdir():
        if path.is_file():
            shutil.copy(path, root / path.name)
    write_glossaries_list(root, {NN_GLOSSARY_FILE: []})
    return root
