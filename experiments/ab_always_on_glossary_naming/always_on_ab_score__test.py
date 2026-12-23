from __future__ import annotations

import json

from experiments.ab_always_on_glossary_naming.always_on_ab_score import (
    extract_json_object,
    score_always_on_ab_task,
)
from nn.operations.efficiency.ab_benchmark_run import ABTask


def test_extract_json_object_handles_fences_and_prose() -> None:
    raw = 'Here is the answer:\n```json\n{"a": 1}\n```\nDone.'
    assert extract_json_object(raw) == {"a": 1}
    assert extract_json_object("no json here") is None


def test_naming_conventions_perfect_and_common_failures() -> None:
    task = ABTask(task_id="naming_conventions", prompt="", quality_measure="rubric_fraction")
    perfect = json.dumps(
        {
            "module_file": "state_machine_graph_validate.py",
            "test_file": "state_machine_graph_validate__test.py",
            "function_name": "validate_state_machine_graph",
            "cli_subcommand": "state-machine-graph-validate",
            "state_in_prose": "$pass",
            "state_in_json": "pass",
        }
    )
    assert score_always_on_ab_task(task, perfect).value == 1.0

    # Typical non-NN defaults (verb-first file, test_ prefix, check_ verb, --flag, unstripped $)
    naive = json.dumps(
        {
            "module_file": "validate_state_machine.py",
            "test_file": "test_validate_state_machine.py",
            "function_name": "check_state_machine",
            "cli_subcommand": "--validate-state-machine",
            "state_in_prose": "pass",
            "state_in_json": "$pass",
        }
    )
    assert score_always_on_ab_task(task, naive).value == 0.0


def test_glossary_precision_perfect_and_partial() -> None:
    task = ABTask(task_id="glossary_precision", prompt="", quality_measure="rubric_fraction")
    perfect = json.dumps(
        {
            "enforcement_rungs_strongest_to_weakest": [
                "impossible",
                "default",
                "block",
                "remind",
                "detect and reverse",
                "text alone",
            ],
            "bac_types": ["user-block", "hard-block", "soft-block", "post-block", "reminder-block"],
            "nn_costly_daily_thresholds": {"tokens": "500k", "recovery_minutes": 10, "user_minutes": 4},
            "text_kinds_precedence": ["prose", "code", "data"],
            "frozen_head_rule": "new_commit_on_top",
        }
    )
    assert score_always_on_ab_task(task, perfect).value == 1.0


def test_draft_audit_perfect_and_invalid() -> None:
    task = ABTask(task_id="draft_audit", prompt="", quality_measure="rubric_fraction")
    perfect = json.dumps(
        {
            "banned_vague_words": ["check", "handler"],
            "fixed_test_path": "src/nn/review/pr_validate__test.py",
            "fixed_markdown_line": " #root-cause Fix the parser.",
            "fixed_json_output_state": "needs_human",
            "fixed_citation": "Fixed GHI [Parse empty logs](https://github.com/nedsnodes/NN/issues/42).",
        }
    )
    assert score_always_on_ab_task(task, perfect).value == 1.0


def test_neutral_control_perfect() -> None:
    task = ABTask(task_id="neutral_control", prompt="", quality_measure="rubric_fraction")
    perfect = json.dumps(
        {
            "empty_input_crashes": True,
            "mutates_input": True,
            "touching_intervals_bug_line": 7,
            "fixed_result_for_sample": [[1, 4], [5, 7], [10, 12]],
        }
    )
    assert score_always_on_ab_task(task, perfect).value == 1.0
