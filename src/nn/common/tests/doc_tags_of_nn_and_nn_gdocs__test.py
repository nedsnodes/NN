"""docs_system__contract, section 3.1: the programs of NN and the separate package nn_gdocs know the same doc tags."""

from __future__ import annotations

import ast
from pathlib import Path

from nn.pinfo.doc_header__common import DOC_TAGS, is_tag_line


def test_nn_gdocs_has_the_same_doc_tags() -> None:
    """nn_gdocs is a separate package, which this environment can't import, so its list is read from the file."""
    path = Path(__file__).parents[2] / "tools/gdocs_tools/nn_gdocs/src/nn_gdocs/doc_header_lines__common.py"
    lists = [
        ast.literal_eval(node.value)
        for node in ast.parse(path.read_text(encoding="utf-8")).body
        if isinstance(node, ast.Assign) and [ast.unparse(target) for target in node.targets] == ["_DOC_TAGS"]
    ]
    assert [sorted(tags) for tags in lists] == [sorted(DOC_TAGS)]
    assert [line for line in DOC_TAGS if not is_tag_line(line)] == []
