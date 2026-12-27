"""What new_file_check says about a path: which rule it breaks, and the right path where only one can be right."""

from __future__ import annotations

from pathlib import Path

import pytest

from nn.PIA.directory_structure.new_file_check.new_file_check import check_new_path, read_agent_names, read_subtypes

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
        "src/nn/test_systems/outside_dependency_tests/codex_cli__outside_dependency_test.py",
        "src/nn/tools/docs/sort_lines__HLD.md",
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
        ("src/nn/tools/sort_lines__common__fast__test.py", "src/nn/tools/tests/sort_lines_common_fast__test.py"),
        ("src/nn/tools/doc_change__list__apply__test.py", "src/nn/tools/tests/doc_change_list_apply__test.py"),
        ("src/nn/tools/sort.v2__test.py", "src/nn/tools/tests/sort.v2__test.py"),
        ("src/nn/tools/sort_lines__test.py", "src/nn/tools/tests/sort_lines__test.py"),
        ("src/nn/tools/sort_lines__outside_dependency_test.py", "src/nn/tools/tests/sort_lines__outside_dependency_test.py"),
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
    ("path", "words"),
    [
        ("src/nn/sort_lines.py", "only directories"),
        ("src/nn/README.md", "only directories"),
        ("src/nn/sort-lines/__init__.py", "directory names"),
        ("src/nn/sort__lines/lines.py", "directory names"),
        ("src/nn/tools/sort-lines.service", "starts with nn-"),
        ("src/nn/tools/sort_lines.service", "starts with nn-"),
        ("src/nn/tools/nn-sort lines.service", "snake_case"),
        ("src/nn/tools/docs/sort_lines__test.py", "tests go in"),
        ("src/nn/tools/sorter/src/sorter/sort_lines__test.py", "tests go in"),
        ("src/nn/tools/sort lines.py", "snake_case"),
        ("src/nn/tools/sort--test.py", "snake_case"),
        ("src/nn/tools/sort-_test.py", "snake_case"),
        ("src/nn/tools/pnpm-lock.yaml", "snake_case"),
        ("src/nn/tools/sort-__fast__test.py", "snake_case"),
        ("src/nn/tools/sort____test.py", "double underscore"),
        ("src/nn/tools/sort-lines-2026-12-26.json", "snake_case"),
        ("src/nn/tools/nn-leader-letter.md", "snake_case"),
        ("src/nn/sort-lines/lines.py", "directory names"),
        ("src/nn/tools/sort_lines__words.json", "double underscore"),
        ("src/nn/tools/sort_lines__HLD.md", "goes in docs/"),
        ("src/nn/tools/docs/sort_lines__prompt.md", "not in docs/"),
        ("src/nn/tools/docs/sort_lines__list.md", "not in docs/"),
    ],
)
def test_no_path_is_named_where_more_than_one_could_be_right(path: str, words: str) -> None:
    problem = _check(path)
    assert problem.right_path is None
    assert words in " ".join(problem.reasons)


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
