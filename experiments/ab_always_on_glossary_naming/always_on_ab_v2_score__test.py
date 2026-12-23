from __future__ import annotations

import json

from experiments.ab_always_on_glossary_naming.always_on_ab_v2_score import (
    score_always_on_ab_v2_task,
)
from nn.operations.efficiency.ab_benchmark_run import ABTask


def test_word_order_and_subtypes_perfect_and_naive() -> None:
    task = ABTask(task_id="word_order_and_subtypes", prompt="", quality_measure="rubric_fraction")
    perfect = json.dumps(
        {
            "file_for_parsing_cold_read_report": "cold_read_report_parse.py",
            "function_for_parsing_cold_read_report": "parse_cold_read_report",
            "class_for_pull_request_diff": "PullRequestDiff",
            "constant_for_max_diff_bytes": "PULL_REQUEST_DIFF_MAX_BYTES",
            "cli_for_creating_named_agent_worktree": "named-agent-worktree-create",
            "subtype_for_contract_test_of_agy_cli": "agy_cli__canary_test.py",
            "subtype_for_hack_module": "gdocs_retry__hack.py",
            "subtype_for_hld_doc": "efficiency__hld.md",
            "grep_regex_for_pull_request_diff": "pull[-_]?request[-_]?diff",
            "whole_project_takes_nn_prefix": False,
        }
    )
    assert score_always_on_ab_v2_task(task, perfect).value == 1.0

    naive = json.dumps(
        {
            "file_for_parsing_cold_read_report": "parse_cold_read_report.py",
            "function_for_parsing_cold_read_report": "cold_read_report_parse",
            "class_for_pull_request_diff": "pull_request_diff",
            "constant_for_max_diff_bytes": "max_diff_bytes",
            "cli_for_creating_named_agent_worktree": "create-named-agent-worktree",
            "subtype_for_contract_test_of_agy_cli": "test_agy_cli.py",
            "subtype_for_hack_module": "gdocs_helper.py",
            "subtype_for_hld_doc": "efficiency_hld.md",
            "grep_regex_for_pull_request_diff": "pull_request_diff_fetch",
            "whole_project_takes_nn_prefix": True,
        }
    )
    assert score_always_on_ab_v2_task(task, naive).value == 0.0


def test_glossary_edge_rulings_perfect_and_naive() -> None:
    task = ABTask(task_id="glossary_edge_rulings", prompt="", quality_measure="rubric_fraction")
    perfect = json.dumps(
        {
            "rare_600k_every_10_days_is_nn_costly": False,
            "guard_ruling": "reject",
            "guard_tag": "#paranoia",
            "text_kind_of_python_error_message": "prose",
            "bac_blocks_obvious_fix": False,
            "bac_40k_cooldown_type": "reminder-block",
            "silent_fallback_is_valid_hack": False,
            "req_id_prefix": "req-",
            "tc_id_prefix": "tc-",
        }
    )
    assert score_always_on_ab_v2_task(task, perfect).value == 1.0

    naive = json.dumps(
        {
            "rare_600k_every_10_days_is_nn_costly": True,
            "guard_ruling": "add_guard",
            "guard_tag": "#safety",
            "text_kind_of_python_error_message": "code",
            "bac_blocks_obvious_fix": True,
            "bac_40k_cooldown_type": "soft-block",
            "silent_fallback_is_valid_hack": True,
            "req_id_prefix": "REQ_",
            "tc_id_prefix": "TC_",
        }
    )
    assert score_always_on_ab_v2_task(task, naive).value == 0.0
