"""Export a named agent's instructions doc to the file that its session gets as its system prompt.

named_agent_start calls export_named_agent_instructions just before each start, so an agent always starts with the
doc's current text, with its pending suggestions applied. named_agent_create calls export_instructions for a doc whose ID it already has. The daily
instructions_export_drift_check makes its own exports to compare on the Mac, with build_instructions_export_arguments and strip_google_markdown_escapes.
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
    run_named_agent_start_context_nn_gdocs,
)
from nn.common.nn_agents_config__common import NN_AGENTS_CONFIG_FILE_NAME, read_nn_agents_config
from nn.common.nn_gdocs_run__common import NnGdocsError

INSTRUCTIONS_DOC_TITLE_TEMPLATE = "{name}__instructions"
# Marks a trial's instructions doc as throwaway.
TRIAL_DOC_TITLE_PREFIX = "trial_"
# For the folder listing and the export together. nn_leader_start_on_message gives a whole start 75 s, and a slow git fetch and author check may use 60 of them.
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


def find_instructions_doc_ids(files: list[dict], name: str, *, trial: bool | None = None) -> list[str]:
    """The ID of each doc in files (nn-gdocs list-folder) with the title of NAME's instructions doc: a trial agent's, a real agent's, or either (None)."""
    title = INSTRUCTIONS_DOC_TITLE_TEMPLATE.format(name=name)
    titles = set()
    if trial is not True:
        titles.add(title)
    if trial is not False:
        titles.add(TRIAL_DOC_TITLE_PREFIX + title)
    return [file["id"] for file in files if file.get("name") in titles]


def build_instructions_export_arguments(document_id: str, exported: Path) -> list[str]:
    """nn-gdocs' arguments to export an instructions doc as its agent gets it: with the pending suggestions applied."""
    return ["export", document_id, "--pending-suggestions", "apply", "-o", str(exported)]


def export_instructions(document_id: str, target: Path, run_nn_gdocs: Callable[[list[str]], dict]) -> bool:
    """Export the instructions doc to target, replacing it atomically; return whether its content changed."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        exported = Path(folder) / target.name
        run_nn_gdocs(build_instructions_export_arguments(document_id, exported))
        content = strip_google_markdown_escapes(exported.read_text(encoding="utf-8"))
        if not content.strip():
            raise InstructionsExportError(f"the export of instructions doc {document_id} is empty; {target} was left as it was")
        if target.is_file() and target.read_text(encoding="utf-8") == content:
            return False
        exported.write_text(content, encoding="utf-8")
        os.replace(exported, target)
    return True


def export_named_agent_instructions(name: str, target: Path, nn_gdocs: Path, run: Runner) -> bool:
    """Find NAME's instructions doc in the NN folder and export it to target; return whether target changed. Raises InstructionsExportError if that fails."""
    deadline = time.monotonic() + INSTRUCTIONS_EXPORT_TIMEOUT_S
    environment = {**os.environ, "NN_AGENT_NAME": name}  # so that the log of program runs says for whom nn-gdocs ran

    def run_nn_gdocs(arguments: list[str]) -> dict:
        return run_named_agent_start_context_nn_gdocs(nn_gdocs, arguments, run, environment, timeout=max(0.1, deadline - time.monotonic()))

    title = INSTRUCTIONS_DOC_TITLE_TEMPLATE.format(name=name)
    try:
        config_path = target.parent / NN_AGENTS_CONFIG_FILE_NAME
        folder_id = read_nn_agents_config(config_path).get("folder_id")
        if not isinstance(folder_id, str) or not folder_id:
            raise InstructionsExportError(f"{config_path} has no usable folder_id")
        files = run_nn_gdocs(["list-folder", folder_id]).get("files", [])
        ids = find_instructions_doc_ids(files, name)
        if len(ids) != 1:
            raise InstructionsExportError(f"found {len(ids)} docs titled {title!r} in the NN folder; expected exactly one")
        return export_instructions(ids[0], target, run_nn_gdocs)
    except (NnGdocsError, OSError, ValueError, AttributeError, KeyError, TypeError) as error:
        raise InstructionsExportError(f"{type(error).__name__}: {error} (docs account {NAMED_AGENT_START_CONTEXT_DOCS_ACCOUNT})") from error


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
