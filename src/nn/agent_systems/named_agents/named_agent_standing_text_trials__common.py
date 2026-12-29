"""Which paragraphs of a running trial a session gets in its standing text: that of the trial of reader reports, and that of the advisor trial.

A start, a reopening and the hook that runs after a compaction all ask here, so they agree. When a trial ends, delete its part; when
both have ended, delete this module.

It is a helper of named_agent_start and named_agent_standing_text_hook, not a command.
"""

from __future__ import annotations

import sys

from nn.agent_systems.named_agents.named_agent_advisor_trial import gets_advisor_trial_line
from nn.agent_systems.named_agents.named_agent_standing_text import DURABLE_HEADING, find_instructions_part
from nn.agent_systems.named_agents.named_agent_start_inputs import NamedAgentStartPaths
from nn.pinfo.prose_review.reader_report.reader_report__common import asks_at_park

READER_REPORT_AT_PARK = "reader_report_at_park__prompt.md"
ADVISOR_TRIAL_LINE = "advisor_trial_line__prompt.md"


def find_trial_texts(name: str, session_id: str, paths: NamedAgentStartPaths) -> list[str]:
    """The names of the files in shared_texts whose paragraphs this session gets, in order. Raises OSError or UnicodeDecodeError if it can't read NAME's file."""
    texts = []
    if asks_for_reader_reports(name, session_id, paths):
        texts.append(READER_REPORT_AT_PARK)
    if gets_advisor_trial_line(name, session_id, paths.nn_agents_config, paths.instructions(name)):
        texts.append(ADVISOR_TRIAL_LINE)
    return texts


def asks_for_reader_reports(name: str, session_id: str, paths: NamedAgentStartPaths) -> bool:
    if not asks_at_park(session_id, paths.reader_report_settings):
        return False
    # Without this part, the instructions file is the whole standing text, so no session of NAME ever gets the paragraph.
    return find_instructions_part(paths.instructions(name).read_text(encoding="utf-8"), DURABLE_HEADING) is not None


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
