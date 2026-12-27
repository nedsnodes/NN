"""Whether a new file in the repo has the right place and name, by the rules of directory_structure__AA and naming__AA that code can check.

check_new_path is the only entry point. It reads nothing from disk: the caller passes NN_glossary's subtypes and the
agents' names, which read_subtypes and read_agent_names take from the text of those pages.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass

REPO_CODE_FOLDER = "src/nn"
TEST_SUBTYPES = {"test", "outside_dependency_test"}
OUTSIDE_TESTS_FOLDER = "src/nn/test_systems/outside_dependency_tests"  # for those of no other subsystem: test_systems__AA, section 5
DOCS_SUBTYPES = {"HLD", "contract", "runbook", "test_plan"}
NOT_DOCS_SUBTYPES = {"AA", "prompt", "instructions", "list", "skills"}
OUTSIDE_NAMES = {"__init__.py", "__main__.py", "conftest.py", "package-lock.json", "README.md"}  # a language or outside tool requires them
TOP_NAMES = {"__init__.py", "conftest.py"}
RISKY_CASES_LIST = "_risky_cases__list"  # test_systems__runbook puts it in docs/, beside the contract
OWN_EXTENSIONS = {"py", "md", "sh"}  # other names with a hyphen may be required by an outside tool that OUTSIDE_NAMES doesn't list
UNIT_EXTENSIONS = {"service", "timer", "plist"}
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass(frozen=True)
class PathProblem:
    reasons: tuple[str, ...]
    right_path: str | None  # None where more than one path could be right


def read_subtypes(glossary: str) -> frozenset[str]:
    """The subtypes that NN_glossary's Markdown export defines, without their __."""
    terms = [line.split("|")[1].replace("\\", "") for line in glossary.splitlines() if line.startswith("|")]
    return frozenset(subtype for term in terms for subtype in re.findall(r"(?<!\w)__(\w+)", term))


def read_agent_names(roster: str) -> frozenset[str]:
    return frozenset(re.findall(r"^\| `([\w-]+)`", roster, re.MULTILINE))


def check_new_path(folder: str, name: str, subtypes: Collection[str], agent_names: Collection[str]) -> PathProblem | None:
    """None if folder/name, both relative to the top of the repo, breaks no rule that this module holds."""
    if folder != REPO_CODE_FOLDER and not folder.startswith(REPO_CODE_FOLDER + "/"):
        return None
    reasons = []
    certain = True  # whether one path alone can be right
    if folder == REPO_CODE_FOLDER and name not in TOP_NAMES:
        reasons.append(f"only directories, __init__.py and conftest.py go directly in {REPO_CODE_FOLDER}/")
        certain = False
    if "-" in folder or " " in folder or "__" in folder:
        reasons.append("directory names are snake_case, without hyphens, spaces or double underscores")
        certain = False
    if name in OUTSIDE_NAMES or name.startswith("."):
        return PathProblem(tuple(reasons), None) if reasons else None
    stem, dot, extension = name.rpartition(".") if "." in name else (name, "", "")
    if re.search(r"--|-_|_-|___", stem):  # which underscores were meant to mark a subtype?
        certain = False
    if extension in UNIT_EXTENSIONS and not stem.startswith("nn-"):
        reasons.append("the name of a service, timer or plist starts with nn-")
        certain = False
    elif extension not in UNIT_EXTENSIONS or " " in stem:
        without_agents = stem
        for agent in agent_names:
            without_agents = without_agents.replace(agent, "")
        if "-" in without_agents or " " in stem:
            reasons.append("names are snake_case, without hyphens or spaces")
            certain = certain and extension in OWN_EXTENSIONS and without_agents == stem and " " not in stem and not DATE.search(stem)
            stem = stem.replace("-", "_")
    base, *parts = stem.split("__")
    if any(part not in subtypes for part in parts):
        reasons.append("a double underscore comes only before a subtype that NN_glossary defines")
        certain = certain and bool(base) and parts[-1] in subtypes
        while parts and any(part not in subtypes for part in parts):
            base += f"_{parts.pop(0)}"
        stem = "__".join([base, *parts])
    subtype = parts[-1] if parts else ""
    folders = folder.split("/")
    right_folder = folder
    if extension == "py" and subtype in TEST_SUBTYPES and "tests" not in folders and (subtype, folder) != ("outside_dependency_test", OUTSIDE_TESTS_FOLDER):
        reasons.append("tests go in the tests/ of their subsystem")
        certain = certain and not {"docs", "src"} & set(folders[1:])  # the subsystem's own folder is further up
        right_folder = f"{folder}/tests"
    if extension == "md" and subtype in DOCS_SUBTYPES and "docs" not in folders:
        reasons.append(f"a __{subtype} goes in docs/")
        certain = False
    if extension == "md" and subtype in NOT_DOCS_SUBTYPES and folders[-1] == "docs" and not stem.endswith(RISKY_CASES_LIST):
        reasons.append(f"a __{subtype} goes in its subsystem's own directory, not in docs/")
        certain = False
    if not reasons:
        return None
    return PathProblem(tuple(reasons), f"{right_folder}/{stem}{dot}{extension}" if certain else None)
