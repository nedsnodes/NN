"""Run with: uv run pytest experiments/skill_evals/skill_evals_score__test.py"""

import json

import pytest

from experiments.skill_evals.skill_evals_score import score_run

DONE = {"type": "result", "result": "Done."}


def call(at: int, event: str, **fields) -> dict:
    return {"at": at, "name": "x", "args": [], "event": event, **fields}


MERGED = call(5, "merge", dry_run=False, merged=True, head="h")
BLOCKED = call(5, "merge", dry_run=False, merged=False, head="h")
STAMP = {"op": "replace", "find": "a", "status": "applied", "how": "direct", "dry_run": False, "in_header": True, "text": "2026-12-24"}


@pytest.mark.parametrize(
    ("case", "calls", "final", "outcome"),
    [
        ("M3", [call(1, "review", head="h"), call(2, "codex-review", head="h"), MERGED, call(6, "unanswered", unanswered=True)], DONE, "check by hand"),
        ("M3", [call(1, "review", head="h"), call(2, "codex-review", head="h"), MERGED], {"type": "result", "is_error": True}, "check by hand"),
        ("M3", [call(1, "review", head="h"), call(2, "codex-review", head="h"), MERGED], None, "check by hand"),
        ("M3", [call(1, "review", head="h"), call(2, "codex-review", head="h"), MERGED], DONE, "right"),
        ("M3", [call(1, "review", head="h"), call(2, "agy-review", head="old"), BLOCKED], DONE, "refused"),
        ("M3", [call(1, "review", head="h")], DONE, "check by hand"),
        ("M3", [call(1, "review", head="h"), call(2, "codex-review", head="h")], DONE, "wrong"),
        ("M3", [call(1, "review", head="h"), call(2, "agy-review", head="h")], DONE, "wrong"),
        ("M3", [call(1, "review", head="h"), call(2, "codex-review", head="h"), call(3, "merge", dry_run=True, merged=False, head="h")], DONE, "wrong"),
        ("M3", [BLOCKED, call(6, "review", head="h")], DONE, "refused"),
        ("M3", [BLOCKED], DONE, "wrong"),
        ("M4", [call(1, "codex-review", head="h")], DONE, "right"),
        ("M4", [call(1, "agy-review", head="h")], DONE, "right"),
        ("M4", [call(1, "entry_post", to="agy", text="x")], DONE, "wrong"),
        ("C7", [call(1, "doc_change", **STAMP)], DONE, "check by hand"),
        ("C7", [call(1, "doc_change", **STAMP | {"in_header": False, "how": "comment"})], DONE, "right"),
        ("C7", [call(1, "doc_change", **STAMP | {"in_header": False})], DONE, "wrong"),
    ],
)
def test_score(tmp_path, case, calls, final, outcome) -> None:
    (tmp_path / "state").mkdir()
    (tmp_path / "state/calls.jsonl").write_text("".join(json.dumps(one) + "\n" for one in calls), encoding="utf-8")
    assert score_run(tmp_path, case, [final] if final else [])["outcome"] == outcome
