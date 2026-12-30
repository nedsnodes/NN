"""What path_rules says about a path: which rules it breaks, and the right path where only one can be right."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from nn.pinfo.directory_structure.path_rules import path_rules
from nn.pinfo.directory_structure.path_rules.path_rules import GLOSSARY, ROSTER, check_new_path, judge, read_agent_names, read_subtypes
from nn.tools.changed_files_check.rule_set_types import Change, Finding
from nn.tools.changed_files_check.rule_sets import read_messages

SUBTYPES = {"test", "outside_dependency_test", "common", "cli", "prompt", "HLD", "contract", "runbook", "test_plan", "AA", "list", "instructions", "agent_eval"}
AGENTS = {"nn-leader", "tools_manager"}
# The 239 files that were new on main from 2026-12-24 21:20 PST to 2026-12-26, one path per line.
NEW_FILES = Path(__file__).with_name("new_files_of_december_2026.txt")


def _check(path: str):
    folder, _, name = path.rpartition("/")
    return check_new_path(folder, name, SUBTYPES, AGENTS)


@pytest.mark.parametrize(
    "path",
    [
        "src/nn/tools/sort_lines/sort_lines.py",
        "src/nn/tools/sort_lines/__init__.py",
        "src/nn/tools/sort_lines/__main__.py",
        "src/nn/tools/sort_lines/.gitignore",
        "src/nn/tools/sort_lines/nn-sort-lines.service",
        "src/nn/tools/sort_lines/nn-sort-lines@.timer",
        "src/nn/tools/sort_lines/tests/sort_lines__test.py",
        "src/nn/tools/sort_lines/tests/sort_lines__common__test.py",
        "src/nn/tools/sort_lines/tests/conftest.py",
        "src/nn/tools/docs/sort_lines__HLD.md",
        "src/nn/tools/docs/sort_lines__contract.md",
        "src/nn/tools/docs/sort_lines__runbook.md",
        "src/nn/tools/docs/sort_lines__test_plan.md",
        "src/nn/tools/tools__AA.md",
        "src/nn/tools/sort_lines__instructions.md",
        "src/nn/tools/docs/tools_risky_cases__list.md",
        "src/nn/tools/sort_lines__prompt.md",
        "src/nn/tools/nn-leader_letter__prompt.md",
        "src/nn/__init__.py",
        "src/nn/conftest.py",
        "src/nn/tools/sort_lines/example__test.json",
        ".agents/skills/sort-lines/SKILL.md",
        "experiments/sort-lines/try__test.py",
    ],
)
def test_a_right_path_gets_no_problem(path: str) -> None:
    assert _check(path) is None


@pytest.mark.parametrize(
    ("path", "right_path"),
    [
        ("src/nn/tools/sort-lines.py", "src/nn/tools/sort_lines.py"),
        ("src/nn/tools/sort.v2__test.py", "src/nn/tools/tests/sort.v2__test.py"),
        ("src/nn/tools/sort_lines__test.py", "src/nn/tools/tests/sort_lines__test.py"),
        ("src/nn/tools/sort_lines__outside_dependency_test.py", "src/nn/tools/tests/sort_lines__outside_dependency_test.py"),
        (
            "src/nn/test_systems/outside_dependency_tests/codex_cli__outside_dependency_test.py",
            "src/nn/test_systems/outside_dependency_tests/tests/codex_cli__outside_dependency_test.py",
        ),
        ("src/nn/tools/sort_lines__judge__prompt.md", "src/nn/tools/sort_lines_judge__prompt.md"),
        (
            "src/nn/test_systems/outside_dependency_tests/runner/runner__test.py",
            "src/nn/test_systems/outside_dependency_tests/runner/tests/runner__test.py",
        ),
        ("src/nn/tools/sort_lines__long__judge__prompt.md", "src/nn/tools/sort_lines_long_judge__prompt.md"),
        ("src/nn/tools/sort-lines__fast__test.py", "src/nn/tools/tests/sort_lines_fast__test.py"),
    ],
)
def test_the_right_path_is_named_where_only_one_can_be_right(path: str, right_path: str) -> None:
    problem = _check(path)
    assert problem.right_path == right_path
    assert _check(right_path) is None


@pytest.mark.parametrize(
    ("path", "rule"),
    [
        ("src/nn/sort_lines.py", "files_directly_in_src_nn"),
        ("src/nn/README.md", "files_directly_in_src_nn"),
        ("src/nn/sort-lines/__init__.py", "directory_name"),
        ("src/nn/sort__lines/lines.py", "directory_name"),
        ("src/nn/tools/sort-lines.service", "job_file_name"),
        ("src/nn/tools/sort_lines.service", "job_file_name"),
        ("src/nn/tools/nn-sort lines.service", "file_name"),
        ("src/nn/tools/docs/sort_lines__test.py", "tests_folder"),
        ("src/nn/tools/sorter/src/sorter/sort_lines__test.py", "tests_folder"),
        ("src/nn/tools/sort lines.py", "file_name"),
        ("src/nn/tools/sort--test.py", "file_name"),
        ("src/nn/tools/sort-_test.py", "file_name"),
        ("src/nn/tools/pnpm-lock.yaml", "file_name"),
        ("src/nn/tools/sort-__fast__test.py", "file_name"),
        ("src/nn/tools/sort____test.py", "known_subtype"),
        ("src/nn/tools/sort-lines-2026-12-26.json", "file_name"),
        ("src/nn/tools/nn-leader-letter.md", "file_name"),
        ("src/nn/sort-lines/lines.py", "directory_name"),
        ("src/nn/tools/sort_lines__words.json", "known_subtype"),
        ("src/nn/tools/sort_lines__HLD.md", "docs_folder"),
        ("src/nn/tools/docs/sort_lines__prompt.md", "kept_out_of_docs"),
        ("src/nn/tools/docs/sort_lines__messages.md", "kept_out_of_docs"),
        ("src/nn/tools/docs/sort_lines__list.md", "kept_out_of_docs"),
        ("src/nn/tools/docs/examples/sort_lines__prompt.md", "kept_out_of_docs"),
        ("src/nn/tools/docs/sort_lines__AA.md", "kept_out_of_docs"),
        ("src/nn/tools/docs/sort_lines__instructions.md", "kept_out_of_docs"),
        ("src/nn/tools/sort_lines__contract.md", "docs_folder"),
        ("src/nn/tools/sort_lines__runbook.md", "docs_folder"),
        ("src/nn/tools/sort_lines__test_plan.md", "docs_folder"),
        ("src/nn/tools/tools_risky_cases__list.md", "docs_folder"),
        ("src/nn/tools/sort_lines__common__fast__test.py", "known_subtype"),
        ("src/nn/tools/doc_change__list__apply__test.py", "known_subtype"),
    ],
)
def test_no_path_is_named_where_more_than_one_could_be_right(path: str, rule: str) -> None:
    problem = _check(path)
    assert problem.right_path is None
    assert rule in problem.rules


@pytest.mark.parametrize(
    ("rule", "wrong", "right", "action"),
    [
        ("files_directly_in_src_nn", "helpers.py", "common/text_lines_sort__common.py", "set_aside"),
        ("directory_name", "marketing/lerner1_website/doc-sync/check.mjs", "marketing/lerner1_website/doc_sync/check.mjs", "tell"),
        ("job_file_name", "tools/sort-lines.timer", "tools/nn-sort-lines.timer", "tell"),
        ("file_name", "marketing/lerner1_website/image-manifest.json", "marketing/lerner1_website/image_manifest.json", "tell"),
        (
            "known_subtype",
            "pinfo/prose_review/cold_read/cold_read__answer_format__prompt.md",
            "pinfo/prose_review/cold_read/cold_read_answer_format__prompt.md",
            "move",
        ),
        ("tests_folder", "marketing/lerner1_website/doc_sync/package__test.py", "marketing/lerner1_website/doc_sync/tests/package__test.py", "move"),
        ("docs_folder", "operations/efficiency/efficiency__contract.md", "operations/efficiency/docs/efficiency__contract.md", "set_aside"),
        ("kept_out_of_docs", "tools/docs/sort_lines__prompt.md", "tools/sort_lines__prompt.md", "set_aside"),
    ],
)
def test_the_examples_of_path_rules_HLD(rule: str, wrong: str, right: str, action: str) -> None:
    problem = _check(f"src/nn/{wrong}")
    assert (problem.rules, problem.action) == ((rule,), action)
    assert problem.right_path == (f"src/nn/{right}" if action == "move" else None)
    assert _check(f"src/nn/{right}") is None


def test_a_name_that_could_mean_two_things_says_nothing_about_its_folder() -> None:
    problem = _check("src/nn/tools/sort--test.py")
    assert (problem.rules, problem.action) == (("file_name",), "tell")
    assert _check("src/nn/tools/sort_risky_cases--list.md").rules == ("file_name",)
    assert "tests_folder" in _check("src/nn/tools/sort--test__test.py").rules  # the ending is clear


def test_subtypes_and_agent_names_are_read_from_the_exported_pages() -> None:
    glossary = "| **Term** | **Meaning** |\n| `NN_handoff, __handoff` | Not `__this`. |\n| `outside_dependency_test, __outside_dependency_test` | A test. |\n"
    assert read_subtypes(glossary) == {"handoff", "outside_dependency_test"}
    assert read_agent_names("| `nn-leader` | Leads. |\n| `tools_manager` | Tools. |\nSee `x`.") == {"nn-leader", "tools_manager"}


def test_a_week_of_real_new_files_raises_no_false_alarm() -> None:
    paths = NEW_FILES.read_text(encoding="utf-8").split()
    assert len(paths) == 239
    flagged = {path for path in paths if _check(path)}
    in_the_middle = {path for path in flagged if path.endswith(("__prompt.md", "__agent_eval.json"))}
    assert len(in_the_middle) == 11 and all(path.count("__") == 2 for path in in_the_middle)
    assert [Path(path).name for path in flagged - in_the_middle] == ["pull_request_combined_test__commands.json"]


class _Files:
    def __init__(self, on_main: dict[str, str]):
        self.on_main = on_main

    def read_on_main(self, path: str) -> str | None:
        return self.on_main.get(path)


def test_judge_reads_the_pages_of_main_and_judges_only_new_files_of_the_repo() -> None:
    files = _Files({GLOSSARY: "| `__prompt` | A prompt. |\n", ROSTER: "| `tools_manager` | Tools. |\n"})
    paths = ["src/nn/tools/sort-lines.py", "src/nn/tools/docs/sort-lines__prompt.md", "src/nn/tools/sort__prompt.md", "experiments/sort-lines.py"]
    changes = [*(Change(path, "new") for path in paths), Change("src/nn/tools/old-name.py", "changed")]
    assert judge(changes, files) == [
        Finding(paths[0], "file_name", "src/nn/tools/sort_lines.py", {"subtype": "sort-lines"}, "move"),
        Finding(paths[1], "file_name", None, {"subtype": "prompt"}, "set_aside"),
        Finding(paths[1], "kept_out_of_docs", None, {"subtype": "prompt"}, "set_aside"),
    ]
    with pytest.raises(FileNotFoundError, match="NN_glossary"):
        judge(changes, _Files({}))
    assert judge([], _Files({})) == []


def test_every_rule_has_a_message_and_every_message_a_rule() -> None:
    code = Path(path_rules.__file__)
    rules = set(re.findall(r'rules\.append\("(\w+)"\)', code.read_text(encoding="utf-8")))
    messages = read_messages(code)
    assert rules == set(messages) and all(messages.values())
