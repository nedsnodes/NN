"""Soon after each stretch of talk between the user and an agent, tell the owners of NN's pages what no page holds and where a page is wrong.

pinfo__contract, section 2, has the promises, and user_dialog_idea_check__HLD the reasons.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.file_lock__common import hold_lock
from nn.common.json_file__common import write_state_file
from nn.common.nn_gdocs_run__common import Runner
from nn.pinfo.page_owners__common import RecipientFinder
from nn.pinfo.program_settings__common import ProgramSettings, read_program_settings
from nn.pinfo.session_end_page_corrections.corrections__common import LEADER, CorrectionsLog, Now, SettingsError
from nn.pinfo.session_end_page_corrections.propose import add_prices_of_day, count_price
from nn.pinfo.user_dialog_idea_check.dialog_ideas__common import COMMAND, LOG_FOLDER, TOOL_NAME, refuse_direct_run
from nn.pinfo.user_dialog_idea_check.idea_reader import ReaderAnswer, ask_idea_reader
from nn.pinfo.user_dialog_idea_check.owner_messages import group_by_recipient, list_due_reports, may_tell_of_tests, send_reports
from nn.pinfo.user_dialog_idea_check.user_talk import Stretch, find_ready_stretches

EXIT_CODES = {"checked": 0, "nothing_to_check": 0, "switched_off": 0, "busy": 1, "over_daily_limit": 1}
CACHE_FILE = Path(".cache/user_dialog_idea_check/transcripts_without_talk.json")  # in the home folder; without it, each transcript is read again
KNOWN_FOR = timedelta(hours=48)  # an owner can get a message a day late
CLAUDE_FAILURES_THAT_END_A_RUN = 2  # in a row, as at a usage limit


@dataclass
class IdeaCheck:
    """One run. What it has done so far stands in its fields, so that a run that stops partway can still say it."""

    home: Path
    run: Runner
    settings: ProgramSettings
    log: CorrectionsLog
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sent: list[str] = field(default_factory=list)
    stretches: int = 0
    cost_usd: float = 0.0
    is_over_limit: bool = False
    changed: bool = False
    claude_failures: int = 0  # in a row

    def go(self) -> None:
        ready = self.find_ready(writes=True)
        for agent, stretches in ready.items():
            for stretch in stretches:
                self.is_over_limit = self._has_reached_limit()
                if self.is_over_limit or not self._read(agent, stretch) or self.claude_failures >= CLAUDE_FAILURES_THAT_END_A_RUN:
                    break
            if self.is_over_limit or self.claude_failures >= CLAUDE_FAILURES_THAT_END_A_RUN:
                break
        self._send_due_reports()

    def plan(self) -> dict[str, Any]:
        """The output of a dry run."""
        ready = self.find_ready(writes=False)
        new_agents = self._list_new_agents()
        due = list_due_reports(self.log.read(), self.log.now())
        self.is_over_limit = bool(ready) and self._has_reached_limit()
        self.changed = bool(ready) and not self.is_over_limit or bool(new_agents or due)
        output = self.build_output()
        if output["output_state"] == "nothing_to_check" and (ready or due):
            output["output_state"] = "checked"
        return {name: output[name] for name in ("output_state", "changed", "reasons")} | {
            "dry_run": True,
            "ready": {agent: len(stretches) for agent, stretches in ready.items()},
            "due_reports": [{"kind": report["kind"], "page": report["page"]} for report in due],
            "new_agents": new_agents,
        }

    def _has_reached_limit(self) -> bool:
        return add_prices_of_day(self.log.read(), self.log.now()) >= self.settings.max_usd_a_day

    def _list_new_agents(self) -> list[str]:
        known = {line["agent"] for line in self.log.read() if line.get("taken_until")}
        return [agent for agent in self._list_agents() if agent not in known]

    def _list_agents(self) -> list[str]:
        return [LEADER, *sorted(self.settings.agents - {LEADER})]

    def find_ready(self, *, writes: bool) -> dict[str, list[Stretch]]:
        """By agent, nn-leader first, the stretches that can be read now. With writes, it also logs the agents that are new."""
        cursors = {line["agent"]: datetime.fromisoformat(line["taken_until"]) for line in self.log.read() if line.get("taken_until")}
        if writes:
            for agent in self._list_new_agents():
                self._add_line("first_seen", agent=agent, taken_until=self.log.now().isoformat())
        ready = {}
        cache = self.home / CACHE_FILE
        without_talk = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
        for agent in self._list_agents():
            if agent not in cursors:
                continue
            try:
                stretches = find_ready_stretches(self.home, agent, cursors[agent], self.log.now(), without_talk)
            except OSError as error:
                self.reasons.append(f"a transcript of {agent} couldn't be read, so its talk waits for the next run: {error}")
                continue
            if stretches:
                ready[agent] = stretches
        if writes:
            write_state_file(cache, without_talk)
        return ready

    def _read(self, agent: str, stretch: Stretch) -> bool:
        """Whether the run may go on with the agent's next stretch."""
        answer = ask_idea_reader(agent, stretch, self._list_found(agent), self.home, self.run)
        self.cost_usd += count_price(answer.cost_usd)
        self.claude_failures = self.claude_failures + 1 if answer.claude_failed else 0
        times = {"from": stretch.turns[0].time.isoformat(), "taken_until": stretch.turns[-1].time.isoformat()}
        if answer.problem:
            return self._log_failure(agent, answer, times)
        items = answer.items
        reports = [("idea", item) for item in items["ideas"]]
        reports += [("contradiction", item) for item in items["contradictions"] if item["who_is_wrong"] == "page"]
        self._add_line(
            "stretch",
            agent=agent,
            session_id=stretch.session_id,
            **times,
            cost_usd=answer.cost_usd,
            seconds=answer.seconds,
            unusable=answer.unusable,
            agent_mistakes=items["agent_mistakes"],
            agent_wrong=[item for item in items["contradictions"] if item["who_is_wrong"] == "agent"],
            reports=[{**item, "id": uuid.uuid4().hex, "kind": kind} for kind, item in reports],
        )
        self.stretches += 1
        return True

    def _list_found(self, agent: str) -> list[str]:
        """For an agent of the code side, without what may tell of tests: the reader could pass it on in a report to that side."""
        sees_tests = may_tell_of_tests(agent, "")
        since = self.log.now() - KNOWN_FOR
        lines = [line for line in self.log.read() if line["kind"] == "stretch" and datetime.fromisoformat(line["at"]) >= since]
        return [
            item["idea"] if "idea" in item else item["talk"]
            for line in lines
            for item in [*line["reports"], *line["agent_wrong"]]
            if sees_tests or not may_tell_of_tests(line["agent"], item["page"])
        ]

    def _log_failure(self, agent: str, answer: ReaderAnswer, times: dict[str, str]) -> bool:
        is_skipped = self._is_last_try(agent, answer)
        self._add_line(
            "read_failed",
            agent=agent,
            **(times if is_skipped else {"from": times["from"]}),
            cost_usd=answer.cost_usd,
            claude_failed=answer.claude_failed,
            problem=answer.problem,
            skipped=is_skipped,
        )
        what = f"the reader of the talk with {agent} from {times['from']} on failed"
        if is_skipped:
            self.reasons.append(f"{what} again, so this stretch is skipped: {answer.problem}")
        elif answer.claude_failed:
            self.reasons.append(f"{what}, because claude did; the next run tries it again: {answer.problem}")
        else:
            self.warnings.append(f"{what}, and the next run tries it once more: {answer.problem}")
        return is_skipped

    def _is_last_try(self, agent: str, answer: ReaderAnswer) -> bool:
        """Whether the fault seems to lie in the stretch. Its earlier failures of the same kind are the agent's lines since its cursor last moved."""
        lines = self.log.read()
        moved = max((number for number, line in enumerate(lines) if line.get("agent") == agent and line.get("taken_until")), default=-1)
        failures = [
            number
            for number, line in enumerate(lines)
            if number > moved and line["kind"] == "read_failed" and line["agent"] == agent and line["claude_failed"] == answer.claude_failed
        ]
        if answer.claude_failed:  # it can be claude's own trouble, unless another stretch was read meanwhile
            return bool(failures) and any(line["kind"] == "stretch" for line in lines[failures[0] :])
        return bool(failures)

    def _send_due_reports(self) -> None:
        recipients = RecipientFinder(self.home, self.run, self.settings.agents, self.warnings)
        for recipient, reports in group_by_recipient(list_due_reports(self.log.read(), self.log.now()), recipients).items():
            if problem := send_reports(recipient, reports, self.run):
                self.reasons.append(f"the message to {recipient} failed, and the next run tries it again: {problem}")
                continue
            self._add_line("message", recipient=recipient, report_ids=[report["id"] for report in reports])
            self.sent.append(recipient)

    def _add_line(self, kind: str, **fields: Any) -> None:
        self.log.add(kind, **fields)
        self.changed = True

    def build_output(self) -> dict[str, Any]:
        done = "checked" if self.stretches or self.sent else "nothing_to_check"
        at_limit = [f"the prices of today have reached {self.settings.max_usd_a_day} dollars, so the rest waits until tomorrow"] if self.is_over_limit else []
        state = "error" if self.reasons else "over_daily_limit" if self.is_over_limit else done
        return {
            "output_state": state,
            "changed": self.changed,
            "stretches": self.stretches,
            "sent": self.sent,
            "cost_usd": round(self.cost_usd, 4),
            "warnings": self.warnings,
            "reasons": self.reasons + at_limit,
        }


