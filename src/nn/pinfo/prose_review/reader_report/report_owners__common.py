"""Who gets a report of reader_report: the agent that owns the text, by the rules of directory_structure__AA, or someone in its place.

find_text_owner knows the owner of a file. Only nn-gdocs knows the owner of a Google Doc, so send looks that up. Pages and Drive can name an
agent that is gone, so find_recipient has the last word on who is messaged.
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Mapping
from pathlib import Path, PurePosixPath

from nn.common.nn_agents_config__common import NnAgentsConfigError, nn_agents_config_path, read_nn_agents_config
from nn.common.page_owner_find__common import find_header_owner, find_owner
from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep import LEADER, normalize_agent_name
from nn.pinfo.prose_review.reader_report.report_places__common import PAGE, Place, normalize_text

DEFAULT_RECIPIENT = "pinfo_manager"
CODE_FOLDER = PurePosixPath("src/nn")
SHARED_CODE_FOLDER = CODE_FOLDER / "common"
SHARED_CODE_OWNER, SHARED_CODE_TEST_OWNER = "maintenance_manager", "maintenance_test_manager"
OWNER_OUTSIDE_SUBSYSTEMS = "maintenance_manager"
DEFAULT_TEST_OWNER = "test_systems_manager"
# Reports on these rules, which another trial shows to agents, go to the agent that runs that trial, whatever file they name.
RULES_FILE = "src/nn/design_to_main/git_and_github/task_to_pull_request/code_writer_rules_trial.py"
RULES_OWNER = "code_review_system_manager"
MIN_WORDS_IN_RULES = 8  # shorter quotes can stand in another page too


def find_text_owner(place: Place, quote: str, home: Path) -> str:
    """The agent that owns the text, or "" for a Google Doc, whose owner only nn-gdocs knows, and for a file whose __AA page names none."""
    checkout = home / "NN"
    if _is_about_rules(place, quote, checkout):
        return RULES_OWNER
    if place.file is None:
        return ""
    header_owner = _find_header_owner(place, place.file, checkout)
    return normalize_agent_name(header_owner) if header_owner else _find_folder_owner(PurePosixPath(place.where), checkout, home)


def read_agent_names(home: Path) -> list[str]:
    """The live agents. nn-leader isn't among them, because nn-agents.json doesn't list it."""
    config = nn_agents_config_path(home)
    agents = read_nn_agents_config(config).get("agents")
    if not isinstance(agents, dict):
        raise NnAgentsConfigError(f"{config} has no object under agents")
    return list(agents)


def read_recipients(home: Path) -> dict[str, str]:
    """By its normalized name, each agent that can get a message, as nn-agents.json spells it."""
    return {LEADER: LEADER, **{normalize_agent_name(name): name for name in read_agent_names(home)}}


def find_recipient(owner: str, recipients: Mapping[str, str]) -> str:
    """The agent that gets the owner's reports, whose name must be normalized."""
    return recipients.get(owner, DEFAULT_RECIPIENT)


def _find_header_owner(place: Place, file: Path, checkout: Path) -> str | None:
    """The owner that a page's own header names, on main if the page is there."""
    if place.kind != PAGE:
        return None
    on_main = checkout / place.where
    return find_header_owner(_read_page(on_main if on_main.is_file() else file))


def _find_folder_owner(file: PurePosixPath, checkout: Path, home: Path) -> str:
    """The owner by the folders that hold the file, whose path starts at the top of the repo."""
    is_test = "tests" in file.parent.parts
    if file.is_relative_to(SHARED_CODE_FOLDER):
        return SHARED_CODE_TEST_OWNER if is_test else SHARED_CODE_OWNER
    folders = [folder for folder in file.parents if folder.is_relative_to(CODE_FOLDER)]
    pages = [page.relative_to(checkout).as_posix() for folder in folders for page in (checkout / folder).glob("*__AA.md")]
    if not pages and not is_test:
        return OWNER_OUTSIDE_SUBSYSTEMS
    owners = [
        normalize_agent_name(find_owner(str(folder / file.name), pages, lambda page: _read_page(checkout / page)) or "") for folder in folders
    ]  # the nearest first
    return _find_test_owner(owners, home) if is_test else owners[0]


def _find_test_owner(managers: list[str], home: Path) -> str:
    """The test manager of the lowest subsystem that has one. The managers themselves may not see tests."""
    agents = read_agent_names(home)
    test_managers = [f"{manager.removesuffix('_manager')}_test_manager" for manager in managers if manager.endswith("_manager")]
    return next((test_manager for test_manager in test_managers if test_manager in agents), DEFAULT_TEST_OWNER)


def _is_about_rules(place: Place, quote: str, checkout: Path) -> bool:
    rules = normalize_text(_read_rules(checkout / RULES_FILE))
    if not rules:
        return False
    return place.where == RULES_FILE or (len(quote.split()) >= MIN_WORDS_IN_RULES and normalize_text(quote) in rules)


def _read_rules(file: Path) -> str:
    """The text that the file gives to the name RULES, or "". The file is parsed and never run, because it belongs to another trial."""
    try:
        statements = ast.parse(file.read_text(encoding="utf-8")).body
    except (OSError, SyntaxError, ValueError):
        return ""
    for statement in statements:
        targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target] if isinstance(statement, ast.AnnAssign) else []
        if any(isinstance(target, ast.Name) and target.id == "RULES" for target in targets):
            value = getattr(statement, "value", None)
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                return value.value
    return ""


def _read_page(page: Path) -> str:
    return page.read_text(encoding="utf-8", errors="replace")


if __name__ == "__main__":
    print("reader_report: Run the package instead: uv run --project ~/NN python -m nn.pinfo.prose_review.reader_report", file=sys.stderr)
    sys.exit(2)
