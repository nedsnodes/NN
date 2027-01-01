"""Read project_settings.json, the file at the top of a project's repo that tells NN's programs how to set the project up, check it and test it.

NN is one such project. Each setting that every project has:
  main_branch    the branch that work is merged into, such as main
  worktrees      the folder that holds the worktrees, relative to the main checkout, such as ../NN-worktrees
  setup          the commands that get a fresh checkout ready, such as uv sync; may be empty
  checks         the commands that check it without testing it, such as a linter; may be empty
  tests          the commands that test it; at least one
  required_test  the start of a command that tests must hold at the top of the repo, so that nobody drops the project's tests unseen
  test_selection how affected_tests_run chooses what to run. all: every command in tests; NN_tests_by_links: NN's tests that the changes can affect
  manager        the agent that decides where the author of a pull request can't
  reviewers      whose approval a merge needs: ["claude"] or ["claude", "codex_or_agy"]
  review_rules   the files of the project that the reviewers get as its rules; may be empty
  github_checks  required: a merge needs at least one check on GitHub. none: it doesn't. Either way, every check that is there must have passed
One may be left out:
  review_brief_parts  a file with the project's own words for the reviewers' prompts, as review_brief_parts__messages.md in code_review says
Three more are true or false, and false if they are missing. Only NN's file has them:
  branch_owner_from_session_name  whether NN_AGENT_NAME says whose branch it is; otherwise the worktree's folder does
  pages_line                      whether a pull request's description needs the line "Pages: ..."
  trials                          whether NN's running trials apply
A command is a pair [FOLDER, COMMAND]: bash runs COMMAND in FOLDER, which is relative to the top of the repo and "" for the top.

Names that aren't listed here are ignored. Otherwise the merge gate, which runs main's code, would refuse the pull request that adds a setting.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass

PROJECT_SETTINGS_FILE_NAME = "project_settings.json"
TEST_SELECTIONS = ("all", "NN_tests_by_links")
REVIEWER_CHOICES = (["claude"], ["claude", "codex_or_agy"])
GITHUB_CHECKS_CHOICES = ("required", "none")

FolderCommand = tuple[str, str]


class ProjectSettingsError(ValueError):
    """The file can't be used; the message names it and the setting."""


@dataclass(frozen=True)
class ProjectSettings:
    main_branch: str
    worktrees: str
    setup: tuple[FolderCommand, ...]
    checks: tuple[FolderCommand, ...]
    tests: tuple[FolderCommand, ...]
    required_test: str
    test_selection: str
    branch_owner_from_session_name: bool
    pages_line: bool
    trials: bool


@dataclass(frozen=True)
class ReviewSettings:
    manager: str
    reviewers: tuple[str, ...]
    review_rules: tuple[str, ...]
    review_brief_parts: str | None = None
    pages_line: bool = False
    trials: bool = False

    @property
    def reviewer_texts(self) -> tuple[str, ...]:
        """The files that change what the reviewers do, so a change to one is reviewed as a text for agents, whatever its name."""
        return (*self.review_rules, *([self.review_brief_parts] if self.review_brief_parts else []))


@dataclass(frozen=True)
class MergeSettings:
    main_branch: str
    reviewers: tuple[str, ...]
    github_checks: str


def parse_project_settings(text: str) -> ProjectSettings:
    """The settings in the text of a project_settings.json, or ProjectSettingsError. Those for reviews and merging are left out: the two functions below read them."""
    settings = _parse_object(text)
    setup, checks, tests = (_parse_commands(settings, name) for name in ("setup", "checks", "tests"))
    if not tests:
        raise ProjectSettingsError(f"tests in {PROJECT_SETTINGS_FILE_NAME} must hold at least one command")
    test_selection = settings.get("test_selection")
    if test_selection not in TEST_SELECTIONS:
        raise ProjectSettingsError(f"test_selection in {PROJECT_SETTINGS_FILE_NAME} must be one of these: {', '.join(TEST_SELECTIONS)}")
    return ProjectSettings(
        main_branch=_parse_main_branch(settings),
        worktrees=_parse_text(settings, "worktrees", "the folder of the worktrees, relative to the main checkout"),
        setup=setup,
        checks=checks,
        tests=tests,
        required_test=_parse_text(settings, "required_test", "the start of a command in tests"),
        test_selection=test_selection,
        branch_owner_from_session_name=_parse_switch(settings, "branch_owner_from_session_name"),
        pages_line=_parse_switch(settings, "pages_line"),
        trials=_parse_switch(settings, "trials"),
    )