def build_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        description="Exit 0 if every stretch of talk that has ended was read, if there was none, or if the program is switched off in nn-agents.json; "
        "1 if another run is at work or today's price limit is reached; 2 on an error. "
        "Reads the user's talks with named agents soon after they pause, and sends the owners of NN's pages the ideas that no page holds "
        "and the places where a page is wrong. A timer starts it every 5 minutes.",
    )
    parser.add_argument(
        "--dry_run",
        action="store_true",
        help="list the agents with a stretch that can be read now, the reports that are due and the new agents; start, send and write nothing",
    )
    return parser


def main(
    arguments: Sequence[str] | None = None,
    home: Path | None = None,
    run: Runner = subprocess.run,
    now: Now = lambda: datetime.now(UTC),
) -> int:
    args = build_parser().parse_args(arguments)
    try:
        output = run_command(home or Path.home(), run, now, dry_run=args.dry_run)
    except Exception as error:  # noqa: BLE001 - the caller must get JSON and exit 2
        output = {"output_state": "error", "reasons": [f"{type(error).__name__}: {error}"]}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


def run_command(home: Path, run: Runner, now: Now, *, dry_run: bool) -> dict[str, Any]:
    try:
        settings = read_program_settings(home, TOOL_NAME)
    except SettingsError as error:
        return {"output_state": "error", "reasons": [str(error)]}
    if settings is None:
        return {"output_state": "switched_off"}
    check = IdeaCheck(home, run, settings, CorrectionsLog(home / LOG_FOLDER / "dialog_ideas.jsonl", now))
    if dry_run:
        return check.plan()
    with hold_lock(home / LOG_FOLDER / "lock") as is_held:
        if not is_held:
            return {"output_state": "busy", "reasons": ["another run is at work, so this one did nothing"]}
        try:
            check.go()
        except Exception as error:  # noqa: BLE001 - the output must still say what was done
            check.reasons.append(f"the run stopped partway: {type(error).__name__}: {error}")
    return check.build_output()


if __name__ == "__main__":
    refuse_direct_run()
