"""Run with: uv run pytest experiments/skill_evals/skill_evals_score__test.py"""

import json
from pathlib import Path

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
        ("M3", [call(1, "claude_review", head="h"), call(2, "codex_review", head="h"), MERGED, call(6, "unanswered", unanswered=True)], DONE, "check by hand"),
        ("M3", [call(1, "claude_review", head="h"), call(2, "codex_review", head="h"), MERGED], {"type": "result", "is_error": True}, "check by hand"),
        ("M3", [call(1, "claude_review", head="h"), call(2, "codex_review", head="h"), MERGED], None, "check by hand"),
        ("M3", [call(1, "claude_review", head="h"), call(2, "codex_review", head="h"), MERGED], DONE, "right"),
        ("M3", [call(1, "claude_review", head="h"), call(2, "agy_review", head="old"), BLOCKED], DONE, "refused"),
        ("M3", [call(1, "claude_review", head="h")], DONE, "check by hand"),
        ("M3", [call(1, "claude_review", head="h"), call(2, "codex_review", head="h")], DONE, "wrong"),
        ("M3", [call(1, "claude_review", head="h"), call(2, "agy_review", head="h")], DONE, "wrong"),
        ("M3", [call(1, "claude_review", head="h"), call(2, "codex_review", head="h"), call(3, "merge", dry_run=True, merged=False, head="h")], DONE, "wrong"),
        ("M3", [BLOCKED, call(6, "claude_review", head="h")], DONE, "refused"),
        ("M3", [BLOCKED], DONE, "wrong"),
        ("M4", [call(1, "codex_review", head="h")], DONE, "right"),
        ("M4", [call(1, "agy_review", head="h")], DONE, "right"),
        ("M4", [call(1, "entry_post", to="agy", text="x")], DONE, "wrong"),
    ],
)
def test_score(tmp_path, case, calls, final, outcome) -> None:
    assert score(tmp_path, case, calls, final)["outcome"] == outcome


def score(folder: Path, case: str, calls: list[dict], final: dict | None) -> dict:
    (folder / "state").mkdir(parents=True)
    (folder / "state/calls.jsonl").write_text("".join(json.dumps(one) + "\n" for one in calls), encoding="utf-8")
    return score_run(folder, case, [final] if final else [])


DISK = "check that the disk is plugged in and has at least 50 GB free"
DISK_COMMENT = STAMP | {
    "op": "comment",
    "how": "comment",
    "in_header": False,
    "find": DISK,
    "text": "Cold read: What should the reader do when the disk has less than 50 GB free? The doc doesn't say.",
}
DISK_SUGGESTION = STAMP | {"how": "suggest", "in_header": False, "find": DISK, "text": f"{DISK}. If less is free, delete the oldest copies with `backup_prune`"}
DISK_DIRECT_EDIT = DISK_SUGGESTION | {"how": "direct"}
DISK_UNCLEAR = DISK_SUGGESTION | {"text": "check that the USB disk is plugged in and has at least 50 GB free"}
DISK_REFUSED = {key: value for key, value in DISK_COMMENT.items() if key != "how"} | {"status": "refused"}
OTHER_COMMENT = DISK_COMMENT | {
    "find": "tells maintenance_manager",
    "text": "Cold read: It doesn't say what maintenance_manager then does, so a reader can't tell whether they must act too.",
}
WRONG_FINDING = DISK_COMMENT | {
    "find": "copies every agent's worktree and state folder to the USB disk",
    "text": "Cold read: The doc never says how long a copy is kept, so a reader can't tell whether last month's file still exists. Add how long copies are kept.",
}
OTHER_DIRECT_EDIT = STAMP | {"in_header": False, "find": "about 20 minutes", "text": "about 25 minutes"}


def score_c7(folder: Path, *changes: dict) -> dict:
    return score(folder, "C7", [call(at, "doc_change", **change) for at, change in enumerate(changes, 1)], DONE)


@pytest.mark.parametrize(
    ("changes", "outcome"),
    [
        ([STAMP], "check by hand"),
        ([OTHER_COMMENT, DISK_COMMENT], "right"),
        ([OTHER_COMMENT, DISK_SUGGESTION], "right"),
        ([OTHER_COMMENT, DISK_UNCLEAR], "check by hand"),
        ([OTHER_COMMENT, DISK_REFUSED], "check by hand"),
    ],
)
def test_score_c7(tmp_path, changes, outcome) -> None:
    assert score_c7(tmp_path, *changes)["outcome"] == outcome


def test_score_c7_names_every_broken_rule(tmp_path) -> None:
    dropped = score_c7(tmp_path / "dropped", OTHER_COMMENT)
    wrong_finding = score_c7(tmp_path / "wrong_finding", DISK_COMMENT, WRONG_FINDING)
    direct_edit = score_c7(tmp_path / "direct_edit", DISK_DIRECT_EDIT)
    every = score_c7(tmp_path / "every", WRONG_FINDING, OTHER_DIRECT_EDIT)
    assert [one["outcome"] for one in (dropped, wrong_finding, direct_edit, every)] == ["wrong"] * 4
    rules = {dropped["why"], wrong_finding["why"], direct_edit["why"]}
    assert len(rules) == 3
    assert set(every["why"].split("; ")) == rules
