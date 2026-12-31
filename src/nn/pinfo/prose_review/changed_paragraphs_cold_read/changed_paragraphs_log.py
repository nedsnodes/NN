"""What a changed_paragraphs_cold_read writes down: its line in the log of review results, and a file with all that it gave out."""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentSetup
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.review_results_log__common import ReviewTarget
from nn.pinfo.prose_review.changed_paragraphs_cold_read.paragraph_findings_join import NAME_READER, SOURCE_CHECKER, PlacedFinding
from nn.pinfo.prose_review.changed_paragraphs_cold_read.paragraph_findings_place import find_message
from nn.pinfo.prose_review.changed_paragraphs_cold_read.paragraph_readers_run import ReaderResult
from nn.pinfo.prose_review.changed_paragraphs_cold_read.text_change_find import Change
from nn.pinfo.prose_review.review_results.cold_read_run_line__common import add_up_reader, build_finding, compare_form, write_run_line

LOG_FOLDER = Path(".local/state/NN_logs/pinfo/prose_review/changed_paragraphs_cold_read")  # in the home folder


def log_review(
    listed: Sequence[PlacedFinding],
    placed: Sequence[PlacedFinding],
    source_findings: Sequence[dict[str, Any]],
    results: dict[str, tuple[MiniAgentSetup, list[Path], list[ReaderResult]]],
    sections: Sequence[int],
    change: Change,
    target: ReviewTarget,
    *,
    home: Path,
    other_cost_usd: float,
) -> str | None:
    """Write the run line and return its run_id.

    listed: the findings as they are given out. placed: all of them, before any were joined.
    source_findings: those of the source checker. results: of each reader that ran, by its name.
    sections: in a file of messages, the number of the message that each place_reader, and the general_prompt_reader beside it, got.
    """
    text_form = compare_form("\n".join(line.text for line in change.lines))

    def others_found_nothing(reader: str, section: int | None) -> bool:
        names = {name for name in results if name not in (reader, NAME_READER, SOURCE_CHECKER)}  # no finding of these two is ever joined
        others_found = any(other.reader in names and section in (None, find_message(other, change)) for other in placed)
        others = [result for name in names for result in _in_section(results[name][2], sections, section)]
        return not others_found and all(result.findings is not None for result in others)

    def is_judged(finding: PlacedFinding) -> bool:
        return finding.is_judged or others_found_nothing(finding.reader, find_message(finding, change))

    lines = [
        replace(build_finding(number, item.finding, item.found_by, text_form, repeats_judged=is_judged(item)), severity=item.severity)
        for number, item in enumerate(listed, 1)
    ]
    for number, finding in enumerate(source_findings, len(lines) + 1):
        line = build_finding(number, {"anchor": finding["claim"]}, [SOURCE_CHECKER], text_form, repeats_judged=others_found_nothing(SOURCE_CHECKER, None))
        lines.append(replace(line, severity=finding["kind"]))
    readers = [
        add_up_reader(
            name,
            setup,
            files,
            [call for result in given for call in result.calls],
            answered=all(result.findings is not None for result in given),
            is_dropped=any(result.is_dropped for result in given),
        )
        for name, (setup, files, given) in results.items()
    ]
    return write_run_line("changed_paragraphs", target, readers, lines, home=home, other_cost_usd=other_cost_usd)


def _in_section(given: Sequence[ReaderResult], sections: Sequence[int], section: int | None) -> Sequence[ReaderResult]:
    """Those of a reader's results that are about the message, or all if the page is no file of messages, or the reader read all messages."""
    if section is None or len(given) != len(sections):
        return given
    return [result for result, number in zip(given, sections, strict=True) if number == section]


def write_log(output: dict[str, Any], place_texts: list[str], home: Path) -> str | None:
    """Return a warning if the log can't be written."""
    now = datetime.now(UTC)
    log = {"time_utc": now.isoformat(timespec="seconds"), **output, "place_texts": place_texts}
    try:
        write_file_atomically(home / LOG_FOLDER / f"{now:%Y-%m-%dT%H%M%S.%fZ}.json", json.dumps(log, indent=1, ensure_ascii=False) + "\n", 0o600)
    except OSError as error:
        return f"the log of this run couldn't be written: {error}. The result is complete, so there is nothing to do."
    return None


if __name__ == "__main__":
    print("changed_paragraphs_log: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read", file=sys.stderr)
    sys.exit(2)
