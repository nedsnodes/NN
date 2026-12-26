"""Export a named agent's instructions doc to the file that its session gets as its system prompt.

named_agent_start calls export_named_agent_instructions just before each start, so an agent always starts with the
doc's current text. named_agent_create calls export_instructions for a doc whose ID it already has. The daily
instructions_export_drift_check compares its own exports, cleaned and joined by the same functions.

A doc with a line that starts "Shared instructions:" gets the text of named_agents__instructions put before its own.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_start_context import (
    NAMED_AGENT_START_CONTEXT_DOCS_ACCOUNT,
    NamedAgentStartContextError,
    read_named_agent_start_context_config,
    run_named_agent_start_context_nn_gdocs,
)

# What every named agent shares. An agent's own doc asks for it with a line that starts "Shared instructions:", which may hold a link to it.
SHARED_INSTRUCTIONS_DOC_TITLE = "named_agents__instructions"
SHARED_INSTRUCTIONS_LINE_PATTERN = re.compile(r"^[*_ \t-]*Shared instructions:.*\n?", re.MULTILINE)
INSTRUCTIONS_DOC_TITLE_TEMPLATE = "NN {name}__instructions"
# Marks a trial's instructions doc as throwaway. The handoff doc keeps its plain title, which park and the resume daemon look up.
TRIAL_DOC_TITLE_PREFIX = "NN Test — "
# For the folder listing and the exports together. nn_leader_open_job gives a whole start 75 s, and a slow git fetch and author check may use 60 of them.
INSTRUCTIONS_EXPORT_TIMEOUT_S = 10
# Google's Markdown export escapes punctuation in prose (\~/, \_\_, \[); an agent may copy those literally from its instructions.
# Code spans and fenced blocks are left as they are: their backslashes are meant.
GOOGLE_MARKDOWN_ESCAPE_PATTERN = re.compile(r"\\([!-/:-@\[-`{-~])")
MARKDOWN_CODE_SPAN_PATTERN = re.compile(r"(`+)(?:(?!\1).)+?\1")
MARKDOWN_FENCE_PATTERN = re.compile(r"^\s*(```|~~~)")

Runner = Callable[..., subprocess.CompletedProcess]


class InstructionsExportError(Exception):
    """The instructions doc couldn't be exported, so the file was left as it was; the message says why."""


def strip_google_markdown_escapes(text: str) -> str:
    """Remove Google's punctuation escapes from prose, keeping code spans and fenced code blocks exactly as exported."""
    lines = []
    in_fence = False
    for line in text.splitlines(keepends=True):
        if MARKDOWN_FENCE_PATTERN.match(line):
            in_fence = not in_fence
        if in_fence or MARKDOWN_FENCE_PATTERN.match(line):
            lines.append(line)
            continue
        pieces, end = [], 0
        for span in MARKDOWN_CODE_SPAN_PATTERN.finditer(line):
            pieces += [GOOGLE_MARKDOWN_ESCAPE_PATTERN.sub(r"\1", line[end : span.start()]), span.group(0)]
            end = span.end()
        lines.append("".join([*pieces, GOOGLE_MARKDOWN_ESCAPE_PATTERN.sub(r"\1", line[end:])]))
    return "".join(lines)


def lacks_shared_instructions(text: str) -> bool:
    """Whether text asks for the shared instructions and so doesn't hold them: add_shared_instructions takes that line out."""
    return SHARED_INSTRUCTIONS_LINE_PATTERN.search(text) is not None


def add_shared_instructions(own: str, read_shared_instructions: Callable[[], str]) -> str:
    """Put the shared instructions before an agent's own text if it has the line that asks for them; otherwise return it unchanged."""
    if not lacks_shared_instructions(own):
        return own
    return SHARED_INSTRUCTIONS_LINE_PATTERN.sub("", f"{read_shared_instructions().rstrip()}\n\n{own}")


def find_shared_instructions_doc_id(files: list[dict]) -> str:
    """The shared instructions doc's ID, from a listing of the NN folder."""
    ids = [file["id"] for file in files if file["name"] == SHARED_INSTRUCTIONS_DOC_TITLE]
    if len(ids) != 1:
        raise InstructionsExportError(f"found {len(ids)} docs titled {SHARED_INSTRUCTIONS_DOC_TITLE!r} in the NN folder; expected exactly one")
    return ids[0]


def read_instructions_doc(document_id: str, run_nn_gdocs: Callable[[list[str]], object]) -> str:
    """The doc's accepted text as Markdown, without Google's escapes."""
    with tempfile.TemporaryDirectory() as folder:
        exported = Path(folder) / "export.md"
        # The default export holds accepted text only; --drive-export would merge pending suggestions into the system prompt.
        run_nn_gdocs(["export", document_id, "-o", str(exported)])
        text = strip_google_markdown_escapes(exported.read_text(encoding="utf-8"))
    if not text.strip():
        raise InstructionsExportError(f"the export of instructions doc {document_id} is empty")
    return text


def export_instructions(document_id: str, target: Path, files: list[dict], run_nn_gdocs: Callable[[list[str]], dict]) -> bool:
    """Export the instructions doc, with the shared instructions if it asks for them, to target, replacing it atomically.

    files is a listing of the NN folder. Returns whether target's content changed. On any failure target stays as it was.
    """
    own = read_instructions_doc(document_id, run_nn_gdocs)
    content = add_shared_instructions(own, lambda: read_instructions_doc(find_shared_instructions_doc_id(files), run_nn_gdocs))
    if target.is_file() and target.read_text(encoding="utf-8") == content:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        written = Path(folder) / target.name
        written.write_text(content, encoding="utf-8")
        os.replace(written, target)
    return True


def export_named_agent_instructions(name: str, target: Path, nn_gdocs: Path, run: Runner) -> bool:
    """Find NAME's instructions doc in the NN folder and export it to target; return whether target changed. Raises InstructionsExportError if that fails."""
    deadline = time.monotonic() + INSTRUCTIONS_EXPORT_TIMEOUT_S

    def run_nn_gdocs(arguments: list[str]) -> dict:
        return run_named_agent_start_context_nn_gdocs(nn_gdocs, arguments, run, os.environ, timeout=max(0.1, deadline - time.monotonic()))

    title = INSTRUCTIONS_DOC_TITLE_TEMPLATE.format(name=name)
    try:
        folder_id = read_named_agent_start_context_config(target.parent)["folder_id"]
        files = run_nn_gdocs(["list-folder", folder_id]).get("files", [])
        titles = {title, TRIAL_DOC_TITLE_PREFIX + title, TRIAL_DOC_TITLE_PREFIX + title.removeprefix("NN ")}  # the last is the lifecycle suite's
        ids = [file["id"] for file in files if file["name"] in titles]
        if len(ids) != 1:
            raise InstructionsExportError(f"found {len(ids)} docs titled {title!r} in the NN folder; expected exactly one")
        return export_instructions(ids[0], target, files, run_nn_gdocs)
    except (NamedAgentStartContextError, OSError, UnicodeDecodeError, KeyError, TypeError) as error:
        raise InstructionsExportError(f"{type(error).__name__}: {error} (docs account {NAMED_AGENT_START_CONTEXT_DOCS_ACCOUNT})") from error


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
