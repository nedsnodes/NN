"""The readers of project_settings.json (design_to_main__contract, section 2.1, and for reviews code_review__contract, section 2)."""

import json

import pytest

from nn.common.project_settings__common import (
    PROJECT_SETTINGS_FILE_NAME,
    ProjectSettingsError,
    environment_without_nn_python,
    has_required_test,
    parse_merge_settings,
    parse_project_settings,
    parse_review_settings,
)

GOOD = {
    "main_branch": "trunk",
    "worktrees": "../its-worktrees",
    "setup": [],
    "checks": [["", "ruff"]],
    "tests": [["", "test it"], ["inner", "test more"]],
    "required_test": "test",
    "test_selection": "all",
}
ONLY_IN_NN = ("branch_owner_from_session_name", "pages_line", "trials")


def test_good_settings_are_read_and_other_names_ignored():
    read = parse_project_settings(json.dumps(GOOD | {"a_later_setting": 5}))
    assert (read.setup, read.checks, read.tests) == ((), (("", "ruff"),), (("", "test it"), ("inner", "test more")))
    assert (read.main_branch, read.worktrees, read.required_test) == ("trunk", "../its-worktrees", "test")
    assert read.test_selection == "all"
    assert parse_project_settings(json.dumps(GOOD | {"test_selection": "NN_tests_by_links"})).test_selection == "NN_tests_by_links"


@pytest.mark.parametrize("name", ONLY_IN_NN)
def test_each_setting_that_only_nn_has_is_false_unless_the_file_says_true(name):
    for value in (True, False):
        read = parse_project_settings(json.dumps(GOOD | {name: value}))
        assert {one: getattr(read, one) for one in ONLY_IN_NN} == dict.fromkeys(ONLY_IN_NN, False) | {name: value}


@pytest.mark.parametrize("text", ["", "{not json", "[]", "null"])
def test_a_text_that_is_no_json_object_is_refused(text):
    for parse in (parse_project_settings, parse_merge_settings):
        with pytest.raises(ProjectSettingsError, match="project_settings.json"):
            parse(text)


# Each bad command stands beside a good one, so that only the bad one can be refused. "ab" could pass for a pair.
BAD_LISTS = [None, 5, "ab", {}, *([["", "good"], bad] for bad in (5, "ab", ["true"], ["", "true", "more"], ["", 5], [5, "true"]))]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        *(("tests", value) for value in [*BAD_LISTS, []]),
        *((name, value) for name in ("setup", "checks") for value in (None, [["", 5]])),
        *(("required_test", value) for value in (None, 5, "", ["test"])),
        *((name, value) for name in ("main_branch", "worktrees") for value in (None, 5)),
        *(("test_selection", value) for value in (None, "", "some", ["all"])),
        *((name, "false") for name in ONLY_IN_NN),
    ],
)
def test_a_setting_of_another_shape_is_refused_and_named(name, value):
    with pytest.raises(ProjectSettingsError) as error:
        parse_project_settings(json.dumps(GOOD | {name: value}))
    assert PROJECT_SETTINGS_FILE_NAME in str(error.value) and name in str(error.value)


@pytest.mark.parametrize("name", GOOD)
def test_a_missing_setting_is_refused_and_named(name):
    with pytest.raises(ProjectSettingsError) as error:
        parse_project_settings(json.dumps({key: value for key, value in GOOD.items() if key != name}))
    assert PROJECT_SETTINGS_FILE_NAME in str(error.value) and name in str(error.value)


REQUIRED_FOR_REVIEWS = {"manager": "some_manager", "reviewers": ["claude"], "review_rules": []}
REVIEWS = REQUIRED_FOR_REVIEWS | {"review_rules": ["docs/rules.md"], "review_brief_parts": "docs/words.md", "pages_line": True, "trials": True}