def parse_review_settings(text: str) -> ReviewSettings:
    """The settings for reviews in the text of a project_settings.json, or ProjectSettingsError."""
    settings = _parse_object(text)
    manager = _parse_text(settings, "manager", "the agent that decides where an author can't")
    reviewers = _parse_reviewers(settings)
    rules, parts = settings.get("review_rules"), settings.get("review_brief_parts")
    if not isinstance(rules, list) or not all(isinstance(path, str) for path in rules):
        raise ProjectSettingsError(f"review_rules in {PROJECT_SETTINGS_FILE_NAME} must be a list of paths, or [] if the reviewers get no rules")
    if not isinstance(parts, str | None):
        raise ProjectSettingsError(f"review_brief_parts in {PROJECT_SETTINGS_FILE_NAME} must be a path, or left out")
    return ReviewSettings(manager, reviewers, tuple(rules), parts, _parse_switch(settings, "pages_line"), _parse_switch(settings, "trials"))


def parse_merge_settings(text: str) -> MergeSettings:
    """The settings for merging in the text of a project_settings.json, or ProjectSettingsError."""
    settings = _parse_object(text)
    github_checks = settings.get("github_checks")
    if github_checks not in GITHUB_CHECKS_CHOICES:
        raise ProjectSettingsError(f"github_checks in {PROJECT_SETTINGS_FILE_NAME} must be one of these: {', '.join(GITHUB_CHECKS_CHOICES)}")
    return MergeSettings(_parse_main_branch(settings), _parse_reviewers(settings), github_checks)


def has_required_test(tests: tuple[FolderCommand, ...], required_test: str) -> bool:
    """Whether one of the commands, at the top of the repo, is required_test, alone or with more arguments."""
    return any(folder == "" and f"{command} ".startswith(f"{required_test} ") for folder, command in tests)


def environment_without_nn_python(environ: Mapping[str, str]) -> dict[str, str]:
    """The environment for a project's own commands. uv run --project ~/NN puts NN's Python into it, and they would run with that."""
    environment = dict(environ)
    nn_python = environment.pop("VIRTUAL_ENV", None)
    if nn_python and "PATH" in environment:
        programs = os.path.join(nn_python, "bin")
        environment["PATH"] = os.pathsep.join(folder for folder in environment["PATH"].split(os.pathsep) if folder != programs)
    return environment


def _parse_object(text: str) -> dict:
    try:
        settings = json.loads(text)
    except ValueError as error:
        raise ProjectSettingsError(f"{PROJECT_SETTINGS_FILE_NAME} isn't valid JSON ({error})") from None
    if not isinstance(settings, dict):
        raise ProjectSettingsError(f"{PROJECT_SETTINGS_FILE_NAME} must hold a JSON object")
    return settings


def _parse_text(settings: dict, name: str, meaning: str) -> str:
    text = settings.get(name)
    if not isinstance(text, str) or not text.strip():
        raise ProjectSettingsError(f"{name} in {PROJECT_SETTINGS_FILE_NAME} must be {meaning}")
    return text


def _parse_main_branch(settings: dict) -> str:
    return _parse_text(settings, "main_branch", "the name of the branch that work is merged into")


def _parse_reviewers(settings: dict) -> tuple[str, ...]:
    reviewers = settings.get("reviewers")
    if reviewers not in REVIEWER_CHOICES:
        raise ProjectSettingsError(f"reviewers in {PROJECT_SETTINGS_FILE_NAME} must be one of {', '.join(map(json.dumps, REVIEWER_CHOICES))}")
    return tuple(reviewers)


def _parse_switch(settings: dict, name: str) -> bool:
    switch = settings.get(name, False)
    if not isinstance(switch, bool):
        raise ProjectSettingsError(f"{name} in {PROJECT_SETTINGS_FILE_NAME} must be true or false")
    return switch


def _parse_commands(settings: dict, name: str) -> tuple[FolderCommand, ...]:
    commands = settings.get(name)
    if not isinstance(commands, list) or not all(
        isinstance(pair, list) and len(pair) == 2 and all(isinstance(part, str) for part in pair) for pair in commands
    ):
        raise ProjectSettingsError(f"{name} in {PROJECT_SETTINGS_FILE_NAME} must be a list of [FOLDER, COMMAND] pairs, both strings")
    return tuple((folder, command) for folder, command in commands)
