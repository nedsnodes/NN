"""The start docs: the pages of NN that a named agent gets with the first prompt of a new session.

agent_start_files.json says which kind of agent gets which docs, and which sections of them. glossaries_list.json adds the glossary of the agent's subsystem.
In place of a doc, the list can name the text on the agent's own team, which is made from agents_roster (named_agent_own_team.py).
start_docs_agents in nn-agents.json says which agents get any.
Each start of a new session writes a copy of each doc to the agent's state folder, and the first prompt names each copy as @PATH, so that Claude Code
attaches the whole file. The list and the docs come from origin/main, so that a branch in the agent's worktree doesn't change what it reads.

It is a helper of named_agent_start, not a command.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_instructions_export import MARKDOWN_FENCE_PATTERN
from nn.agent_systems.named_agents.named_agent_own_team import AGENTS_ROSTER, build_own_team_text
from nn.agent_systems.named_agents.named_agent_standing_text import MARKDOWN_HEADING_PATTERN, find_agent_kind
from nn.agent_systems.named_agents.named_agent_start_context import Runner, run_named_agent_start_context_command
from nn.agent_systems.named_agents.named_agent_start_inputs import read_is_agent_in_config_list
from nn.common.atomic_file_write__common import write_file_atomically
from nn.pinfo.glossaries.glossaries_list__common import GLOSSARIES_LIST, parse_glossaries_list

START_DOCS_AGENTS_KEY = "start_docs_agents"
START_FILES_LIST = "src/nn/agent_systems/agent_instructions/agent_start_files.json"
START_DOCS_COMMIT = "origin/main"
OWN_TEAM_ENTRY = {"generated": "own_team"}
OWN_TEAM_FILE_NAME = "own_team.md"
NN_GLOSSARY_FILE_NAME = "NN_glossary.md"
ALL_GLOSSARIES_AGENTS = ("nn-leader", "pinfo_manager", "glossaries_manager")
# Claude Code attaches no file of more than about 25,000 tokens, and says so only in a short note.
START_DOC_PART_MAX_BYTES = 50_000

# A code span, an escaped character or a link, whichever comes first: a bracket in the first two begins no link.
_INLINE_PATTERN = re.compile(
    r"(?P<code>(?P<ticks>`+)(?:(?!(?P=ticks)).)+?(?P=ticks))"
    r"|(?P<escape>\\.)"
    r"|\[(?P<text>(?:`[^`]*`|\\.|[^\[\]\\`])*)\]\((?P<address>[^()\s]*)(?:\s+\"[^\"]*\")?\)"
)
_REPOSITORY_MARKDOWN_ADDRESS_PATTERN = re.compile(r"[^:#]+\.md(?:#.*)?")
_HEADING_NUMBER_PATTERN = re.compile(r"\d+\.\s+")


@dataclass(frozen=True)
class StartDoc:
    """One doc of the list, by its path from the top of the repository; sections None means the whole doc."""

    file: str
    sections: tuple[str, ...] | None
    is_own_team: bool = False  # not the doc itself, but the text on the agent's own team, made from it


@dataclass(frozen=True)
class _DocSection:
    """What stands from one heading of level 2 or 1 to the next."""

    title: str  # as it stands in the doc, with its number
    level: int
    text: str

    @property
    def name(self) -> str:
        """What the list calls it."""
        return _HEADING_NUMBER_PATTERN.sub("", self.title, count=1)


def read_gets_start_docs(name: str, config: Path) -> tuple[bool, str]:
    """(whether NAME gets the start docs, a warning if nobody does because the config is wrong)."""
    return read_is_agent_in_config_list(name, config, START_DOCS_AGENTS_KEY, "nobody gets the start docs")


def build_start_docs_section(name: str, worktree: Path, folder: Path, run: Runner, environment: Mapping[str, str]) -> str:
    """Write the copies of NAME's start docs to folder, in place of those of an earlier start, and return the part of the first prompt that names them.

    It never raises: what is missing, and why, stands in that part.
    """

    def read(file: str) -> str:
        return run_named_agent_start_context_command(["git", "-C", str(worktree), "show", f"{START_DOCS_COMMIT}:{file}"], run, environment)

    heading = "## Pages of NN to know from the start\n"
    kind = find_agent_kind(name)
    shutil.rmtree(folder, ignore_errors=True)  # if it stays, writing the copies fails and says why
    try:
        docs, unknown_entries = parse_start_files_list(read(START_FILES_LIST), kind)
    except Exception as error:  # noqa: BLE001 - the agent must start all the same
        return f"{heading}They are missing, because {START_FILES_LIST} couldn't be used: {_describe(error)}. Report this to agent_systems_manager."
    copies: list[Path] = []
    problems = [
        f"- An entry of {START_FILES_LIST} for the kind {kind} was skipped, because it is neither a doc nor the text on your team: "
        f"{json.dumps(entry, ensure_ascii=False)}. Report this to agent_systems_manager."
        for entry in unknown_entries
    ]
    try:
        docs = add_subsystem_glossaries(docs, name, read(GLOSSARIES_LIST))
    except Exception as error:  # noqa: BLE001 - as above
        problems.append(
            f"- The glossaries of single subsystems are missing, because {GLOSSARIES_LIST} couldn't be used: {_describe(error)}. Report this to glossaries_manager."
        )
    for number, doc in enumerate(docs, start=1):
        if doc.is_own_team:
            try:
                text = build_own_team_text(name, shorten_links_and_escapes(read(doc.file)))
                copies += write_start_doc_copy(folder, number, Path(OWN_TEAM_FILE_NAME), text)
            except Exception as error:  # noqa: BLE001 - as above
                problems.append(f"- The text on your team is missing: {_describe(error)}. Read the roster in the repository, at {doc.file}.")
            continue
        try:
            text, missing_sections = build_start_doc_copy(read(doc.file), doc)
            copies += write_start_doc_copy(folder, number, Path(doc.file), text)
        except Exception as error:  # noqa: BLE001 - as above
            problems.append(f"- {doc.file} is missing: {_describe(error)}. Read it in the repository, at that path.")
            continue
        if missing_sections:
            problems.append(
                f"- {doc.file} has no section {', '.join(json.dumps(section, ensure_ascii=False) for section in missing_sections)}, which {START_FILES_LIST} "
                f"lists for the kind {kind}. Read the whole doc in the repository, at that path, and report the wrong entry to agent_systems_manager."
            )
    pieces = []
    if copies:
        files = "\n".join(f"@{copy.absolute()}" for copy in copies)
        pieces.append(
            f"The files named here are attached to this prompt. If the text of one isn't there, read that file, whole, before you start work.\n{files}"
        )
    if problems:
        pieces.append("What is missing:\n" + "\n".join(problems))
    return heading + "\n\n".join(pieces) if pieces else ""


def _describe(error: Exception) -> str:
    return " ".join(f"{type(error).__name__}: {error}".split())


def parse_start_files_list(text: str, kind: str) -> tuple[list[StartDoc], list[object]]:
    """(the docs that the list gives to kind, the entries that this program doesn't know). Raises ValueError if the list is unusable or has nothing for kind."""
    listed = json.loads(text)
    kinds = listed.get("kinds") if isinstance(listed, dict) else None
    entries = kinds.get(kind) if isinstance(kinds, dict) else None
    if not isinstance(entries, list):
        raise ValueError(f'its "kinds" has no list for the kind {kind}')  # noqa: TRY004 - a wrong file, not a wrong argument
    docs = []
    unknown_entries = []
    for entry in entries:
        if entry == OWN_TEAM_ENTRY:
            docs.append(StartDoc(AGENTS_ROSTER, None, is_own_team=True))
            continue
        file = entry.get("file") if isinstance(entry, dict) else None
        sections = entry.get("sections") if isinstance(entry, dict) else None
        has_usable_sections = sections is None or (isinstance(sections, list) and all(isinstance(section, str) for section in sections))
        if isinstance(file, str) and has_usable_sections and "generated" not in entry:
            docs.append(StartDoc(file, None if sections is None else tuple(sections)))
        else:
            unknown_entries.append(entry)
    return docs, unknown_entries


def add_subsystem_glossaries(docs: list[StartDoc], name: str, glossaries_list: str) -> list[StartDoc]:
    """docs with the glossaries of NAME's subsystem right after NN_glossary, or last without it. Raises ValueError if the list is unusable."""
    listed = parse_glossaries_list(glossaries_list)
    wanted = [glossary for glossary in listed if (glossary.agent_name_starts if name in ALL_GLOSSARIES_AGENTS else glossary.belongs_to(name))]
    place = next((number for number, doc in enumerate(docs, start=1) if Path(doc.file).name == NN_GLOSSARY_FILE_NAME), len(docs))
    return [*docs[:place], *(StartDoc(glossary.file, None) for glossary in wanted), *docs[place:]]


def build_start_doc_copy(text: str, doc: StartDoc) -> tuple[str, list[str]]:
    """(the copy's text, the listed sections that the doc doesn't have)."""
    if doc.sections is None:
        return shorten_links_and_escapes(text), []
    top, sections = split_into_sections(text)
    names = {section.name for section in sections if section.level == 2}
    is_loaded = [section.level == 2 and section.name in doc.sections for section in sections]
    copy = shorten_links_and_escapes(top + "".join(section.text for section, loaded in zip(sections, is_loaded, strict=True) if loaded))
    left_out = [f'"{section.title}"' for section, loaded in zip(sections, is_loaded, strict=True) if not loaded]
    if left_out:
        copy = f"{copy.rstrip()}\n\n(Sections left out here: {', '.join(left_out)}. They are in {doc.file}.)\n"
    return copy, [section for section in doc.sections if section not in names]


def split_into_sections(text: str) -> tuple[str, list[_DocSection]]:
    """(what stands above the first heading of level 2, the sections from there on)."""
    top: list[str] = []
    found: list[tuple[str, int, list[str]]] = []
    in_fence = False
    for line in text.splitlines(keepends=True):
        in_fence ^= bool(MARKDOWN_FENCE_PATTERN.match(line))
        heading = None if in_fence else MARKDOWN_HEADING_PATTERN.fullmatch(line)
        level = len(heading.group(1)) if heading else 0
        if heading and (level == 2 or (level == 1 and found)):
            found.append((read_heading_text(heading.group(2)), level, []))
        (found[-1][2] if found else top).append(line)
    return "".join(top), [_DocSection(title, level, "".join(lines)) for title, level, lines in found]


def read_heading_text(heading: str) -> str:
    """A heading's text with each link as its plain text, and without backslashes and the asterisks around a bold heading."""
    return _INLINE_PATTERN.sub(lambda match: match.group(0) if match["text"] is None else match["text"], heading).replace("\\", "").strip("* ")


def shorten_links_and_escapes(text: str) -> str:
    r"""text in which, outside code, a link to a .md file of the repository is only its text, and \_ is _."""

    def shorten(match: re.Match[str]) -> str:
        if match["code"]:
            return match["code"]
        if match["escape"]:
            return "_" if match["escape"] == r"\_" else match["escape"]
        link_text = _INLINE_PATTERN.sub(shorten, match["text"])
        if _REPOSITORY_MARKDOWN_ADDRESS_PATTERN.fullmatch(match["address"]):
            return link_text
        return f"[{link_text}]{match.group(0)[len(match['text']) + 2 :]}"

    lines = []
    in_fence = False
    for line in text.splitlines(keepends=True):
        is_fence = bool(MARKDOWN_FENCE_PATTERN.match(line))
        in_fence ^= is_fence
        lines.append(line if in_fence or is_fence else _INLINE_PATTERN.sub(shorten, line))
    return "".join(lines)


def write_start_doc_copy(folder: Path, number: int, doc_file: Path, text: str) -> list[Path]:
    """Write text to folder, in parts if it is too long to be attached whole, and return the files in order."""
    parts = split_at_line_ends(text, START_DOC_PART_MAX_BYTES)
    files = []
    for part_number, part in enumerate(parts, start=1):
        part_mark = f"__part_{part_number}_of_{len(parts)}" if len(parts) > 1 else ""
        file = folder / f"{number:02d}_{doc_file.stem}{part_mark}{doc_file.suffix}"
        write_file_atomically(file, part, 0o600)
        files.append(file)
    return files


def split_at_line_ends(text: str, max_bytes: int) -> list[str]:
    """text in parts of at most max_bytes UTF-8 bytes; only a single line that is longer makes a longer part."""
    parts = [""]
    size = 0
    for line in text.splitlines(keepends=True):
        line_size = len(line.encode("utf-8"))
        if parts[-1] and size + line_size > max_bytes:
            parts.append("")
            size = 0
        parts[-1] += line
        size += line_size
    return parts


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
