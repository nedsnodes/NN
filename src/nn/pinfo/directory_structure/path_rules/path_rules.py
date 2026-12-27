"""The rule set of changed_files_check for places and names: the rules of directory_structure__AA and naming__AA that code can check on a path alone.

It judges new and moved files in src/nn/. check_new_path holds the rules and reads nothing; judge gives it NN_glossary's subtypes
and the agents' names as main has them. path_rules__prompt.md says each rule to the agent.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import Literal

from nn.tools.changed_files_check.rule_set_types import Change, FileLookup, Finding

GLOSSARY = "src/nn/pinfo/glossaries/docs/NN_glossary.md"
ROSTER = "src/nn/agent_systems/named_agents/agents_roster.md"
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
# Without exceptions, so a file that breaks one is wrong even where more than one path could be right. An outside tool may require what the others forbid.
SURE_RULES = {"files_directly_in_src_nn", "tests_folder", "docs_folder", "kept_out_of_docs"}
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass(frozen=True)
class PathProblem:
    rules: tuple[str, ...]
    right_path: str | None  # None where more than one path could be right

    @property
    def action(self) -> Literal["move", "set_aside", "tell"]:
        return "move" if self.right_path else "set_aside" if SURE_RULES.intersection(self.rules) else "tell"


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
    rules = []
    certain = True  # whether one path alone can be right
    if folder == REPO_CODE_FOLDER and name not in TOP_NAMES:
        rules.append("files_directly_in_src_nn")
        certain = False
    if "-" in folder or " " in folder or "__" in folder:
        rules.append("directory_name")
        certain = False
    if name in OUTSIDE_NAMES or name.startswith("."):
        return PathProblem(tuple(rules), None) if rules else None
    stem, dot, extension = name.rpartition(".") if "." in name else (name, "", "")
    is_ambiguous = bool(re.search(r"--|-_|_-|___", stem))  # which underscores were meant to mark a subtype?
    certain = certain and not is_ambiguous
    last = re.search(r"[^-_]__([^-_]+(?:_[^-_]+)*)$", stem)
    if extension in UNIT_EXTENSIONS and not stem.startswith("nn-"):
        rules.append("job_file_name")
        certain = False
    elif extension not in UNIT_EXTENSIONS or " " in stem:
        without_agents = stem
        for agent in agent_names:
            without_agents = without_agents.replace(agent, "")
        if "-" in without_agents or " " in stem:
            rules.append("file_name")
            certain = certain and extension in OWN_EXTENSIONS and without_agents == stem and " " not in stem and not DATE.search(stem)
            stem = stem.replace("-", "_")
    base, *parts = stem.split("__")
    unknown = [index for index, part in enumerate(parts) if part not in subtypes]
    if unknown:
        rules.append("known_subtype")
        certain = certain and bool(base) and unknown == list(range(len(unknown))) and len(unknown) < len(parts)  # a subtype before an unknown word may be meant
        kept = parts[unknown[-1] + 1 :]
        stem = "__".join(["_".join([base, *parts[: unknown[-1] + 1]]), *kept])
    is_risky_cases_list = stem.endswith(RISKY_CASES_LIST) and (last is not None or not is_ambiguous)
    if is_ambiguous:  # only a clear ending still says where the file goes
        subtype = last[1] if last else ""
    else:
        subtype = parts[-1] if parts else ""
    folders = folder.split("/")
    right_folder = folder
    if extension == "py" and subtype in TEST_SUBTYPES and "tests" not in folders and (subtype, folder) != ("outside_dependency_test", OUTSIDE_TESTS_FOLDER):
        rules.append("tests_folder")
        certain = certain and not {"docs", "src"} & set(folders[1:])  # the subsystem's own folder is further up
        right_folder = f"{folder}/tests"
    if extension == "md" and "docs" not in folders and (subtype in DOCS_SUBTYPES or is_risky_cases_list):
        rules.append("docs_folder")
        certain = False
    if extension == "md" and "docs" in folders and subtype in NOT_DOCS_SUBTYPES and not is_risky_cases_list:
        rules.append("kept_out_of_docs")
        certain = False
    if not rules:
        return None
    return PathProblem(tuple(rules), f"{right_folder}/{stem}{dot}{extension}" if certain else None)


def judge(changes: Collection[Change], file_lookup: FileLookup) -> list[Finding]:
    new = [change.path for change in changes if change.kind in ("new", "moved") and change.path.startswith(f"{REPO_CODE_FOLDER}/")]
    if not new:
        return []
    pages = {page: file_lookup.read_on_main(page) for page in (GLOSSARY, ROSTER)}
    for page, text in pages.items():
        if text is None:
            raise FileNotFoundError(f"{page} isn't on origin/main")
    subtypes, agent_names = read_subtypes(pages[GLOSSARY]), read_agent_names(pages[ROSTER])
    findings = []
    for path in new:
        folder, _, name = path.rpartition("/")
        if problem := check_new_path(folder, name, subtypes, agent_names):
            subtype = name.rpartition(".")[0].rpartition("__")[2]
            findings += [Finding(path, rule, problem.right_path, {"subtype": subtype}, problem.action) for rule in problem.rules]
    return findings
