"""Read project_settings.json, the file at the top of a project's repo that tells NN's programs how to set the project up, check it and test it.

NN is one such project. Each setting:
  setup          the commands that get a fresh checkout ready, such as uv sync; may be empty
  checks         the commands that check it without testing it, such as a linter; may be empty
  tests          the commands that test it; at least one
  required_test  the start of a command that tests must hold at the top of the repo, so that nobody drops the project's tests unseen
  test_selection how affected_tests_run chooses what to run. all: every command in tests; NN_tests_by_links: NN's tests that the changes can affect
A command is a pair [FOLDER, COMMAND]: bash runs COMMAND in FOLDER, which is relative to the top of the repo and "" for the top.

Names that aren't listed here are ignored. Otherwise the merge gate, which runs main's code, would refuse the pull request that adds a setting.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

PROJECT_SETTINGS_FILE_NAME = "project_settings.json"
TEST_SELECTIONS = ("all", "NN_tests_by_links")

FolderCommand = tuple[str, str]


class ProjectSettingsError(ValueError):
    """The file can't be used; the message names it and the setting."""


@dataclass(frozen=True)
class ProjectSettings:
    setup: tuple[FolderCommand, ...]
    checks: tuple[FolderCommand, ...]
    tests: tuple[FolderCommand, ...]
    required_test: str
    test_selection: str


def parse_project_settings(text: str) -> ProjectSettings:
    """The settings in the text of a project_settings.json, or ProjectSettingsError."""
    try:
        settings = json.loads(text)
    except ValueError as error:
        raise ProjectSettingsError(f"{PROJECT_SETTINGS_FILE_NAME} isn't valid JSON ({error})") from None
    if not isinstance(settings, dict):
        raise ProjectSettingsError(f"{PROJECT_SETTINGS_FILE_NAME} must hold a JSON object")
    setup, checks, tests = (_parse_commands(settings, name) for name in ("setup", "checks", "tests"))
    if not tests:
        raise ProjectSettingsError(f"tests in {PROJECT_SETTINGS_FILE_NAME} must hold at least one command")
    required_test = settings.get("required_test")
    if not isinstance(required_test, str) or not required_test.strip():
        raise ProjectSettingsError(f"required_test in {PROJECT_SETTINGS_FILE_NAME} must be the start of a command in tests")
    test_selection = settings.get("test_selection")
    if test_selection not in TEST_SELECTIONS:
        raise ProjectSettingsError(f"test_selection in {PROJECT_SETTINGS_FILE_NAME} must be one of these: {', '.join(TEST_SELECTIONS)}")
    return ProjectSettings(setup, checks, tests, required_test, test_selection)


def has_required_test(tests: tuple[FolderCommand, ...], required_test: str) -> bool:
    """Whether one of the commands, at the top of the repo, is required_test, alone or with more arguments."""
    return any(folder == "" and f"{command} ".startswith(f"{required_test} ") for folder, command in tests)


def _parse_commands(settings: dict, name: str) -> tuple[FolderCommand, ...]:
    commands = settings.get(name)
    if not isinstance(commands, list) or not all(
        isinstance(pair, list) and len(pair) == 2 and all(isinstance(part, str) for part in pair) for pair in commands
    ):
        raise ProjectSettingsError(f"{name} in {PROJECT_SETTINGS_FILE_NAME} must be a list of [FOLDER, COMMAND] pairs, both strings")
    return tuple((folder, command) for folder, command in commands)