def test_the_settings_for_reviews_are_read_and_those_left_out_are_off():
    read = parse_review_settings(json.dumps(GOOD | REVIEWS | {"reviewers": ["claude", "codex_or_agy"], "a_later_setting": 5}))
    assert (read.manager, list(read.reviewers), list(read.review_rules)) == ("some_manager", ["claude", "codex_or_agy"], ["docs/rules.md"])
    assert (read.review_brief_parts, read.pages_line, read.trials) == ("docs/words.md", True, True)
    read = parse_review_settings(json.dumps(REQUIRED_FOR_REVIEWS))
    assert (list(read.reviewers), list(read.review_rules), read.pages_line, read.trials) == (["claude"], [], False, False)
    assert not read.review_brief_parts


@pytest.mark.parametrize("name", REQUIRED_FOR_REVIEWS)
def test_a_missing_setting_for_reviews_is_refused_and_named(name):
    with pytest.raises(ProjectSettingsError) as error:
        parse_review_settings(json.dumps({key: value for key, value in REVIEWS.items() if key != name}))
    assert PROJECT_SETTINGS_FILE_NAME in str(error.value) and name in str(error.value)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        *(("review_rules", value) for value in (None, "docs/rules.md", [5])),
        *(("manager", value) for value in (None, "", ["some_manager"])),
        *(("reviewers", value) for value in (None, "claude", [], ["codex_or_agy"], ["claude", "codex"], ["claude", "codex_or_agy", "agy"])),
        ("review_brief_parts", 5),
        ("pages_line", "false"),
        ("trials", "false"),
    ],
)
def test_a_setting_for_reviews_of_another_shape_is_refused_and_named(name, value):
    with pytest.raises(ProjectSettingsError) as error:
        parse_review_settings(json.dumps(REVIEWS | {name: value}))
    assert PROJECT_SETTINGS_FILE_NAME in str(error.value) and name in str(error.value)


FOR_MERGES = {"main_branch": "trunk", "reviewers": ["claude"], "github_checks": "none"}


def test_the_settings_for_merges_are_read_whatever_the_others_are():
    read = parse_merge_settings(json.dumps(FOR_MERGES | {"tests": 5}))
    assert (read.main_branch, read.reviewers, read.github_checks) == ("trunk", ("claude",), "none")
    read = parse_merge_settings(json.dumps(FOR_MERGES | {"reviewers": ["claude", "codex_or_agy"], "github_checks": "required"}))
    assert (read.reviewers, read.github_checks) == (("claude", "codex_or_agy"), "required")


@pytest.mark.parametrize(
    ("name", "values"),
    [
        ("main_branch", (None, 5)),
        ("reviewers", (None, "claude", [], ["codex_or_agy"], ["claude", "codex"])),
        ("github_checks", (None, "", "optional", False, ["required"])),
    ],
)
def test_a_missing_or_wrong_setting_for_merges_is_refused_and_named(name, values):
    """Otherwise a typing error could switch off a review or the checks."""
    without = {key: value for key, value in FOR_MERGES.items() if key != name}
    for settings in (without, *(FOR_MERGES | {name: value} for value in values)):
        with pytest.raises(ProjectSettingsError) as error:
            parse_merge_settings(json.dumps(settings))
        assert PROJECT_SETTINGS_FILE_NAME in str(error.value) and name in str(error.value), settings


@pytest.mark.parametrize(
    ("command", "expected"),
    [(("", "npm test"), True), (("", "npm test --all"), True), (("", "npm tests"), False), (("", "echo npm test"), False), (("inner", "npm test"), False)],
)
def test_the_required_test_is_a_command_at_the_top_that_starts_with_it(command, expected):
    assert has_required_test((("", "true"), command), "npm test") is expected


def test_a_projects_commands_do_not_get_nns_own_python():
    """Otherwise a project's python or pytest would be the one of NN, which starts them."""
    environment = {"PATH": "/usr/local/bin:/nn/.venv/bin:/nn/.venv/bin-of-another:/usr/bin", "HOME": "/home/x"}
    before = environment | {"VIRTUAL_ENV": "/nn/.venv"}
    given = dict(before)
    assert environment_without_nn_python(given) == {"PATH": "/usr/local/bin:/nn/.venv/bin-of-another:/usr/bin", "HOME": "/home/x"}
    assert given == before
    assert environment_without_nn_python(environment) == environment
