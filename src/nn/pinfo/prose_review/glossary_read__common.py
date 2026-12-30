"""NN's glossaries as cold readers get them: live from their Google Docs, or from the file in this checkout if that read fails.

Its text is as if every pending suggestion were accepted, because agents follow each page with its suggestions in it (docs_system__AA, section 4).
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentContextPack, MiniAgentSetup, build_mini_agent_context_pack
from nn.common.nn_agents_config__common import NnAgentsConfigError, nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep import extract_header_text, normalize_agent_name
from nn.pinfo.glossaries.glossaries_list__common import GLOSSARIES_LIST, ListedGlossary, parse_glossaries_list
from nn.pinfo.prose_review.glossary_definition_check.glossary_rows import GlossaryRow, parse_glossary_rows, show_link_words
from nn.pinfo.prose_review.suggestions_accept__common import accept_suggestions

GLOSSARY_DOC_ID = "1tG8WskFXqxwjaNfmX0qbEeUDJixIcfXAnY7zp1RS-cA"
GLOSSARY_FILE = "src/nn/pinfo/glossaries/docs/NN_glossary.md"  # in the checkout; the setup files of the readers name it so
REPO_ROOT = Path(__file__).resolve().parents[4]
LIVE_READ_TIMEOUT_S = 5
MORE_GLOSSARY_IDS_KEY = "more_glossary_ids"  # in nn-agents.json; nn-gdocs reads it too
AGENT_NAME_VARIABLE = "NN_AGENT_NAME"  # named_agent_start sets it
_OWNER_FIELD = re.compile(r"\bOwner:\s*([A-Za-z][\w-]*)")

Runner = Callable[..., subprocess.CompletedProcess]


class GlossaryReadError(ValueError):
    """The list of glossaries or a glossary's file can't be used; the message says why."""


@dataclass(frozen=True)
class Glossary:
    text: str
    rows: list[GlossaryRow]
    listed: ListedGlossary

    @property
    def name(self) -> str:
        return self.listed.name


@dataclass(frozen=True)
class LiveRead:
    """What nn-gdocs gave for one doc: its title and its text, with every pending suggestion accepted, or the problem."""

    title: str | None = None
    text: str = ""
    problem: str | None = None
    text_with_markers: str = ""  # as nn-gdocs gave it, with the suggestion markers


def read_glossaries_list(repo: Path | None = None) -> list[ListedGlossary]:
    """repo: the checkout that has the list, by default this one."""
    file = (repo or REPO_ROOT) / GLOSSARIES_LIST
    try:
        return parse_glossaries_list(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise GlossaryReadError(f"can't use the list of glossaries, {file}: {error}. Tell glossaries_manager.") from error


def read_all_glossaries(
    tool_name: str, *, account: str, nn_gdocs: Path, home: Path, runner: Runner, warnings: list[str], repo: Path | None = None
) -> list[Glossary]:
    """Every glossary of the list in repo, NN_glossary first.

    Each that can't be read live comes from its file there. A line on stderr, which starts with tool_name, says so, and the same warning is added to
    warnings, for the tool's JSON.
    """
    first, *others = read_glossaries_list(repo)
    ids, problem = read_more_glossary_ids(home) if others else ([], None)
    with ThreadPoolExecutor(max_workers=len(ids) + 1) as pool:
        live, *live_others = pool.map(lambda doc_id: read_live_glossary_doc(doc_id, account, nn_gdocs, runner), [GLOSSARY_DOC_ID, *ids])
    return [
        _build_glossary(first, live, tool_name, warnings, repo),
        *(_build_glossary(other, find_live_read(other.name, live_others, problem), tool_name, warnings, repo) for other in others),
    ]


def read_more_glossary_ids(home: Path) -> tuple[list[str], str | None]:
    """(the doc IDs of all glossaries but NN_glossary, why there are none)."""
    path = nn_agents_config_path(home)
    try:
        ids = read_nn_agents_config(path).get(MORE_GLOSSARY_IDS_KEY)
    except NnAgentsConfigError as error:
        return [], str(error)
    if not isinstance(ids, list) or not ids or not all(isinstance(doc_id, str) for doc_id in ids):
        return [], f"{MORE_GLOSSARY_IDS_KEY} in {path} is missing or isn't a list of doc IDs"
    return ids, None


def find_live_read(name: str, reads: Sequence[LiveRead], problem: str | None) -> LiveRead:
    """The read of the doc with this title. If none has it, problem or the failed reads say why."""
    if found := next((read for read in reads if read.title == name), None):
        return found
    problems = [problem] if problem else [read.problem for read in reads if read.title is None and read.problem]
    return LiveRead(problem="; ".join(problems) or f"no doc in {MORE_GLOSSARY_IDS_KEY} of nn-agents.json has the title {name}")


def read_live_glossary_doc(doc_id: str, account: str, nn_gdocs: Path, runner: Runner, timeout_s: float = LIVE_READ_TIMEOUT_S) -> LiveRead:
    # Without --link_addresses, nn-gdocs now and then lists the whole NN folder first, for the links' titles, which takes 4 seconds.
    command = ["read", doc_id, "--link_addresses", "--pending_suggestions", "mark"]
    try:
        output = run_nn_gdocs(command, account=account, nn_gdocs=nn_gdocs, timeout_s=timeout_s, run=runner)
    except NnGdocsError as error:
        return LiveRead(problem=str(error))
    title, text = output.get("title"), output.get("text")
    title = title if isinstance(title, str) else None
    if not isinstance(text, str):
        return LiveRead(title, problem="nn-gdocs read gave no text")
    text_with_markers, text = text, show_link_words(accept_suggestions(text))
    if not parse_glossary_rows(text):
        return LiveRead(title, problem="no line of its text is a term's row, so look whether its tables have changed")
    return LiveRead(title, text, text_with_markers=text_with_markers)


def _build_glossary(listed: ListedGlossary, live: LiveRead, tool_name: str, warnings: list[str], repo: Path | None = None) -> Glossary:
    if live.problem is None:
        return Glossary(live.text, parse_glossary_rows(live.text), listed)
    file = (repo or REPO_ROOT) / listed.file
    warning = (
        f"can't read {listed.name} live from its Google Doc: {live.problem}. This run uses {file} instead, which can be some days older. "
        "Before you fix a finding about a term, look the term up in the Google Doc."
    )
    print(f"{tool_name}: {warning}", file=sys.stderr)
    warnings.append(warning)
    try:
        text = file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise GlossaryReadError(f"can't read {listed.name}, neither live nor from {file}: {error}. Restore the file from main, or try again later.") from error
    return Glossary(text, parse_glossary_rows(text), listed)


def list_meanings(glossaries: Sequence[Glossary]) -> dict[str, str]:
    """The meaning of each name, in lower case. If two glossaries have the name, the first one's counts."""
    return {name.lower(): row.meaning for glossary in reversed(glossaries) for row in glossary.rows for name in row.names}


