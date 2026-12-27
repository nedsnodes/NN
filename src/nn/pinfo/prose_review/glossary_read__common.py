"""NN_glossary as cold readers get it: live from its Google Doc, or from the file in this checkout if that read fails.

Its pending suggestions don't count until they are accepted. glossary_definition_check does the opposite: it tests the suggested wordings too.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentContextPack, MiniAgentSetup, build_mini_agent_context_pack
from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.pinfo.prose_review.glossary_definition_check.glossary_rows import GlossaryRow, parse_glossary_rows, show_link_words
from nn.tools.gdocs_tools.remove_suggestion_markers import remove_suggestion_markers

GLOSSARY_DOC_ID = "1tG8WskFXqxwjaNfmX0qbEeUDJixIcfXAnY7zp1RS-cA"
GLOSSARY_FILE = "src/nn/pinfo/glossaries/docs/NN_glossary.md"  # in the checkout; the setup files of the readers name it so
REPO_ROOT = Path(__file__).resolve().parents[4]
LIVE_READ_TIMEOUT_S = 5

Runner = Callable[..., subprocess.CompletedProcess]


class GlossaryReadError(ValueError):
    """The text isn't NN_glossary, or its file can't be read; the message says why."""


@dataclass(frozen=True)
class Glossary:
    text: str
    rows: list[GlossaryRow]

    def list_meanings(self) -> dict[str, str]:
        """The meaning of each name, in lower case."""
        return {name.lower(): row.meaning for row in self.rows for name in row.names}


def read_glossary(tool_name: str, *, account: str, nn_gdocs: Path, runner: Runner, warnings: list[str]) -> Glossary:
    """If the live read fails, a line on stderr, which starts with tool_name, says so, and the same warning is added to warnings, for the tool's JSON."""
    try:
        return _read_live_glossary(account, nn_gdocs, runner)
    except (NnGdocsError, GlossaryReadError) as error:
        file = REPO_ROOT / GLOSSARY_FILE
        warning = (
            f"can't read NN_glossary live from its Google Doc: {error}. This run uses {file} instead, which can be some days older. "
            "Before you fix a finding about a term, look the term up in the Google Doc."
        )
        print(f"{tool_name}: {warning}", file=sys.stderr)
        warnings.append(warning)
    try:
        text = file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise GlossaryReadError(f"can't read NN_glossary, neither live nor from {file}: {error}. Restore the file from main, or try again later.") from error
    return Glossary(text, parse_glossary_rows(text))


def _read_live_glossary(account: str, nn_gdocs: Path, runner: Runner) -> Glossary:
    # Without --link_addresses, nn-gdocs now and then lists the whole NN folder first, for the links' titles, which takes 4 seconds.
    command = ["read", GLOSSARY_DOC_ID, "--link_addresses"]
    text = run_nn_gdocs(command, account=account, nn_gdocs=nn_gdocs, timeout_s=LIVE_READ_TIMEOUT_S, run=runner).get("text")
    if not isinstance(text, str):
        raise GlossaryReadError("nn-gdocs read gave no text")
    lines = show_link_words(remove_suggestion_markers(text)).split("\n")  # not splitlines(), which would also split a cell at a line break in it
    text = "\n".join(line for line in lines if not line.startswith("|  |"))  # a row that is only suggested has lost its names
    rows = parse_glossary_rows(text)
    if not rows:
        raise GlossaryReadError("no line of its text is a term's row, so look whether its tables have changed")
    return Glossary(text, rows)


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
