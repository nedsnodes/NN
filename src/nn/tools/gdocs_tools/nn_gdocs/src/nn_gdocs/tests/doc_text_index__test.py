"""One guard that tools__contract doesn't promise yet: a match across the edge of one of Google's own code blocks is refused."""

from __future__ import annotations

from typing import Any

import pytest

from nn_gdocs.doc_text_index import find_text_range


def _code_block_doc() -> dict[str, Any]:
    # The layout Google makes: the edge character is a run of its own before the first code line, and alone in the
    # paragraph after the block. "Intro\n" 1..7, edge 7, "run --a\n" 8..16, edge 16, "\n" 17, "After\n" 18..24
    def paragraph(start: int, *runs: str) -> dict[str, Any]:
        elements, at = [], start
        for run in runs:
            elements.append({"startIndex": at, "endIndex": at + len(run), "textRun": {"content": run}})
            at += len(run)
        return {"startIndex": start, "endIndex": at, "paragraph": {"elements": elements}}

    return {"body": {"content": [paragraph(1, "Intro\n"), paragraph(7, "\ue907", "run --a\n"), paragraph(16, "\ue907", "\n"), paragraph(18, "After\n")]}}


@pytest.mark.parametrize("needle", ["Intro\nrun", "--a\n\nAfter"])
def test_match_across_a_code_block_edge_is_refused_so_the_edge_is_never_deleted(needle: str) -> None:
    with pytest.raises(ValueError, match="hidden character at a code block's edge.*Use text from one side"):
        find_text_range(_code_block_doc(), needle)