def choose_reader_glossary(glossaries: Sequence[Glossary], owner: str | None) -> Glossary:
    """What a cold reader gets: NN_glossary and, in the same text, the glossary of the subsystem of the page's owner, if it has one."""
    first, *others = glossaries
    own = [glossary for glossary in others if owner and glossary.listed.belongs_to(normalize_agent_name(owner))]
    if not own:
        return first
    text = "\n\n".join([first.text.rstrip(), *(f"# {glossary.name}\n\n{glossary.text.strip()}" for glossary in own)]) + "\n"
    return Glossary(text, [row for glossary in (first, *own) for row in glossary.rows], first.listed)


def warn_of_unknown_owner(tool_name: str, problem: str, warnings: list[str]) -> None:
    """Say on stderr and in warnings that Drive didn't give a doc's owner, so that the readers lack the glossary of the owner's subsystem."""
    warning = (
        f"nn-gdocs couldn't read who owns this doc: {problem}. So the readers got NN_glossary, but not the glossary of the owner's subsystem. "
        "Before you fix a finding that a term is undefined, look the term up with uv run --project ~/NN python -m nn.pinfo.glossaries.glossary_term_find TERM."
    )
    print(f"{tool_name}: {warning}", file=sys.stderr)
    warnings.append(warning)


def find_text_owner(text: str, environment: Mapping[str, str]) -> str | None:
    """The owner of a text that comes from a file: the one that its header names, or else the named agent whose session runs the command."""
    match = _OWNER_FIELD.search(extract_header_text(text))
    return match[1] if match else environment.get(AGENT_NAME_VARIABLE) or None


def build_glossary_pack(setup: MiniAgentSetup, glossary: Glossary) -> MiniAgentContextPack:
    """The context pack of a setup whose only file is GLOSSARY_FILE, with this glossary in the file's place."""
    with tempfile.TemporaryDirectory(prefix="nn_glossary_") as folder:
        file = Path(folder, GLOSSARY_FILE)
        file.parent.mkdir(parents=True)
        file.write_text(glossary.text, encoding="utf-8")
        return build_mini_agent_context_pack(setup, Path(folder))


if __name__ == "__main__":
    sys.stderr.write("glossary_read__common is a module for other programs; it has no command.\n")
    sys.exit(2)
