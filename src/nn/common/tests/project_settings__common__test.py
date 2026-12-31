"""The reader of project_settings.json (design_to_main__contract, section 2.1)."""

import json

import pytest

from nn.common.project_settings__common import PROJECT_SETTINGS_FILE_NAME, ProjectSettingsError, has_required_test, parse_project_settings

GOOD = {"setup": [], "checks": [["", "ruff"]], "tests": [["", "test it"], ["inner", "test more"]], "required_test": "test"}


def test_good_settings_are_read_and_other_names_ignored():
    read = parse_project_settings(json.dumps(GOOD | {"a_later_setting": 5}))
    assert (read.setup, read.checks, read.tests) == ((), (("", "ruff"),), (("", "test it"), ("inner", "test more")))
    assert read.required_test == "test"


@pytest.mark.parametrize("text", ["", "{not json", "[]", "null"])
def test_a_text_that_is_no_json_object_is_refused(text):
    with pytest.raises(ProjectSettingsError, match="project_settings.json"):
        parse_project_settings(text)


# Each bad command stands beside a good one, so that only the bad one can be refused. "ab" could pass for a pair.
BAD_LISTS = [None, 5, "ab", {}, *([["", "good"], bad] for bad in (5, "ab", ["true"], ["", "true", "more"], ["", 5], [5, "true"]))]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        *(("tests", value) for value in [*BAD_LISTS, []]),
        *((name, value) for name in ("setup", "checks") for value in (None, [["", 5]])),
        *(("required_test", value) for value in (None, 5, "", ["test"])),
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


@pytest.mark.parametrize(
    ("command", "expected"),
    [(("", "npm test"), True), (("", "npm test --all"), True), (("", "npm tests"), False), (("", "echo npm test"), False), (("inner", "npm test"), False)],
)
def test_the_required_test_is_a_command_at_the_top_that_starts_with_it(command, expected):
    assert has_required_test((("", "true"), command), "npm test") is expected
